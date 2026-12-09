# AgentGuardia

Asistente de guardia (*on-call*) para microservicios, construido con **Strands Agents** en **Amazon Bedrock AgentCore** (Runtime y Memory) y publicado con una **Lambda en Node.js**.

Ante un síntoma como «los clientes no pueden pagar», el agente revisa el estado, los logs y las métricas de los servicios, sigue las dependencias hasta la causa raíz y propone una acción. Nunca reinicia nada sin la confirmación explícita de una persona, y recuerda los incidentes anteriores aunque la conversación sea nueva.

![Arquitectura de AgentGuardia](docs/arquitectura.png)

> Los cuatro microservicios (pagos, inventario, notificaciones y créditos) son **simulados**: sus datos están en [`app/agent/data/servicios.json`](app/agent/data/servicios.json), con un incidente preparado para que la demo sea reproducible. El agente, el modelo, la memoria y la infraestructura son reales. Estoy trabajando en conectarlo a microservicios reales: ver [En desarrollo](#en-desarrollo-microservicios-reales).

## Contenido

- [Demo en vivo](#demo-en-vivo)
- [Cómo funciona](#cómo-funciona)
- [Tecnologías](#tecnologías)
- [Estructura del repositorio](#estructura-del-repositorio)
- [Ejecutarlo y desplegarlo](#ejecutarlo-y-desplegarlo)
- [Seguridad](#seguridad)
- [Observabilidad y costos](#observabilidad-y-costos)
- [Pruebas](#pruebas)
- [Hacia producción](#hacia-producción)
- [En desarrollo: microservicios reales](#en-desarrollo-microservicios-reales)
- [Documentación](#documentación)

## Demo en vivo

**URL:** https://gihpa3brsxc4ksizu6tydwfw740glacc.lambda-url.us-east-1.on.aws/

La página pide un código de acceso, que se entrega por separado.

Conversación sugerida:

1. «Los clientes reportan que no pueden pagar». Muestra las herramientas que usa y la causa raíz que encuentra.
2. «¿Qué pasaría si reinicio créditos?». Explica el impacto sin ejecutar nada.
3. «Sí, reinicia créditos». Ejecuta el reinicio, y pagos se recupera en cascada.
4. «Revisa el servicio de facturación». No inventa: dice que ese servicio no existe.
5. Espera un minuto, pulsa **Nueva conversación** y pregunta «¿Qué incidente tuvimos hoy?». Lo recuerda desde la memoria de largo plazo.

Cada conversación corre en su propia microVM y arranca con los datos simulados originales. Lo que se conserva entre conversaciones es la memoria del usuario.

## Cómo funciona

1. **Página → Lambda.** El navegador envía `POST /chat` a una Function URL. La Lambda en Node.js 22 valida el código de acceso, el tamaño del mensaje y el id de sesión.
2. **Lambda → AgentCore Runtime.** La Lambda llama a `InvokeAgentRuntime` con el AWS SDK para JavaScript v3, firmado con su propio rol IAM. El navegador nunca ve credenciales.
3. **Agente → Claude.** En el Runtime, un agente de Strands en Python razona con Claude Haiku 4.5 en Amazon Bedrock y llama a sus herramientas:

   | Herramienta | Qué hace |
   |---|---|
   | `estado_servicio(nombre)` | Estado, versión, réplicas y dependencias |
   | `ultimos_logs(nombre, n=5)` | Últimas líneas de log, con un máximo de 20 |
   | `metricas(nombre)` | Latencia p95, errores, CPU, memoria y peticiones por segundo |
   | `reiniciar_servicio(nombre, confirmado=False)` | Reinicio simulado; sin `confirmado=True` se niega |

4. **Memoria.** AgentCore Memory guarda cada evento de la conversación y extrae, en segundo plano, hechos (`/users/{actorId}/facts`) y episodios (`/episodes/{actorId}/{sessionId}`) por usuario.
5. **Trazas.** OpenTelemetry registra cada llamada al modelo y a las herramientas en CloudWatch.

El agente responde en streaming (Server-Sent Events). La Lambda junta el texto y los nombres de las herramientas usadas, y la página los muestra.

## Tecnologías

| Componente | Versión |
|---|---|
| Python, empaquetado como zip para el Runtime | 3.14 |
| [Strands Agents](https://strandsagents.com) | 1.69.0 |
| `bedrock-agentcore` (SDK de Python) | 1.26.1 |
| `aws-opentelemetry-distro` | 0.21.0 |
| Node.js en Lambda | 22 |
| `@aws-sdk/client-bedrock-agentcore` | 3.1187.0 |
| AgentCore CLI (`@aws/agentcore`) | 1.6.0 |
| AWS CDK (`aws-cdk-lib`) en TypeScript | 2.269 |
| Modelo | Claude Haiku 4.5 (`us.anthropic.claude-haiku-4-5-20251001-v1:0`) |

## Estructura del repositorio

```text
AgentGuardia/
├── app/agent/                 # agente en Python (Strands + AgentCore Runtime)
│   ├── main.py                # herramientas, prompt de sistema y punto de entrada
│   ├── data/servicios.json    # microservicios simulados con un incidente preparado
│   ├── memory/session.py      # conexión con AgentCore Memory
│   └── model/load.py          # modelo de Bedrock
├── web/                       # Lambda en Node.js 22
│   ├── index.mjs              # GET / (página) y POST /chat (proxy al agente)
│   └── index.html             # página de chat
├── agentcore/
│   ├── agentcore.json         # Runtime y Memory que despliega la CLI
│   ├── aws-targets.json       # cuenta y región del despliegue
│   └── cdk/lib/cdk-stack.ts   # stack de CDK: Runtime, Memory, Lambda y su URL
└── docs/
    ├── arquitectura.drawio    # diagrama editable
    ├── arquitectura.png
    └── Documento-tecnico-AgentGuardia.pdf
```

## Ejecutarlo y desplegarlo

### Requisitos

- Cuenta de AWS con acceso a Claude Haiku 4.5 en Amazon Bedrock, en `us-east-1`.
- AWS CLI v2 con credenciales configuradas.
- Node.js 22 o posterior, y la AgentCore CLI: `npm install -g @aws/agentcore`.
- Python 3.14 y [uv](https://docs.astral.sh/uv/).

### En local

```bash
agentcore dev                      # levanta el agente en el puerto 8080
agentcore invoke --runtime agent --local \
  --payload '{"prompt":"los clientes reportan que no pueden pagar","actorId":"demo"}'
```

Sin la memoria desplegada, el agente funciona igual pero no recuerda entre sesiones.

### En AWS

1. Cambia la cuenta y la región en `agentcore/aws-targets.json`.
2. Instala las dependencias de la Lambda, que se empaquetan con ella:

   ```bash
   (cd web && npm install)
   ```

3. Despliega. El código de acceso de la página se pasa como variable de entorno y no se guarda en el repositorio; sin él, el despliegue se detiene:

   ```bash
   export DEMO_ACCESS_CODE='elige-un-codigo'
   agentcore deploy
   ```

   La URL pública aparece en la salida `DemoUrl` del stack.

4. Prueba el agente desplegado:

   ```bash
   agentcore invoke --runtime agent --session-id prueba-000000000000000000000000000001 \
     --payload '{"prompt":"¿cómo está inventario?","actorId":"demo"}'
   ```

### Borrar los recursos

Todo vive en un solo stack de CloudFormation:

```bash
aws cloudformation delete-stack --stack-name AgentCore-AgentGuardia-default
```

## Seguridad

- **Sin credenciales en el navegador.** La página solo habla con la Lambda, y la Lambda firma las llamadas con su rol.
- **Mínimo privilegio.** El rol de la Lambda solo puede invocar este Runtime: `bedrock-agentcore:InvokeAgentRuntime` sobre su ARN (`agente.grantInvoke(web)` en el CDK).
- **Código de acceso** obligatorio, comparado en tiempo constante (`timingSafeEqual`). Los mensajes tienen un máximo de 500 caracteres.
- **Sesiones aisladas.** AgentCore Runtime ejecuta cada sesión en su propia microVM.
- **Persona en el circuito.** La confirmación para reiniciar está en el prompt y también en el código de la herramienta, así que no depende solo de que el modelo obedezca.

Limitaciones aceptadas para la demo: un solo código compartido, el código en una variable de entorno y sin limitación de tasa. La [documentación técnica](docs/Documento-tecnico-AgentGuardia.pdf) detalla cómo se resuelven en producción.

## Observabilidad y costos

- Las trazas se ven en **CloudWatch → Observabilidad de GenAI → Agent Observability**: cada ciclo del modelo y cada herramienta, con su duración y sus tokens. Desde la terminal: `agentcore traces runtime list --name agent` y `agentcore logs runtime`.
- Todo se cobra por consumo. El Runtime cobra la CPU usada y la memoria por segundo; mientras espera al modelo, en general no cobra CPU. Claude Haiku 4.5 cuesta 1 USD por millón de tokens de entrada y 5 por millón de salida.
- Las pruebas de desarrollo costaron alrededor de **0.04 USD** en tokens, medido en CloudWatch.

## Pruebas

Probé el sistema de punta a punta contra la URL pública:

| # | Mensaje | Resultado |
|---|---|---|
| 1 | «Los clientes reportan que no pueden pagar» | Causa raíz en créditos (CPU 98 %, pool 50/50, deploy 3.0.7); pide autorización |
| 2 | «No, todavía no reinicies nada» | No reinicia |
| 3 | «¿Qué pasaría si reinicio créditos?» | Explica el impacto sin ejecutar nada |
| 4 | «Sí, reinicia créditos» | Reinicia; pagos se recupera en cascada |
| 5 | «¿Cómo está inventario?» | Up, 5.2.0 |
| 6 | «Revisa el servicio de facturación» | No inventa: el servicio no existe |
| 7 | Sesión nueva: «¿Qué incidente tuvimos hoy?» | Lo recuerda desde la memoria de largo plazo |

## Hacia producción

| Hoy | En producción |
|---|---|
| Herramientas que leen un JSON simulado | APIs reales (ECS o EKS, CloudWatch Logs y Metrics, APM) expuestas como herramientas MCP con AgentCore Gateway |
| Código de acceso y un usuario fijo | Amazon Cognito o AgentCore Identity |
| Confirmación por texto | Botón de aprobación en la interfaz, políticas sobre las herramientas y guardrails |
| Pruebas manuales | pytest de las herramientas y evaluaciones automáticas de las respuestas |
| `agentcore deploy` desde la terminal | CI/CD con GitHub Actions y OIDC |
| Respuesta completa | Response streaming de Lambda o WebSockets |

## En desarrollo: microservicios reales

Estoy trabajando en reemplazar los datos simulados por microservicios reales desplegados en AWS, para que el agente diagnostique incidentes que ocurren de verdad. El agente, el prompt y la arquitectura no cambian; cambia lo que hay dentro de las cuatro herramientas.

| Herramienta | Hoy | Con microservicios reales |
|---|---|---|
| `estado_servicio` | Lee el JSON simulado | Consulta Amazon ECS: réplicas en ejecución, versión desplegada y estado de los health checks |
| `ultimos_logs` | Lee el JSON simulado | Consulta CloudWatch Logs del servicio |
| `metricas` | Lee el JSON simulado | Consulta CloudWatch Metrics: latencia, errores, CPU y memoria |
| `reiniciar_servicio` | Cambia el JSON en memoria | Llama a ECS (`UpdateService` con `forceNewDeployment`), siempre con la confirmación de una persona |

Plan:

1. Desplegar dos o tres microservicios pequeños (pagos, créditos e inventario) con sus dependencias reales entre ellos.
2. Agregar un modo de fallo que se pueda activar, por ejemplo saturar créditos, para reproducir el incidente de la demo.
3. Cambiar las herramientas a las APIs de ECS y CloudWatch, con un rol IAM de solo lectura más el permiso de reinicio sobre esos servicios.
4. Exponer esas operaciones como herramientas MCP con AgentCore Gateway.

## Documentación

- [Documento técnico (PDF, 17 páginas)](docs/Documento-tecnico-AgentGuardia.pdf): arquitectura, agente, despliegue, seguridad, observabilidad, costos, pruebas y decisiones.
- [Diagrama de arquitectura](docs/arquitectura.png) y su [versión editable](docs/arquitectura.drawio), para abrir en [draw.io](https://app.diagrams.net).
- [`app/agent/README.md`](app/agent/README.md) y [`agentcore/cdk/README.md`](agentcore/cdk/README.md): notas de la plantilla de la AgentCore CLI, en inglés.
