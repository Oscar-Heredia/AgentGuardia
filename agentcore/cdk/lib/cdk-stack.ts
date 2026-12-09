import * as path from 'node:path';
import { AgentCoreApplication, type AgentCoreApplicationProps } from '@aws/agentcore-cdk';
import { CfnOutput, Duration, Stack, type StackProps } from 'aws-cdk-lib';
import * as lambda from 'aws-cdk-lib/aws-lambda';
import * as logs from 'aws-cdk-lib/aws-logs';
import { Construct } from 'constructs';

export interface AgentCoreStackProps extends StackProps {
  /** Props for the AgentCore application, produced by transformAgentCoreJson from agentcore/agentcore.json. */
  application: AgentCoreApplicationProps;
}

/**
 * The stack the AgentCore CLI deploys. Everything declared in agentcore/agentcore.json is
 * created by the AgentCoreApplication construct. Add your own resources below it and wire
 * them to your runtimes and harnesses through the application's accessors.
 */
export class AgentCoreStack extends Stack {
  public readonly application: AgentCoreApplication;

  constructor(scope: Construct, id: string, props: AgentCoreStackProps) {
    super(scope, id, props);
    // Runtime (agente Strands) y Memory, declarados en agentcore/agentcore.json.
    this.application = new AgentCoreApplication(this, 'Application', props.application);

    // -----------------------------------------------------------------------
    // Puerta publica: Lambda en Node.js con Function URL
    // -----------------------------------------------------------------------
    // El codigo de acceso llega como variable de entorno al desplegar; no se
    // guarda en git. Sin el, el deploy se detiene.
    const codigoAcceso = process.env.DEMO_ACCESS_CODE;
    if (!codigoAcceso) {
      throw new Error('Define DEMO_ACCESS_CODE antes de agentcore deploy');
    }

    const agente = this.application.runtime('agent');

    const web = new lambda.Function(this, 'Web', {
      runtime: lambda.Runtime.NODEJS_22_X,
      handler: 'index.handler',
      // Carpeta web/ en la raiz del proyecto: index.mjs, index.html y node_modules.
      // (este archivo compila a agentcore/cdk/dist/lib, de ahi los cuatro "..")
      code: lambda.Code.fromAsset(path.resolve(__dirname, '../../../../web')),
      memorySize: 256,
      timeout: Duration.seconds(60), // el agente puede tardar varios segundos en diagnosticar
      environment: {
        RUNTIME_ARN: agente.runtimeArn,
        ACCESS_CODE: codigoAcceso,
      },
      logGroup: new logs.LogGroup(this, 'WebLogs', { retention: logs.RetentionDays.ONE_WEEK }),
      description: 'Pagina de chat y proxy hacia el agente de AgentCore',
    });

    // Minimo privilegio: el rol de la Lambda solo puede invocar este runtime.
    agente.grantInvoke(web);

    // URL publica HTTPS. authType NONE: la protege el codigo de acceso de la Lambda.
    const url = web.addFunctionUrl({ authType: lambda.FunctionUrlAuthType.NONE });

    new CfnOutput(this, 'DemoUrl', { value: url.url, description: 'URL publica de la demo' });
  }
}
