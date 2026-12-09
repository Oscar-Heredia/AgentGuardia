"""Asistente de guardia de microservicios.

Agente de Strands que corre en Amazon Bedrock AgentCore Runtime.
Diagnostica microservicios simulados (pagos, inventario, notificaciones,
creditos) con 4 herramientas y recuerda conversaciones con AgentCore Memory.
"""

import json
from functools import lru_cache
from pathlib import Path

from strands import Agent, tool
from strands.agent.conversation_manager.null_conversation_manager import NullConversationManager
from bedrock_agentcore.runtime import BedrockAgentCoreApp
from model.load import load_model                       # que modelo de Bedrock usa el agente
from parse import parse_payload                         # lee el JSON que llega en cada invocacion
from memory.session import get_memory_session_manager   # conexion con AgentCore Memory

# ---------------------------------------------------------------------------
# Datos simulados
# ---------------------------------------------------------------------------
# En produccion, las herramientas consultarian CloudWatch, ECS/EKS o un APM.
# Para la demo leen un JSON con estado, logs y metricas de cada servicio.
# El JSON trae un incidente preparado: "creditos" saturado arrastra a "pagos".
DATOS = json.loads((Path(__file__).parent / "data" / "servicios.json").read_text(encoding="utf-8"))

# ---------------------------------------------------------------------------
# System prompt: el "rol" del agente
# ---------------------------------------------------------------------------
# Define como razona: investigar con herramientas, buscar la causa raiz en las
# dependencias y pedir confirmacion antes de cualquier accion (human-in-the-loop).
DEFAULT_SYSTEM_PROMPT = """Eres el asistente de guardia (on-call) de un equipo de microservicios.
Servicios: pagos, inventario, notificaciones y creditos.

Como trabajas:
1. Ante un sintoma, revisa con tus herramientas el estado, los logs y las metricas del servicio afectado.
2. Si un servicio depende de otro (campo depende_de) y los logs apuntan a esa dependencia, revisa tambien la dependencia: busca la causa raiz, no solo el sintoma.
3. Nunca reinicies un servicio sin que el usuario lo confirme de forma explicita en la conversacion.
   Primero propon la accion y pregunta; solo cuando diga que si, llama a reiniciar_servicio con confirmado=True.
4. No inventes datos: usa solo lo que devuelven las herramientas.
5. Toda hora que aparezca en tu memoria de conversaciones anteriores esta en UTC, aunque no lo diga.
   Antes de mostrarla, restale 6 horas (hora del centro de Mexico) y escribe "hora CDMX". Ejemplo: 19:42 en memoria se muestra como 13:42 hora CDMX.

Formato de respuesta, breve y en espanol:
- Diagnostico: que esta pasando.
- Causa raiz probable: con la evidencia (log o metrica) que la sustenta.
- Accion sugerida: que harias y por que.
"""


# ---------------------------------------------------------------------------
# Funciones auxiliares (no son herramientas: el modelo no las ve)
# ---------------------------------------------------------------------------
def _servicio(nombre: str) -> dict | None:
    """Busca un servicio por nombre, sin importar mayusculas o espacios."""
    return DATOS.get(nombre.strip().lower())


def _desconocido(nombre: str) -> str:
    """Error claro para el modelo: le dice que servicios si existen, para que corrija."""
    return json.dumps({"error": f"Servicio desconocido: {nombre}", "disponibles": list(DATOS)}, ensure_ascii=False)


def _sanar(datos: dict) -> None:
    """Simula que un servicio vuelve a estar sano: estado 'up' y metricas normales."""
    datos["estado"]["estado"] = "up"
    if "metricas_sanas" in datos:
        datos["metricas"] = dict(datos["metricas_sanas"])


# ---------------------------------------------------------------------------
# Herramientas del agente
# ---------------------------------------------------------------------------
# @tool convierte una funcion de Python en una herramienta para el modelo.
# Strands usa el docstring (que hace) y los type hints (parametros y tipos)
# para describirsela al LLM; el modelo decide cuando y en que orden llamarlas.
# Devuelven JSON en texto para que el modelo lea datos estructurados.

@tool
def estado_servicio(nombre: str) -> str:
    """Devuelve el estado de un microservicio: up, degradado o down, version, replicas y dependencias.

    Args:
        nombre: Servicio a revisar: pagos, inventario, notificaciones o creditos.
    """
    s = _servicio(nombre)
    if s is None:
        return _desconocido(nombre)
    return json.dumps({"servicio": nombre, **s["estado"]}, ensure_ascii=False)


@tool
def ultimos_logs(nombre: str, n: int = 5) -> str:
    """Devuelve las ultimas lineas de log de un microservicio.

    Args:
        nombre: Servicio a revisar: pagos, inventario, notificaciones o creditos.
        n: Cuantas lineas devolver (maximo 20).
    """
    s = _servicio(nombre)
    if s is None:
        return _desconocido(nombre)
    n = max(1, min(n, 20))  # limite: el modelo no puede pedir logs sin fin
    return json.dumps({"servicio": nombre, "logs": s["logs"][-n:]}, ensure_ascii=False)


@tool
def metricas(nombre: str) -> str:
    """Devuelve las metricas actuales de un microservicio: latencia p95, tasa de errores, CPU, memoria y peticiones por segundo.

    Args:
        nombre: Servicio a revisar: pagos, inventario, notificaciones o creditos.
    """
    s = _servicio(nombre)
    if s is None:
        return _desconocido(nombre)
    return json.dumps({"servicio": nombre, **s["metricas"]}, ensure_ascii=False)


@tool
def reiniciar_servicio(nombre: str, confirmado: bool = False) -> str:
    """Reinicia un microservicio (simulado). Solo se ejecuta si el usuario lo confirmo de forma explicita.

    Args:
        nombre: Servicio a reiniciar: pagos, inventario, notificaciones o creditos.
        confirmado: True solo si el usuario confirmo el reinicio en la conversacion.
    """
    s = _servicio(nombre)
    if s is None:
        return _desconocido(nombre)

    # Segunda barrera de seguridad: aunque el prompt ya pide confirmacion,
    # el codigo se niega a actuar si el modelo no manda confirmado=True.
    if not confirmado:
        return json.dumps({"servicio": nombre, "resultado": "NO ejecutado: falta la confirmacion del usuario"}, ensure_ascii=False)

    recuperados = [nombre]
    _sanar(s)
    s["logs"].append("10:45:00 INFO  reinicio completado, health check OK")

    # Efecto en cascada: los servicios que dependen de este y estaban
    # degradados se recuperan con el (p. ej. reiniciar creditos sana a pagos).
    for otro, datos in DATOS.items():
        if nombre in datos["estado"]["depende_de"] and datos["estado"]["estado"] == "degradado":
            _sanar(datos)
            datos["logs"].append(f"10:45:30 INFO  circuito hacia {nombre} CERRADO, trafico normal")
            recuperados.append(otro)
    return json.dumps({"servicio": nombre, "resultado": "reiniciado (simulado)", "recuperados": recuperados}, ensure_ascii=False)


# Lista de herramientas que recibe el agente.
tools = [estado_servicio, ultimos_logs, metricas, reiniciar_servicio]


# ---------------------------------------------------------------------------
# Construccion del agente (codigo de la plantilla de agentcore create)
# ---------------------------------------------------------------------------
def _make_conversation_manager():
    # NullConversationManager: no recorta el historial en memoria local;
    # el historial persistente lo maneja AgentCore Memory (session_manager).
    return NullConversationManager()

@lru_cache(maxsize=128)
def _get_agent(session_id: str, actor_id: str) -> Agent:
    """Devuelve el agente de una sesion; lo crea la primera vez y luego lo reutiliza.

    session_id: identifica la conversacion (cada sesion de AgentCore corre en su
                propia microVM aislada).
    actor_id:   identifica al usuario; Memory guarda sus hechos y episodios por actor.
    """
    return Agent(
        model=load_model(),                                                  # Claude Haiku 4.5 en Bedrock
        session_manager=get_memory_session_manager(session_id, actor_id),    # AgentCore Memory (None en local sin memoria)
        conversation_manager=_make_conversation_manager(),
        system_prompt=DEFAULT_SYSTEM_PROMPT,
        tools=tools,
    )

def create_app():
    # BedrockAgentCoreApp levanta un servidor HTTP en el puerto 8080 con el
    # contrato que exige AgentCore Runtime: POST /invocations y GET /ping.
    app = BedrockAgentCoreApp()
    log = app.logger

    @app.entrypoint
    async def invoke(payload, context):
        """Punto de entrada: AgentCore llama aqui en cada invocacion."""
        log.info("Invoking Agent.....")

        # AgentCore manda el id de sesion en el header
        # X-Amzn-Bedrock-AgentCore-Runtime-Session-Id; context lo expone.
        session_id = getattr(context, "session_id", None) or "default-session"
        prompt, actor_id = parse_payload(payload)

        log.info(f"Invoking with session_id={session_id} and actor_id={actor_id}")
        agent = _get_agent(session_id, actor_id)

        # Streaming: devuelve la respuesta por partes mientras el modelo la
        # genera (incluye los eventos de uso de herramientas).
        async for event in agent.stream_async(prompt):
            if not isinstance(event, dict) or "event" not in event:
                continue
            cbs = event["event"].get("contentBlockStart")
            if cbs is not None and not cbs.get("start"):
                continue
            yield event

    return app

app = create_app()
if __name__ == "__main__":
    app.run()  # en local: python main.py levanta el servidor en :8080
