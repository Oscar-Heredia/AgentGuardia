// Lambda (Node.js) detras de una Function URL: es la puerta publica del agente.
//
//   GET  /      -> devuelve la pagina de chat (index.html)
//   POST /chat  -> valida la peticion e invoca al agente en AgentCore Runtime
//
// Las credenciales de AWS nunca llegan al navegador: la Lambda firma la llamada
// a InvokeAgentRuntime (SigV4) con su propio rol IAM, que solo puede invocar
// este runtime.

import { readFileSync } from "node:fs";
import { timingSafeEqual } from "node:crypto";
import { BedrockAgentCoreClient, InvokeAgentRuntimeCommand } from "@aws-sdk/client-bedrock-agentcore";

const RUNTIME_ARN = process.env.RUNTIME_ARN;   // lo pone el CDK al desplegar
const ACCESS_CODE = process.env.ACCESS_CODE;   // codigo que le das al entrevistador
const MAX_CARACTERES = 500;                    // limite por mensaje (protege costo y abuso)
const SESION_VALIDA = /^[A-Za-z0-9-]{33,100}$/; // AgentCore exige ids de sesion de 33+ caracteres

// Se crean una sola vez por contenedor de Lambda y se reutilizan entre invocaciones.
const cliente = new BedrockAgentCoreClient({});
const PAGINA = readFileSync(new URL("./index.html", import.meta.url), "utf8");

export const handler = async (event) => {
  const metodo = event.requestContext?.http?.method;
  const ruta = event.rawPath;

  if (metodo === "GET" && ruta === "/") {
    return { statusCode: 200, headers: { "content-type": "text/html; charset=utf-8" }, body: PAGINA };
  }
  if (metodo === "POST" && ruta === "/chat") {
    return chat(event);
  }
  return json(404, { error: "No encontrado" });
};

async function chat(event) {
  // 1. Leer y validar la peticion
  let datos;
  try {
    const cuerpo = event.isBase64Encoded ? Buffer.from(event.body ?? "", "base64").toString("utf8") : event.body;
    datos = JSON.parse(cuerpo ?? "{}");
  } catch {
    return json(400, { error: "JSON invalido" });
  }
  const { codigo, mensaje, sesion } = datos;

  if (!codigoValido(codigo)) return json(401, { error: "Codigo de acceso incorrecto" });
  if (typeof mensaje !== "string" || !mensaje.trim()) return json(400, { error: "Escribe un mensaje" });
  if (mensaje.length > MAX_CARACTERES) return json(400, { error: `Maximo ${MAX_CARACTERES} caracteres` });
  if (typeof sesion !== "string" || !SESION_VALIDA.test(sesion)) return json(400, { error: "Sesion invalida" });

  // 2. Invocar al agente. runtimeSessionId mantiene la conversacion: misma sesion,
  //    misma microVM y mismo historial. actorId identifica al usuario en AgentCore Memory.
  try {
    const respuesta = await cliente.send(new InvokeAgentRuntimeCommand({
      agentRuntimeArn: RUNTIME_ARN,
      runtimeSessionId: sesion,
      contentType: "application/json",
      accept: "text/event-stream",
      payload: Buffer.from(JSON.stringify({ prompt: mensaje.trim(), actorId: "entrevistador" })),
    }));

    // 3. El agente responde en streaming (Server-Sent Events). Aqui se junta todo:
    //    el texto de la respuesta y los nombres de las herramientas que uso.
    const sse = await respuesta.response.transformToString();
    return json(200, leerEventos(sse));
  } catch (error) {
    console.error("Fallo InvokeAgentRuntime:", error); // queda en CloudWatch Logs
    return json(502, { error: "El agente no respondio. Intenta de nuevo." });
  }
}

// Convierte las lineas "data: {...}" del streaming en { respuesta, herramientas }.
function leerEventos(sse) {
  let respuesta = "";
  const herramientas = [];
  let separar = false; // tras usar una herramienta, el siguiente texto va en parrafo nuevo
  for (const linea of sse.split("\n")) {
    if (!linea.startsWith("data: ")) continue;
    let evento;
    try {
      evento = JSON.parse(linea.slice(6)).event;
    } catch {
      continue;
    }
    const herramienta = evento?.contentBlockStart?.start?.toolUse?.name;
    if (herramienta) {
      herramientas.push(herramienta);
      separar = true;
    }
    const texto = evento?.contentBlockDelta?.delta?.text;
    if (texto) {
      if (separar && respuesta) respuesta += "\n\n";
      separar = false;
      respuesta += texto;
    }
  }
  return { respuesta: respuesta.trim(), herramientas };
}

// Comparacion en tiempo constante: no revela cuantos caracteres del codigo acertaste.
function codigoValido(codigo) {
  if (typeof codigo !== "string" || !ACCESS_CODE) return false;
  const a = Buffer.from(codigo);
  const b = Buffer.from(ACCESS_CODE);
  return a.length === b.length && timingSafeEqual(a, b);
}

function json(statusCode, cuerpo) {
  return {
    statusCode,
    headers: { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" },
    body: JSON.stringify(cuerpo),
  };
}
