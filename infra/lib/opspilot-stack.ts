import * as cdk from "aws-cdk-lib";
import { Construct } from "constructs";
import * as ec2 from "aws-cdk-lib/aws-ec2";
import * as ecr from "aws-cdk-lib/aws-ecr";
import * as ecs from "aws-cdk-lib/aws-ecs";
import * as elbv2 from "aws-cdk-lib/aws-elasticloadbalancingv2";
import * as acm from "aws-cdk-lib/aws-certificatemanager";
import * as iam from "aws-cdk-lib/aws-iam";
import * as logs from "aws-cdk-lib/aws-logs";
import * as rds from "aws-cdk-lib/aws-rds";
import * as secretsmanager from "aws-cdk-lib/aws-secretsmanager";
import * as cognito from "aws-cdk-lib/aws-cognito";
import * as servicediscovery from "aws-cdk-lib/aws-servicediscovery";
import * as cloudwatch from "aws-cdk-lib/aws-cloudwatch";

const REGION = "ap-southeast-1";
const GITHUB_REPOSITORY = "jaypiasco/opspilot";
const GITHUB_IMMUTABLE_REPOSITORY = "jaypiasco@121612097/opspilot@1485670705";

export class OpsPilotStack extends cdk.Stack {
  private readonly resourceRemovalPolicy: cdk.RemovalPolicy;

  constructor(scope: Construct, id: string, props?: cdk.StackProps) {
    super(scope, id, props);

    const profile = this.node.tryGetContext("profile") ?? "prod";
    if (profile !== "dev" && profile !== "prod") {
      throw new Error('profile must be either "dev" or "prod"');
    }
    const isDevProfile = profile === "dev";

    const allowDataDeletion =
      this.node.tryGetContext("allowDataDeletion") === true ||
      this.node.tryGetContext("allowDataDeletion") === "true";
    this.resourceRemovalPolicy = allowDataDeletion
      ? cdk.RemovalPolicy.DESTROY
      : cdk.RemovalPolicy.RETAIN;

    const enableGoogleAuthContext = this.node.tryGetContext("enableGoogleAuth");
    if (
      enableGoogleAuthContext !== undefined &&
      enableGoogleAuthContext !== true &&
      enableGoogleAuthContext !== false &&
      enableGoogleAuthContext !== "true" &&
      enableGoogleAuthContext !== "false"
    ) {
      throw new Error('enableGoogleAuth must be "true" or "false"');
    }
    const enableGoogleAuth =
      enableGoogleAuthContext === undefined
        ? true
        : enableGoogleAuthContext === true || enableGoogleAuthContext === "true";

    const certificateArn = new cdk.CfnParameter(this, "CertificateArn", {
      type: "String",
      description: "ACM certificate ARN in ap-southeast-1 covering the public web hostname",
      minLength: 1,
    });
    const googleClientId = enableGoogleAuth
      ? new cdk.CfnParameter(this, "GoogleClientId", {
          type: "String",
          description: "OAuth client ID for the Google identity provider",
          minLength: 1,
        })
      : undefined;
    const publicWebHostname = new cdk.CfnParameter(this, "PublicWebHostname", {
      type: "String",
      description: "Public DNS hostname covered by CertificateArn and pointed at the ALB",
      minLength: 1,
    });

    const vpc = new ec2.Vpc(this, "Vpc", {
      maxAzs: 2,
      natGateways: isDevProfile ? 1 : 2,
      subnetConfiguration: [
        { name: "public", subnetType: ec2.SubnetType.PUBLIC },
        { name: "app", subnetType: ec2.SubnetType.PRIVATE_WITH_EGRESS },
        { name: "data", subnetType: ec2.SubnetType.PRIVATE_ISOLATED },
      ],
    });

    const albSecurityGroup = new ec2.SecurityGroup(this, "AlbSecurityGroup", {
      vpc,
      description: "Public HTTPS ingress to the OpsPilot web app and API",
      allowAllOutbound: true,
    });
    albSecurityGroup.addIngressRule(ec2.Peer.anyIpv4(), ec2.Port.tcp(80), "HTTP");
    albSecurityGroup.addIngressRule(ec2.Peer.anyIpv4(), ec2.Port.tcp(443), "HTTPS web");

    const apiSecurityGroup = new ec2.SecurityGroup(this, "ApiSecurityGroup", {
      vpc,
      description: "API ingress from the load balancer",
      allowAllOutbound: true,
    });
    apiSecurityGroup.addIngressRule(albSecurityGroup, ec2.Port.tcp(8000), "ALB to API");

    const webSecurityGroup = new ec2.SecurityGroup(this, "WebSecurityGroup", {
      vpc,
      description: "Web ingress from the load balancer",
      allowAllOutbound: true,
    });
    webSecurityGroup.addIngressRule(albSecurityGroup, ec2.Port.tcp(3000), "ALB to web");

    const mcpSecurityGroup = new ec2.SecurityGroup(this, "McpSecurityGroup", {
      vpc,
      description: "Private MCP ingress from the API service",
      allowAllOutbound: true,
    });
    mcpSecurityGroup.addIngressRule(apiSecurityGroup, ec2.Port.tcp(8001), "API to MCP");

    const workerSecurityGroup = new ec2.SecurityGroup(this, "WorkerSecurityGroup", {
      vpc,
      description: "Private worker egress to the database and external services",
      allowAllOutbound: true,
    });

    const migrationSecurityGroup = new ec2.SecurityGroup(this, "MigrationSecurityGroup", {
      vpc,
      description: "One-off migration task access to PostgreSQL",
      allowAllOutbound: true,
    });

    const databaseSecurityGroup = new ec2.SecurityGroup(this, "DatabaseSecurityGroup", {
      vpc,
      description: "PostgreSQL ingress from application services",
      allowAllOutbound: false,
    });

    const database = new rds.DatabaseInstance(this, "Database", {
      engine: rds.DatabaseInstanceEngine.postgres({
        version: rds.PostgresEngineVersion.VER_17,
      }),
      instanceType: ec2.InstanceType.of(ec2.InstanceClass.T4G, ec2.InstanceSize.MICRO),
      vpc,
      vpcSubnets: { subnetType: ec2.SubnetType.PRIVATE_ISOLATED },
      securityGroups: [databaseSecurityGroup],
      databaseName: "opspilot",
      credentials: rds.Credentials.fromGeneratedSecret("opspilot_admin", {
        secretName: "opspilot/database",
      }),
      multiAz: !isDevProfile,
      allocatedStorage: 20,
      maxAllocatedStorage: 100,
      storageEncrypted: true,
      backupRetention: cdk.Duration.days(7),
      deletionProtection: !allowDataDeletion,
      publiclyAccessible: false,
      autoMinorVersionUpgrade: true,
      removalPolicy: this.resourceRemovalPolicy,
    });

    const appSecrets = {
      apiSecret: this.generatedSecret("ApiSecret", "opspilot/runtime/api-secret"),
      mcpToken: this.generatedSecret("McpToken", "opspilot/runtime/mcp-auth-token"),
    };

    const optionalSecretNames: Record<string, string> = {
      GEMINI_API_KEY: "opspilot/runtime/gemini-api-key",
      OPENAI_API_KEY: "opspilot/runtime/openai-api-key",
      ANTHROPIC_API_KEY: "opspilot/runtime/anthropic-api-key",
      LANGFUSE_SECRET_KEY: "opspilot/runtime/langfuse-secret-key",
      OPSPILOT_SECRET: "opspilot/runtime/opspilot-secret",
      CRON_SECRET: "opspilot/runtime/cron-secret",
      SLACK_CLIENT_SECRET: "opspilot/runtime/slack-client-secret",
      SLACK_SIGNING_SECRET: "opspilot/runtime/slack-signing-secret",
      SLACK_APP_TOKEN: "opspilot/runtime/slack-app-token",
      SLACK_BOT_TOKEN: "opspilot/runtime/slack-bot-token",
      TELEGRAM_BOT_TOKEN: "opspilot/runtime/telegram-bot-token",
      TELEGRAM_WEBHOOK_SECRET: "opspilot/runtime/telegram-webhook-secret",
      GMAIL_IMAP_APP_PASSWORD: "opspilot/runtime/gmail-imap-app-password",
      N8N_API_KEY: "opspilot/runtime/n8n-api-key",
      N8N_WEBHOOK_SECRET: "opspilot/runtime/n8n-webhook-secret",
      JIRA_API_TOKEN: "opspilot/runtime/jira-api-token",
      HUBSPOT_ACCESS_TOKEN: "opspilot/runtime/hubspot-access-token",
    };
    const optionalIntegrationsEnabled =
      this.node.tryGetContext("enableOptionalIntegrations") === true ||
      this.node.tryGetContext("enableOptionalIntegrations") === "true";
    const optionalSecretsContext = this.node.tryGetContext("optionalSecrets");
    const requestedOptionalSecretNames =
      optionalSecretsContext === undefined
        ? Object.keys(optionalSecretNames)
        : String(optionalSecretsContext)
            .split(",")
            .map((key) => key.trim())
            .filter((key) => key.length > 0);
    for (const key of requestedOptionalSecretNames) {
      if (!(key in optionalSecretNames)) {
        throw new Error(`Unknown optionalSecrets key: ${key}`);
      }
    }
    const secretArnsContext = this.node.tryGetContext("secretArns");
    const secretArns: Record<string, string> = secretArnsContext
      ? typeof secretArnsContext === "string"
        ? (JSON.parse(secretArnsContext) as Record<string, string>)
        : (secretArnsContext as Record<string, string>)
      : process.env.SECRET_ARNS_JSON
        ? (JSON.parse(process.env.SECRET_ARNS_JSON) as Record<string, string>)
        : {};
    const externalSecret = (secretId: string, secretName: string): secretsmanager.ISecret => {
      const completeArn = secretArns[secretName];
      return completeArn
        ? secretsmanager.Secret.fromSecretCompleteArn(this, secretId, completeArn)
        : secretsmanager.Secret.fromSecretNameV2(this, secretId, secretName);
    };
    const optionalSecrets: Record<string, secretsmanager.ISecret> = {};
    if (optionalIntegrationsEnabled) {
      for (const environmentName of requestedOptionalSecretNames) {
        const secretName = optionalSecretNames[environmentName];
        optionalSecrets[environmentName] = externalSecret(
          `${environmentName}Secret`,
          secretName,
        );
      }
    }

    let userPool: cognito.UserPool | undefined;
    let userPoolDomain: cognito.UserPoolDomain | undefined;
    let googleProvider: cognito.UserPoolIdentityProviderGoogle | undefined;
    if (enableGoogleAuth) {
      userPool = new cognito.UserPool(this, "UserPool", {
        userPoolName: "opspilot-prod",
        signInAliases: { email: true },
        selfSignUpEnabled: false,
        autoVerify: { email: true },
        standardAttributes: { email: { required: true, mutable: false } },
        removalPolicy: this.resourceRemovalPolicy,
      });
      const cognitoDomainPrefix = `opspilot-${this.account}`;
      userPoolDomain = userPool.addDomain("UserPoolDomain", {
        cognitoDomain: { domainPrefix: cognitoDomainPrefix },
      });
      const googleOAuthSecret = externalSecret(
        "GoogleOAuthClientSecret",
        "opspilot/runtime/google-oauth-client",
      );
      googleProvider = new cognito.UserPoolIdentityProviderGoogle(
        this,
        "GoogleIdentityProvider",
        {
          userPool,
          clientId: googleClientId!.valueAsString,
          clientSecretValue: googleOAuthSecret.secretValueFromJson("client_secret"),
          scopes: ["profile", "email", "openid"],
          attributeMapping: {
            email: cognito.ProviderAttribute.GOOGLE_EMAIL,
          },
        },
      );
    }
    const googleAllowedEmails = enableGoogleAuth ? (process.env.GOOGLE_ALLOWED_EMAILS ?? "") : "";
    const langfusePublicKey = process.env.LANGFUSE_PUBLIC_KEY ?? "";
    const langfuseHost = process.env.LANGFUSE_HOST ?? "https://jp.cloud.langfuse.com";
    const n8nBaseUrl = process.env.N8N_BASE_URL ?? "";

    const repositories = {
      api: new ecr.Repository(this, "ApiRepository", {
        repositoryName: "opspilot-api",
        imageScanOnPush: true,
        imageTagMutability: ecr.TagMutability.IMMUTABLE,
        lifecycleRules: [{ maxImageCount: 30, rulePriority: 1 }],
        removalPolicy: this.resourceRemovalPolicy,
        emptyOnDelete: allowDataDeletion,
      }),
      mcp: new ecr.Repository(this, "McpRepository", {
        repositoryName: "opspilot-mcp",
        imageScanOnPush: true,
        imageTagMutability: ecr.TagMutability.IMMUTABLE,
        lifecycleRules: [{ maxImageCount: 30, rulePriority: 1 }],
        removalPolicy: this.resourceRemovalPolicy,
        emptyOnDelete: allowDataDeletion,
      }),
      web: new ecr.Repository(this, "WebRepository", {
        repositoryName: "opspilot-web",
        imageScanOnPush: true,
        imageTagMutability: ecr.TagMutability.IMMUTABLE,
        lifecycleRules: [{ maxImageCount: 30, rulePriority: 1 }],
        removalPolicy: this.resourceRemovalPolicy,
        emptyOnDelete: allowDataDeletion,
      }),
    };

    const cluster = new ecs.Cluster(this, "Cluster", {
      vpc,
      clusterName: "opspilot-prod",
      containerInsightsV2: ecs.ContainerInsights.ENABLED,
      defaultCloudMapNamespace: {
        name: "local",
        type: servicediscovery.NamespaceType.DNS_PRIVATE,
      },
    });

    const certificate = acm.Certificate.fromCertificateArn(
      this,
      "AlbCertificate",
      certificateArn.valueAsString,
    );
    const loadBalancer = new elbv2.ApplicationLoadBalancer(this, "LoadBalancer", {
      vpc,
      internetFacing: true,
      securityGroup: albSecurityGroup,
      vpcSubnets: { subnetType: ec2.SubnetType.PUBLIC },
    });
    const normalizedWebUrl = `https://${publicWebHostname.valueAsString}`;
    const apiUrl = normalizedWebUrl;
    const cognitoCallbackUrl = normalizedWebUrl;
    let userPoolClient: cognito.UserPoolClient | undefined;
    if (userPool && googleProvider) {
      userPoolClient = userPool.addClient("WebClient", {
        userPoolClientName: "opspilot-web",
        generateSecret: false,
        authFlows: { userSrp: true },
        supportedIdentityProviders: [cognito.UserPoolClientIdentityProvider.GOOGLE],
        oAuth: {
          flows: { authorizationCodeGrant: true },
          scopes: [
            cognito.OAuthScope.OPENID,
            cognito.OAuthScope.EMAIL,
            cognito.OAuthScope.PROFILE,
          ],
          callbackUrls: [cognitoCallbackUrl],
          logoutUrls: [normalizedWebUrl],
        },
      });
      userPoolClient.node.addDependency(googleProvider);
    }

    const localOperatorSecrets = enableGoogleAuth
      ? undefined
      : {
          adminPassword: externalSecret(
            "ControlPlaneAdminPasswordSecret",
            "opspilot/runtime/control-plane-admin-password",
          ),
          jwtSecret: externalSecret(
            "ControlPlaneJwtSecret",
            "opspilot/runtime/control-plane-jwt-secret",
          ),
        };

    const optionalSecretEnvironment = (names: string[]) =>
      Object.fromEntries(
        names
          .filter((name) => optionalSecrets[name] !== undefined)
          .map((name) => [name, ecs.Secret.fromSecretsManager(optionalSecrets[name])]),
      );
    const apiWorkerOptionalSecrets = Object.keys(optionalSecrets);
    const workerOptionalSecretNames = [
      "GEMINI_API_KEY",
      "LANGFUSE_SECRET_KEY",
      "SLACK_BOT_TOKEN",
      "TELEGRAM_BOT_TOKEN",
    ];
    const executionRole = (id: string, secrets: secretsmanager.ISecret[]) => {
      const role = new iam.Role(this, id, {
        assumedBy: new iam.ServicePrincipal("ecs-tasks.amazonaws.com"),
        description: `ECS execution role for ${id}`,
      });
      role.addManagedPolicy(
        iam.ManagedPolicy.fromAwsManagedPolicyName(
          "service-role/AmazonECSTaskExecutionRolePolicy",
        ),
      );
      secrets.forEach((secret) => secret.grantRead(role));
      return role;
    };
    const apiExecutionRole = executionRole("ApiExecutionRole", [
      database.secret!,
      appSecrets.apiSecret,
      appSecrets.mcpToken,
      ...(localOperatorSecrets
        ? [localOperatorSecrets.adminPassword, localOperatorSecrets.jwtSecret]
        : []),
      ...Object.values(optionalSecrets),
    ]);
    const workerExecutionRole = executionRole("WorkerExecutionRole", [
      database.secret!,
      ...workerOptionalSecretNames
        .map((name) => optionalSecrets[name])
        .filter((secret): secret is secretsmanager.ISecret => secret !== undefined),
    ]);
    const mcpExecutionRole = executionRole("McpExecutionRole", [
      database.secret!,
      appSecrets.apiSecret,
      appSecrets.mcpToken,
      ...["GEMINI_API_KEY", "N8N_WEBHOOK_SECRET"]
        .map((name) => optionalSecrets[name])
        .filter((secret): secret is secretsmanager.ISecret => secret !== undefined),
    ]);
    const migrationExecutionRole = executionRole("MigrationExecutionRole", [database.secret!]);
    const webExecutionRole = executionRole("WebExecutionRole", []);

    const apiTask = new ecs.FargateTaskDefinition(this, "ApiTask", {
      cpu: 512,
      memoryLimitMiB: 1024,
      executionRole: apiExecutionRole,
      family: "opspilot-api",
    });
    const apiContainer = apiTask.addContainer("ApiContainer", {
      containerName: "api",
      image: ecs.ContainerImage.fromEcrRepository(repositories.api, "bootstrap"),
      command: ["uvicorn", "services.api.app.main:app", "--host", "0.0.0.0", "--port", "8000"],
      logging: ecs.LogDrivers.awsLogs({
        streamPrefix: "api",
        logGroup: new logs.LogGroup(this, "ApiLogGroup", {
          logGroupName: "/opspilot/api",
          retention: logs.RetentionDays.ONE_MONTH,
          removalPolicy: this.resourceRemovalPolicy,
        }),
      }),
      environment: {
        PORT: "8000",
        DATABASE_HOST: database.dbInstanceEndpointAddress,
        DATABASE_PORT: database.dbInstanceEndpointPort,
        DATABASE_NAME: "opspilot",
        CORS_ORIGINS: normalizedWebUrl,
        MCP_SERVER_URL: "http://opspilot-mcp.local:8001/mcp",
        RUN_INLINE_WORKER: isDevProfile ? "1" : "false",
        CONTROL_PLANE_ADMIN_USER: enableGoogleAuth
          ? "admin"
          : (process.env.CONTROL_PLANE_ADMIN_USER ?? "admin"),
        COGNITO_REGION: enableGoogleAuth ? REGION : "",
        COGNITO_USER_POOL_ID: userPool?.userPoolId ?? "",
        COGNITO_APP_CLIENT_ID: userPoolClient?.userPoolClientId ?? "",
        GOOGLE_ALLOWED_EMAILS: googleAllowedEmails,
        ENABLE_LOCAL_OPERATOR_AUTH: enableGoogleAuth ? "false" : "true",
        LANGFUSE_PUBLIC_KEY: langfusePublicKey,
        LANGFUSE_HOST: langfuseHost,
        LANGFUSE_ENVIRONMENT: "production",
        N8N_BASE_URL: n8nBaseUrl,
      },
      secrets: {
        DATABASE_USER: ecs.Secret.fromSecretsManager(database.secret!, "username"),
        DATABASE_PASSWORD: ecs.Secret.fromSecretsManager(database.secret!, "password"),
        OPSPILOT_API_SECRET: ecs.Secret.fromSecretsManager(appSecrets.apiSecret),
        MCP_AUTH_TOKEN: ecs.Secret.fromSecretsManager(appSecrets.mcpToken),
        ...(localOperatorSecrets
          ? {
              CONTROL_PLANE_ADMIN_PASSWORD: ecs.Secret.fromSecretsManager(
                localOperatorSecrets.adminPassword,
              ),
              CONTROL_PLANE_JWT_SECRET: ecs.Secret.fromSecretsManager(
                localOperatorSecrets.jwtSecret,
              ),
            }
          : {}),
        ...optionalSecretEnvironment(apiWorkerOptionalSecrets),
      },
      healthCheck: {
        command: ["CMD-SHELL", "python -c \"import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3)\""],
        interval: cdk.Duration.seconds(30),
        timeout: cdk.Duration.seconds(5),
        retries: 3,
        startPeriod: cdk.Duration.seconds(60),
      },
    });
    apiContainer.addPortMappings({ containerPort: 8000, protocol: ecs.Protocol.TCP });

    const mcpTask = new ecs.FargateTaskDefinition(this, "McpTask", {
      cpu: 512,
      memoryLimitMiB: 1024,
      executionRole: mcpExecutionRole,
      family: "opspilot-mcp",
    });
    const mcpContainer = mcpTask.addContainer("McpContainer", {
      containerName: "mcp",
      image: ecs.ContainerImage.fromEcrRepository(repositories.mcp, "bootstrap"),
      logging: ecs.LogDrivers.awsLogs({
        streamPrefix: "mcp",
        logGroup: new logs.LogGroup(this, "McpLogGroup", {
          logGroupName: "/opspilot/mcp",
          retention: logs.RetentionDays.ONE_MONTH,
          removalPolicy: this.resourceRemovalPolicy,
        }),
      }),
      environment: {
        PORT: "8001",
        MCP_TRANSPORT: "streamable-http",
        N8N_BASE_URL: n8nBaseUrl,
        DATABASE_HOST: database.dbInstanceEndpointAddress,
        DATABASE_PORT: database.dbInstanceEndpointPort,
        DATABASE_NAME: "opspilot",
      },
      secrets: {
        DATABASE_USER: ecs.Secret.fromSecretsManager(database.secret!, "username"),
        DATABASE_PASSWORD: ecs.Secret.fromSecretsManager(database.secret!, "password"),
        OPSPILOT_API_SECRET: ecs.Secret.fromSecretsManager(appSecrets.apiSecret),
        MCP_AUTH_TOKEN: ecs.Secret.fromSecretsManager(appSecrets.mcpToken),
        ...optionalSecretEnvironment(["GEMINI_API_KEY", "N8N_WEBHOOK_SECRET"]),
      },
      healthCheck: {
        command: ["CMD-SHELL", "python -c \"import urllib.request; urllib.request.urlopen('http://127.0.0.1:8001/health', timeout=3)\""],
        interval: cdk.Duration.seconds(30),
        timeout: cdk.Duration.seconds(5),
        retries: 3,
        startPeriod: cdk.Duration.seconds(60),
      },
    });
    mcpContainer.addPortMappings({ containerPort: 8001, protocol: ecs.Protocol.TCP });

    const workerTask = new ecs.FargateTaskDefinition(this, "WorkerTask", {
      cpu: 512,
      memoryLimitMiB: 1024,
      executionRole: workerExecutionRole,
      family: "opspilot-worker",
    });
    const workerLogGroup = new logs.LogGroup(this, "WorkerLogGroup", {
      logGroupName: "/opspilot/worker",
      retention: logs.RetentionDays.ONE_MONTH,
      removalPolicy: this.resourceRemovalPolicy,
    });
    workerTask.addContainer("WorkerContainer", {
      containerName: "worker",
      image: ecs.ContainerImage.fromEcrRepository(repositories.api, "bootstrap"),
      command: ["python", "-m", "services.api.app.worker"],
      logging: ecs.LogDrivers.awsLogs({
        streamPrefix: "worker",
        logGroup: workerLogGroup,
      }),
      environment: {
        DATABASE_HOST: database.dbInstanceEndpointAddress,
        DATABASE_PORT: database.dbInstanceEndpointPort,
        DATABASE_NAME: "opspilot",
        LANGFUSE_PUBLIC_KEY: langfusePublicKey,
        LANGFUSE_HOST: langfuseHost,
        LANGFUSE_ENVIRONMENT: "production",
      },
      secrets: {
        DATABASE_USER: ecs.Secret.fromSecretsManager(database.secret!, "username"),
        DATABASE_PASSWORD: ecs.Secret.fromSecretsManager(database.secret!, "password"),
        ...optionalSecretEnvironment(workerOptionalSecretNames),
      },
    });

    const workerDlqMetric = new logs.MetricFilter(this, "WorkerDlqMetricFilter", {
      logGroup: workerLogGroup,
      metricNamespace: "OpsPilot/Worker",
      metricName: "DlqTransitionCount",
      metricValue: "1",
      defaultValue: 0,
      filterPattern: logs.FilterPattern.stringValue(
        "$.event",
        "=",
        "worker.dlq.transitioned",
      ),
    });
    new cloudwatch.Alarm(this, "WorkerDlqAlarm", {
      alarmName: "opspilot-worker-dlq",
      alarmDescription:
        "A worker event was persisted to the dead-letter queue; log event carries no payload.",
      metric: workerDlqMetric.metric({
        statistic: "sum",
        period: cdk.Duration.minutes(5),
      }),
      threshold: 1,
      evaluationPeriods: 1,
      datapointsToAlarm: 1,
      comparisonOperator: cloudwatch.ComparisonOperator.GREATER_THAN_OR_EQUAL_TO_THRESHOLD,
      treatMissingData: cloudwatch.TreatMissingData.NOT_BREACHING,
    });

    const migrationTask = new ecs.FargateTaskDefinition(this, "MigrationTask", {
      cpu: 512,
      memoryLimitMiB: 1024,
      executionRole: migrationExecutionRole,
      family: "opspilot-migration",
    });
    migrationTask.addContainer("MigrationContainer", {
      containerName: "migration",
      image: ecs.ContainerImage.fromEcrRepository(repositories.api, "bootstrap"),
      command: ["alembic", "upgrade", "head"],
      logging: ecs.LogDrivers.awsLogs({
        streamPrefix: "migration",
        logGroup: new logs.LogGroup(this, "MigrationLogGroup", {
          logGroupName: "/opspilot/migration",
          retention: logs.RetentionDays.ONE_MONTH,
          removalPolicy: this.resourceRemovalPolicy,
        }),
      }),
      environment: {
        DATABASE_HOST: database.dbInstanceEndpointAddress,
        DATABASE_PORT: database.dbInstanceEndpointPort,
        DATABASE_NAME: "opspilot",
      },
      secrets: {
        DATABASE_USER: ecs.Secret.fromSecretsManager(database.secret!, "username"),
        DATABASE_PASSWORD: ecs.Secret.fromSecretsManager(database.secret!, "password"),
      },
    });

    const webTask = new ecs.FargateTaskDefinition(this, "WebTask", {
      cpu: 512,
      memoryLimitMiB: 1024,
      executionRole: webExecutionRole,
      family: "opspilot-web",
    });
    const webContainer = webTask.addContainer("WebContainer", {
      containerName: "web",
      image: ecs.ContainerImage.fromEcrRepository(repositories.web, "bootstrap"),
      logging: ecs.LogDrivers.awsLogs({
        streamPrefix: "web",
        logGroup: new logs.LogGroup(this, "WebLogGroup", {
          logGroupName: "/opspilot/web",
          retention: logs.RetentionDays.ONE_MONTH,
          removalPolicy: this.resourceRemovalPolicy,
        }),
      }),
      environment: { PORT: "3000", HOSTNAME: "0.0.0.0" },
      healthCheck: {
        command: [
          "CMD-SHELL",
          "node -e \"fetch('http://127.0.0.1:3000').then(r=>process.exit(r.ok?0:1)).catch(()=>process.exit(1))\"",
        ],
        interval: cdk.Duration.seconds(30),
        timeout: cdk.Duration.seconds(5),
        retries: 3,
        startPeriod: cdk.Duration.seconds(60),
      },
    });
    webContainer.addPortMappings({ containerPort: 3000, protocol: ecs.Protocol.TCP });

    const configuredServiceCount = this.node.tryGetContext("serviceDesiredCount");
    const serviceDesiredCount =
      configuredServiceCount === undefined ? 1 : Number(configuredServiceCount);
    if (!Number.isInteger(serviceDesiredCount) || serviceDesiredCount < 0 || serviceDesiredCount > 1) {
      throw new Error("serviceDesiredCount must be 0 (initial image bootstrap) or 1");
    }

    const apiService = new ecs.FargateService(this, "ApiService", {
      cluster,
      serviceName: "opspilot-api",
      taskDefinition: apiTask,
      desiredCount: serviceDesiredCount,
      assignPublicIp: false,
      securityGroups: [apiSecurityGroup],
      vpcSubnets: { subnetType: ec2.SubnetType.PRIVATE_WITH_EGRESS },
      cloudMapOptions: { name: "api", container: apiContainer, containerPort: 8000 },
      circuitBreaker: { rollback: true },
      minHealthyPercent: 100,
      maxHealthyPercent: 200,
    });
    const mcpService = new ecs.FargateService(this, "McpService", {
      cluster,
      serviceName: "opspilot-mcp",
      taskDefinition: mcpTask,
      desiredCount: serviceDesiredCount,
      assignPublicIp: false,
      securityGroups: [mcpSecurityGroup],
      vpcSubnets: { subnetType: ec2.SubnetType.PRIVATE_WITH_EGRESS },
      cloudMapOptions: { name: "opspilot-mcp", container: mcpContainer, containerPort: 8001 },
      circuitBreaker: { rollback: true },
      minHealthyPercent: 100,
      maxHealthyPercent: 200,
    });
    const workerService = new ecs.FargateService(this, "WorkerService", {
      cluster,
      serviceName: "opspilot-worker",
      taskDefinition: workerTask,
      desiredCount: isDevProfile ? 0 : serviceDesiredCount,
      assignPublicIp: false,
      securityGroups: [workerSecurityGroup],
      vpcSubnets: { subnetType: ec2.SubnetType.PRIVATE_WITH_EGRESS },
      circuitBreaker: { rollback: true },
      minHealthyPercent: 100,
      maxHealthyPercent: 200,
    });
    const webService = new ecs.FargateService(this, "WebService", {
      cluster,
      serviceName: "opspilot-web",
      taskDefinition: webTask,
      desiredCount: serviceDesiredCount,
      assignPublicIp: false,
      securityGroups: [webSecurityGroup],
      vpcSubnets: { subnetType: ec2.SubnetType.PRIVATE_WITH_EGRESS },
      circuitBreaker: { rollback: true },
      minHealthyPercent: 100,
      maxHealthyPercent: 200,
    });
    database.connections.allowDefaultPortFrom(apiSecurityGroup, "API to PostgreSQL");
    database.connections.allowDefaultPortFrom(mcpSecurityGroup, "MCP to PostgreSQL");
    database.connections.allowDefaultPortFrom(workerSecurityGroup, "Worker to PostgreSQL");
    database.connections.allowDefaultPortFrom(migrationSecurityGroup, "Migration to PostgreSQL");

    loadBalancer.addListener("HttpRedirectListener", {
      port: 80,
      open: false,
    }).addAction("RedirectToHttps", {
      action: elbv2.ListenerAction.redirect({
        protocol: "HTTPS",
        port: "443",
        permanent: true,
      }),
    });
    const httpsListener = loadBalancer.addListener("HttpsListener", {
      port: 443,
      certificates: [certificate],
      sslPolicy: elbv2.SslPolicy.RECOMMENDED_TLS,
      open: false,
    });
    httpsListener.addTargets("WebTargets", {
      port: 3000,
      protocol: elbv2.ApplicationProtocol.HTTP,
      targets: [webService],
      healthCheck: {
        path: "/",
        healthyHttpCodes: "200-399",
        interval: cdk.Duration.seconds(30),
        timeout: cdk.Duration.seconds(5),
        healthyThresholdCount: 2,
        unhealthyThresholdCount: 3,
      },
    });
    const apiRouteSets = [
      ["/health", "/ingest*", "/kb/*", "/auth/*", "/admin/*"],
      ["/cron/*", "/openapi.json", "/docs", "/redoc"],
    ];
    apiRouteSets.forEach((paths, index) => {
      httpsListener.addTargets(`ApiTargets${index + 1}`, {
        priority: 10 + index,
        conditions: [elbv2.ListenerCondition.pathPatterns(paths)],
        port: 8000,
        protocol: elbv2.ApplicationProtocol.HTTP,
        targets: [apiService],
        healthCheck: {
          path: "/health",
          healthyHttpCodes: "200",
          interval: cdk.Duration.seconds(30),
          timeout: cdk.Duration.seconds(5),
          healthyThresholdCount: 2,
          unhealthyThresholdCount: 3,
        },
      });
    });

    const oidcProvider = new iam.OpenIdConnectProvider(this, "GitHubOidcProvider", {
      url: "https://token.actions.githubusercontent.com",
      clientIds: ["sts.amazonaws.com"],
    });
    const githubActionsRole = new iam.Role(this, "GitHubActionsRole", {
      roleName: "opspilot-github-actions-deploy",
      description: "GitHub Actions OIDC role for the protected production environment",
      assumedBy: new iam.FederatedPrincipal(
        oidcProvider.openIdConnectProviderArn,
        {
          StringEquals: {
            "token.actions.githubusercontent.com:aud": "sts.amazonaws.com",
            "token.actions.githubusercontent.com:sub": [
              `repo:${GITHUB_REPOSITORY}:environment:production`,
              `repo:${GITHUB_IMMUTABLE_REPOSITORY}:environment:production`,
            ],
          },
        },
        "sts:AssumeRoleWithWebIdentity",
      ),
    });
    Object.values(repositories).forEach((repository) =>
      repository.grantPullPush(githubActionsRole),
    );
    githubActionsRole.addToPolicy(
      new iam.PolicyStatement({
        actions: ["ecr:DescribeImages"],
        resources: Object.values(repositories).map((repository) => repository.repositoryArn),
      }),
    );
    githubActionsRole.addToPolicy(
      new iam.PolicyStatement({
        actions: ["ecs:DescribeTaskDefinition", "ecs:RegisterTaskDefinition"],
        resources: ["*"],
      }),
    );
    githubActionsRole.addToPolicy(
      new iam.PolicyStatement({
        actions: ["ecs:DescribeServices"],
        resources: [
          apiService.serviceArn,
          mcpService.serviceArn,
          workerService.serviceArn,
          webService.serviceArn,
        ],
      }),
    );
    githubActionsRole.addToPolicy(
      new iam.PolicyStatement({
        actions: ["ecs:UpdateService"],
        resources: [
          apiService.serviceArn,
          mcpService.serviceArn,
          workerService.serviceArn,
          webService.serviceArn,
        ],
      }),
    );
    githubActionsRole.addToPolicy(
      new iam.PolicyStatement({
        actions: ["ecs:RunTask"],
        resources: [
          this.formatArn({
            service: "ecs",
            resource: "task-definition",
            resourceName: "opspilot-migration:*",
          }),
          cluster.clusterArn,
        ],
      }),
    );
    githubActionsRole.addToPolicy(
      new iam.PolicyStatement({
        actions: ["ecs:DescribeTasks"],
        resources: ["*"],
      }),
    );
    githubActionsRole.addToPolicy(
      new iam.PolicyStatement({
        actions: ["cloudformation:DescribeStacks"],
        resources: [
          this.formatArn({
            service: "cloudformation",
            resource: "stack",
            resourceName: `${this.stackName}/*`,
          }),
        ],
      }),
    );
    githubActionsRole.addToPolicy(
      new iam.PolicyStatement({
        actions: ["iam:PassRole"],
        resources: [
          apiTask.taskRole.roleArn,
          mcpTask.taskRole.roleArn,
          workerTask.taskRole.roleArn,
          migrationTask.taskRole.roleArn,
          webTask.taskRole.roleArn,
          apiExecutionRole.roleArn,
          mcpExecutionRole.roleArn,
          workerExecutionRole.roleArn,
          migrationExecutionRole.roleArn,
          webExecutionRole.roleArn,
        ],
        conditions: {
          StringEquals: { "iam:PassedToService": "ecs-tasks.amazonaws.com" },
        },
      }),
    );

    new cdk.CfnOutput(this, "ApiUrl", {
      value: apiUrl,
      description: "Same-origin HTTPS API URL; web API base path is /",
    });
    new cdk.CfnOutput(this, "WebUrl", {
      value: normalizedWebUrl,
      description: "Public HTTPS OpsPilot web endpoint",
    });
    new cdk.CfnOutput(this, "PublicHostname", {
      value: publicWebHostname.valueAsString,
      description: "DNS hostname covered by the ACM certificate",
    });
    new cdk.CfnOutput(this, "LoadBalancerDnsName", {
      value: loadBalancer.loadBalancerDnsName,
      description: "ALB DNS target for the PublicHostname DNS alias/CNAME",
    });
    new cdk.CfnOutput(this, "McpServiceUrl", {
      value: "http://opspilot-mcp.local:8001/mcp",
      description: "Private Cloud Map URL reachable from the API service",
    });
    new cdk.CfnOutput(this, "DatabaseName", { value: "opspilot" });
    new cdk.CfnOutput(this, "EcrApiRepositoryUri", {
      value: repositories.api.repositoryUri,
      description: "Immutable API image repository",
    });
    new cdk.CfnOutput(this, "EcrMcpRepositoryUri", {
      value: repositories.mcp.repositoryUri,
      description: "Immutable MCP image repository",
    });
    new cdk.CfnOutput(this, "EcrWebRepositoryUri", {
      value: repositories.web.repositoryUri,
      description: "Immutable web image repository",
    });
    new cdk.CfnOutput(this, "EcsClusterName", { value: cluster.clusterName });
    new cdk.CfnOutput(this, "ApiServiceName", { value: apiService.serviceName });
    new cdk.CfnOutput(this, "McpServiceName", { value: mcpService.serviceName });
    new cdk.CfnOutput(this, "WorkerServiceName", { value: workerService.serviceName });
    new cdk.CfnOutput(this, "WebServiceName", { value: webService.serviceName });
    new cdk.CfnOutput(this, "ApiTaskDefinitionArn", { value: apiTask.taskDefinitionArn });
    new cdk.CfnOutput(this, "McpTaskDefinitionArn", { value: mcpTask.taskDefinitionArn });
    new cdk.CfnOutput(this, "WorkerTaskDefinitionArn", { value: workerTask.taskDefinitionArn });
    new cdk.CfnOutput(this, "WebTaskDefinitionArn", { value: webTask.taskDefinitionArn });
    new cdk.CfnOutput(this, "MigrationTaskDefinitionArn", {
      value: migrationTask.taskDefinitionArn,
      description: "Run as a one-off task before rolling out API, worker, or MCP services",
    });
    new cdk.CfnOutput(this, "ApiPrivateSubnets", {
      value: vpc.privateSubnets.map((subnet) => subnet.subnetId).join(","),
    });
    new cdk.CfnOutput(this, "ApiSecurityGroupId", { value: apiSecurityGroup.securityGroupId });
    new cdk.CfnOutput(this, "MigrationSecurityGroupId", {
      value: migrationSecurityGroup.securityGroupId,
    });
    new cdk.CfnOutput(this, "CognitoRegion", { value: enableGoogleAuth ? REGION : "" });
    new cdk.CfnOutput(this, "CognitoUserPoolId", { value: userPool?.userPoolId ?? "" });
    new cdk.CfnOutput(this, "CognitoAppClientId", {
      value: userPoolClient?.userPoolClientId ?? "",
    });
    new cdk.CfnOutput(this, "CognitoDomain", {
      value: userPoolDomain ? userPoolDomain.baseUrl() : "",
    });
    new cdk.CfnOutput(this, "CognitoRedirectUri", {
      value: enableGoogleAuth ? cognitoCallbackUrl : "",
    });
    new cdk.CfnOutput(this, "CognitoLogoutUri", {
      value: enableGoogleAuth ? normalizedWebUrl : "",
    });
    new cdk.CfnOutput(this, "EnableLocalOperatorAuth", {
      value: enableGoogleAuth ? "false" : "true",
    });
    new cdk.CfnOutput(this, "GitHubActionsRoleArn", {
      value: githubActionsRole.roleArn,
      description: "Set as the AWS_ROLE_ARN repository variable for GitHub Actions",
    });
    new cdk.CfnOutput(this, "DatabaseSecretArn", {
      value: database.secret!.secretArn,
      description: "RDS-generated credentials; tasks receive DATABASE_PASSWORD via ECS secrets",
    });
    new cdk.CfnOutput(this, "DatabaseEndpoint", {
      value: database.dbInstanceEndpointAddress,
      description: "Private PostgreSQL endpoint; application tasks receive it as DATABASE_HOST",
    });
    new cdk.CfnOutput(this, "AwsRegion", { value: this.region || REGION });
  }

  private generatedSecret(id: string, secretName: string): secretsmanager.Secret {
    return new secretsmanager.Secret(this, id, {
      secretName,
      generateSecretString: {
        passwordLength: 48,
        excludePunctuation: true,
      },
      removalPolicy: this.resourceRemovalPolicy,
    });
  }
}
