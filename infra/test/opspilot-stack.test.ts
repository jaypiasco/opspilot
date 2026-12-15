import * as cdk from "aws-cdk-lib";
import { Template, Match } from "aws-cdk-lib/assertions";
import { OpsPilotStack } from "../lib/opspilot-stack";

describe("OpsPilotStack", () => {
  const app = new cdk.App();
  const stack = new OpsPilotStack(app, "TestStack", {
    env: { account: "111111111111", region: "ap-southeast-1" },
  });
  const template = Template.fromStack(stack);

  test("defaults to the production profile", () => {
    template.resourceCountIs("AWS::EC2::NatGateway", 2);
    template.hasResourceProperties("AWS::RDS::DBInstance", { MultiAZ: true });
    template.resourceCountIs("AWS::ECS::Service", 4);
    template.hasResourceProperties("AWS::ECS::TaskDefinition", {
      Family: "opspilot-api",
      ContainerDefinitions: Match.arrayWith([
        Match.objectLike({
          Environment: Match.arrayWith([
            { Name: "RUN_INLINE_WORKER", Value: "false" },
          ]),
        }),
      ]),
    });
  });

  test("dev profile uses two AZs for the ALB, a single NAT gateway, a single-AZ database, and runs the worker inline", () => {
    const devApp = new cdk.App({ context: { profile: "dev" } });
    const devStack = new OpsPilotStack(devApp, "DevStack", {
      env: { account: "111111111111", region: "ap-southeast-1" },
    });
    const devTemplate = Template.fromStack(devStack);

    devTemplate.resourceCountIs("AWS::EC2::Subnet", 6);
    devTemplate.resourceCountIs("AWS::EC2::NatGateway", 1);
    devTemplate.hasResourceProperties("AWS::RDS::DBInstance", {
      DBInstanceClass: "db.t4g.micro",
      MultiAZ: false,
    });
    devTemplate.resourceCountIs("AWS::ECS::Service", 4);
    devTemplate.resourcePropertiesCountIs("AWS::ECS::Service", {
      DesiredCount: 1,
      LaunchType: "FARGATE",
    }, 3);
    devTemplate.hasResourceProperties("AWS::ECS::Service", {
      ServiceName: "opspilot-worker",
      DesiredCount: 0,
      LaunchType: "FARGATE",
    });
    devTemplate.resourceCountIs("AWS::ECS::TaskDefinition", 5);
    devTemplate.hasResourceProperties("AWS::ECS::TaskDefinition", {
      Family: "opspilot-api",
      ContainerDefinitions: Match.arrayWith([
        Match.objectLike({
          Environment: Match.arrayWith([
            { Name: "RUN_INLINE_WORKER", Value: "1" },
          ]),
        }),
      ]),
    });
    devTemplate.hasResourceProperties("AWS::ECS::TaskDefinition", {
      Family: "opspilot-worker",
    });
    devTemplate.hasResourceProperties("AWS::Logs::LogGroup", {
      LogGroupName: "/opspilot/worker",
    });
    devTemplate.hasResourceProperties("AWS::CloudWatch::Alarm", {
      AlarmName: "opspilot-worker-dlq",
    });
    devTemplate.hasOutput("WorkerServiceName", {});
    devTemplate.hasOutput("WorkerTaskDefinitionArn", {});
  });

  test("rejects an unsupported CDK profile", () => {
    const invalidApp = new cdk.App({ context: { profile: "staging" } });
    expect(() => new OpsPilotStack(invalidApp, "InvalidStack", {
      env: { account: "111111111111", region: "ap-southeast-1" },
    })).toThrow('profile must be either "dev" or "prod"');
  });

  test("keeps the encrypted PostgreSQL database private, multi-AZ, and deletion protected", () => {
    template.hasResourceProperties("AWS::RDS::DBInstance", {
      DBInstanceClass: "db.t4g.micro",
      Engine: "postgres",
      EngineVersion: "17",
      MultiAZ: true,
      PubliclyAccessible: false,
      StorageEncrypted: true,
      DeletionProtection: true,
    });
    template.hasResource("AWS::RDS::DBInstance", {
      UpdateReplacePolicy: "Retain",
      DeletionPolicy: "Retain",
    });
  });

  test("runs four one-task Fargate services in private subnets", () => {
    template.resourceCountIs("AWS::ECS::Service", 4);
    template.resourcePropertiesCountIs("AWS::ECS::Service", {
      DesiredCount: 1,
      LaunchType: "FARGATE",
      NetworkConfiguration: {
        AwsvpcConfiguration: Match.objectLike({ AssignPublicIp: "DISABLED" }),
      },
    }, 4);
  });

  test("requires TLS and routes the UI/API through one HTTPS listener", () => {
    template.hasResourceProperties("AWS::ElasticLoadBalancingV2::LoadBalancer", {
      Scheme: "internet-facing",
    });
    template.hasResourceProperties("AWS::ElasticLoadBalancingV2::Listener", {
      Port: 80,
      Protocol: "HTTP",
      DefaultActions: Match.arrayWith([
        Match.objectLike({ Type: "redirect", RedirectConfig: { Protocol: "HTTPS" } }),
      ]),
    });
    template.hasResourceProperties("AWS::ElasticLoadBalancingV2::Listener", {
      Port: 443,
      Protocol: "HTTPS",
      SslPolicy: "ELBSecurityPolicy-TLS13-1-2-2021-06",
      Certificates: Match.anyValue(),
    });
    template.hasResourceProperties("AWS::ElasticLoadBalancingV2::ListenerRule", {
      Priority: 10,
      Conditions: Match.arrayWith([
        Match.objectLike({
          Field: "path-pattern",
          PathPatternConfig: {
            Values: Match.arrayWith(["/health", "/ingest*", "/kb/*", "/auth/*", "/admin/*"]),
          },
        }),
      ]),
    });
    template.hasResourceProperties("AWS::ElasticLoadBalancingV2::ListenerRule", {
      Priority: 11,
      Conditions: Match.arrayWith([
        Match.objectLike({
          Field: "path-pattern",
          PathPatternConfig: {
            Values: Match.arrayWith(["/cron/*", "/openapi.json", "/docs", "/redoc"]),
          },
        }),
      ]),
    });
    template.resourceCountIs("AWS::ElasticLoadBalancingV2::Listener", 2);
    template.hasParameter("CertificateArn", { Type: "String", MinLength: 1 });
    template.hasParameter("PublicWebHostname", { Type: "String", MinLength: 1 });
  });

  test("uses immutable images and retains all three service repositories", () => {
    template.resourceCountIs("AWS::ECR::Repository", 3);
    template.resourcePropertiesCountIs("AWS::ECR::Repository", {
      ImageScanningConfiguration: { ScanOnPush: true },
      ImageTagMutability: "IMMUTABLE",
    }, 3);
    for (const repositoryName of ["opspilot-api", "opspilot-mcp", "opspilot-web"]) {
      template.hasResourceProperties("AWS::ECR::Repository", { RepositoryName: repositoryName });
    }
    template.hasResource("AWS::ECR::Repository", {
      UpdateReplacePolicy: "Retain",
      DeletionPolicy: "Retain",
    });
  });

  test("restricts MCP ingress to the API and allows PostgreSQL from all DB clients", () => {
    template.resourcePropertiesCountIs("AWS::EC2::SecurityGroupIngress", {
      IpProtocol: "tcp",
      FromPort: 8001,
      ToPort: 8001,
    }, 1);
    for (const description of [
      "API to PostgreSQL",
      "MCP to PostgreSQL",
      "Worker to PostgreSQL",
      "Migration to PostgreSQL",
    ]) {
      template.hasResourceProperties("AWS::EC2::SecurityGroupIngress", {
        Description: description,
        IpProtocol: "tcp",
        SourceSecurityGroupId: Match.anyValue(),
      });
    }
  });

  test("uses the MCP database readiness endpoint for container health", () => {
    template.hasResourceProperties("AWS::ECS::TaskDefinition", {
      Family: "opspilot-mcp",
      ContainerDefinitions: Match.arrayWith([
        Match.objectLike({
          HealthCheck: Match.objectLike({
            Command: Match.arrayWith([
              "CMD-SHELL",
              Match.stringLikeRegexp("/health"),
            ]),
          }),
        }),
      ]),
    });
  });

  test("configures Cognito Google federation and runtime DB secrets", () => {
    template.hasResourceProperties("AWS::Cognito::UserPoolIdentityProvider", {
      ProviderName: "Google",
      ProviderType: "Google",
      ProviderDetails: Match.objectLike({
        client_id: Match.anyValue(),
        client_secret: Match.anyValue(),
      }),
    });

    template.resourcePropertiesCountIs("AWS::ECS::TaskDefinition", {
      ContainerDefinitions: Match.arrayWith([
        Match.objectLike({
          Secrets: Match.arrayWith([
            Match.objectLike({ Name: "DATABASE_USER" }),
            Match.objectLike({ Name: "DATABASE_PASSWORD" }),
          ]),
        }),
      ]),
    }, 4);
    template.hasResourceProperties("AWS::Cognito::UserPoolClient", {
      SupportedIdentityProviders: ["Google"],
      CallbackURLs: [{
        "Fn::Join": ["", ["https://", { Ref: "PublicWebHostname" }]],
      }],
      LogoutURLs: [{
        "Fn::Join": ["", ["https://", { Ref: "PublicWebHostname" }]],
      }],
    });
    const outputs = template.toJSON().Outputs;
    expect(JSON.stringify(outputs.ApiUrl)).toContain("PublicWebHostname");
    expect(JSON.stringify(outputs.WebUrl)).toContain("PublicWebHostname");
    expect(JSON.stringify(outputs.CognitoDomain.Value)).toContain("https://");
    expect(JSON.stringify(outputs.CognitoDomain.Value)).toContain("UserPoolUserPoolDomain");
    expect(JSON.stringify(outputs.CognitoDomain.Value)).toContain(
      ".auth.ap-southeast-1.amazoncognito.com",
    );
    expect(outputs.CognitoRedirectUri.Value).toEqual(outputs.WebUrl.Value);
    expect(outputs.CognitoLogoutUri.Value).toEqual(outputs.WebUrl.Value);
    expect(outputs.EnableLocalOperatorAuth.Value).toBe("false");
    template.hasResourceProperties("AWS::Logs::MetricFilter", {
      FilterPattern: Match.stringLikeRegexp("worker\\.dlq\\.transitioned"),
      MetricTransformations: Match.arrayWith([
        Match.objectLike({
          MetricNamespace: "OpsPilot/Worker",
          MetricName: "DlqTransitionCount",
        }),
      ]),
    });
    template.hasResourceProperties("AWS::CloudWatch::Alarm", {
      AlarmName: "opspilot-worker-dlq",
      Threshold: 1,
      EvaluationPeriods: 1,
      Period: 300,
      Statistic: "Sum",
    });
    template.hasResourceProperties("AWS::ECS::TaskDefinition", {
      Family: "opspilot-worker",
      ContainerDefinitions: Match.arrayWith([
        Match.objectLike({
          Environment: Match.arrayWith([
            Match.objectLike({ Name: "LANGFUSE_PUBLIC_KEY" }),
            { Name: "LANGFUSE_HOST", Value: "https://jp.cloud.langfuse.com" },
            { Name: "LANGFUSE_ENVIRONMENT", Value: "production" },
          ]),
        }),
      ]),
    });
  });

  test("exports the runtime and deployment contracts", () => {
    template.hasOutput("ApiUrl", {});
    template.hasOutput("WebUrl", {});
    template.hasOutput("McpServiceUrl", {});
    template.hasOutput("EcrApiRepositoryUri", {});
    template.hasOutput("EcrMcpRepositoryUri", {});
    template.hasOutput("EcrWebRepositoryUri", {});
    template.hasOutput("GitHubActionsRoleArn", {});
    template.hasOutput("DatabaseEndpoint", {});
    template.hasOutput("DatabaseSecretArn", {});
    template.hasOutput("CognitoUserPoolId", {});
    template.hasOutput("CognitoAppClientId", {});
    template.hasOutput("MigrationTaskDefinitionArn", {});
    template.hasOutput("MigrationSecurityGroupId", {});
    template.hasOutput("WebServiceName", {});
    template.hasOutput("CognitoDomain", {});
    template.hasOutput("CognitoRedirectUri", {});
    template.hasOutput("CognitoLogoutUri", {});
    template.hasOutput("EnableLocalOperatorAuth", {});
    template.hasOutput("PublicHostname", {});
    template.hasOutput("LoadBalancerDnsName", {});
    template.hasResourceProperties("AWS::IAM::Role", {
      RoleName: "opspilot-github-actions-deploy",
      AssumeRolePolicyDocument: {
        Statement: Match.arrayWith([
          Match.objectLike({
            Action: "sts:AssumeRoleWithWebIdentity",
            Condition: {
              StringEquals: {
                "token.actions.githubusercontent.com:aud": "sts.amazonaws.com",
                "token.actions.githubusercontent.com:sub": [
                  "repo:jaypiasco/opspilot:environment:production",
                  "repo:jaypiasco@121612097/opspilot@1485670705:environment:production",
                ],
              },
            },
          }),
        ]),
      },
    });
  });

  test("supports enableGoogleAuth=false with local operator secrets and omits Cognito", () => {
    const localAuthApp = new cdk.App({
      context: { profile: "dev", enableGoogleAuth: false, serviceDesiredCount: 0 },
    });
    const localAuthStack = new OpsPilotStack(localAuthApp, "LocalAuthStack", {
      env: { account: "111111111111", region: "ap-southeast-1" },
    });
    const localAuthTemplate = Template.fromStack(localAuthStack);

    localAuthTemplate.resourceCountIs("AWS::Cognito::UserPool", 0);
    localAuthTemplate.resourceCountIs("AWS::Cognito::UserPoolDomain", 0);
    localAuthTemplate.resourceCountIs("AWS::Cognito::UserPoolIdentityProvider", 0);
    localAuthTemplate.resourceCountIs("AWS::Cognito::UserPoolClient", 0);
    expect(localAuthTemplate.toJSON().Parameters.GoogleClientId).toBeUndefined();

    localAuthTemplate.hasResourceProperties("AWS::ECS::TaskDefinition", {
      Family: "opspilot-api",
      ContainerDefinitions: Match.arrayWith([
        Match.objectLike({
          Environment: Match.arrayWith([
            { Name: "CONTROL_PLANE_ADMIN_USER", Value: "admin" },
            { Name: "COGNITO_USER_POOL_ID", Value: "" },
            { Name: "COGNITO_APP_CLIENT_ID", Value: "" },
            { Name: "ENABLE_LOCAL_OPERATOR_AUTH", Value: "true" },
          ]),
          Secrets: Match.arrayWith([
            Match.objectLike({ Name: "CONTROL_PLANE_ADMIN_PASSWORD" }),
            Match.objectLike({ Name: "CONTROL_PLANE_JWT_SECRET" }),
          ]),
        }),
      ]),
    });

    const outputs = localAuthTemplate.toJSON().Outputs;
    expect(outputs.EnableLocalOperatorAuth.Value).toBe("true");
    expect(outputs.CognitoDomain.Value).toBe("");
    expect(outputs.CognitoUserPoolId.Value).toBe("");
    expect(outputs.CognitoAppClientId.Value).toBe("");
  });

  test("supports complete secret ARNs via secretArns context for -secret suffixed secrets", () => {
    const jwtArn = "arn:aws:secretsmanager:ap-southeast-1:111111111111:secret:opspilot/runtime/control-plane-jwt-secret-AbCdEf";
    const cronArn = "arn:aws:secretsmanager:ap-southeast-1:111111111111:secret:opspilot/runtime/cron-secret-GhIjKl";
    const completeArnApp = new cdk.App({
      context: {
        profile: "dev",
        enableGoogleAuth: false,
        enableOptionalIntegrations: true,
        optionalSecrets: "CRON_SECRET",
        secretArns: {
          "opspilot/runtime/control-plane-jwt-secret": jwtArn,
          "opspilot/runtime/cron-secret": cronArn,
        },
      },
    });
    const completeArnStack = new OpsPilotStack(completeArnApp, "CompleteArnStack", {
      env: { account: "111111111111", region: "ap-southeast-1" },
    });
    const completeArnTemplate = Template.fromStack(completeArnStack);
    completeArnTemplate.hasResourceProperties("AWS::ECS::TaskDefinition", {
      Family: "opspilot-api",
      ContainerDefinitions: Match.arrayWith([
        Match.objectLike({
          Secrets: Match.arrayWith([
            { Name: "CONTROL_PLANE_JWT_SECRET", ValueFrom: jwtArn },
            { Name: "CRON_SECRET", ValueFrom: cronArn },
          ]),
        }),
      ]),
    });
  });

  test("filters optional integration secrets via optionalSecrets context", () => {
    const filteredApp = new cdk.App({
      context: {
        enableOptionalIntegrations: true,
        optionalSecrets: "GEMINI_API_KEY,SLACK_BOT_TOKEN",
      },
    });
    const filteredStack = new OpsPilotStack(filteredApp, "FilteredSecretsStack", {
      env: { account: "111111111111", region: "ap-southeast-1" },
    });
    const filteredTemplate = Template.fromStack(filteredStack);
    const apiTaskDef = filteredTemplate.findResources("AWS::ECS::TaskDefinition", {
      Properties: { Family: "opspilot-api" },
    });
    const apiSecrets = Object.values(apiTaskDef)[0].Properties.ContainerDefinitions[0].Secrets;
    const secretNames = apiSecrets.map((s: { Name: string }) => s.Name);
    expect(secretNames).toContain("GEMINI_API_KEY");
    expect(secretNames).toContain("SLACK_BOT_TOKEN");
    expect(secretNames).not.toContain("OPENAI_API_KEY");

    const invalidApp = new cdk.App({
      context: {
        enableOptionalIntegrations: true,
        optionalSecrets: "UNKNOWN_INTEGRATION_SECRET",
      },
    });
    expect(() => new OpsPilotStack(invalidApp, "InvalidSecretsStack", {
      env: { account: "111111111111", region: "ap-southeast-1" },
    })).toThrow("Unknown optionalSecrets key: UNKNOWN_INTEGRATION_SECRET");
  });

  test("supports an initial deployment with no image-dependent ECS tasks", () => {
    const bootstrapApp = new cdk.App({ context: { serviceDesiredCount: 0 } });
    const bootstrapStack = new OpsPilotStack(bootstrapApp, "BootstrapStack", {
      env: { account: "111111111111", region: "ap-southeast-1" },
    });
    Template.fromStack(bootstrapStack).resourcePropertiesCountIs(
      "AWS::ECS::Service",
      { DesiredCount: 0 },
      4,
    );
  });

  test("requires an explicit opt-in before destructive stack teardown", () => {
    const disposableApp = new cdk.App({ context: { allowDataDeletion: true } });
    const disposableStack = new OpsPilotStack(disposableApp, "DisposableStack", {
      env: { account: "111111111111", region: "ap-southeast-1" },
    });
    const disposableTemplate = Template.fromStack(disposableStack);
    disposableTemplate.hasResourceProperties("AWS::RDS::DBInstance", {
      DeletionProtection: false,
    });
    disposableTemplate.hasResource("AWS::RDS::DBInstance", {
      UpdateReplacePolicy: "Delete",
      DeletionPolicy: "Delete",
    });
  });
});
