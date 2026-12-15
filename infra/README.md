# AWS infrastructure

`OpsPilotStack` is an AWS CDK v2 stack for `ap-southeast-1`. It creates a
two-AZ VPC (`maxAzs: 2` in both `prod` and `dev`, required by the ALB), two NAT
gateways in `prod` (one in `dev`), a public ALB, private ECS subnets, isolated
PostgreSQL subnets, ECS services, Cloud Map, optional Cognito Google auth, ECR,
Secrets Manager references, and CloudWatch logs/alarms. The production baseline
has one 0.5-vCPU / 1-GiB Fargate task each for API, worker, MCP, and web; in
`profile=dev`, `opspilot-api` sets `RUN_INLINE_WORKER=1` and `opspilot-worker`
stays at `desiredCount: 0`. The migration task uses the same size and runs only
during deployment. ECS services use safe rolling updates
(`minHealthyPercent: 100`, `maxHealthyPercent: 200`) and deployment
circuit-breaker rollback.

## Networking and database

The ALB requires an ACM certificate in `ap-southeast-1` covering the required
`PublicWebHostname` parameter. Point that hostname at the ALB DNS name from the
`LoadBalancerDnsName` output using a CNAME/alias in Cloudflare DNS (`proxied: false`); the stack
does not create DNS records. The HTTPS listener uses
`ELBSecurityPolicy-TLS13-1-2-2021-06`. Port 80 redirects to HTTPS on 443. The
HTTPS listener sends the current root API paths (`/health`, `/ingest*`, `/kb/*`,
`/auth/*`, `/admin/*`, `/cron/*`, `/openapi.json`, `/docs`, `/redoc`) to API;
other paths, including `/`, go to Next.js. Cognito redirects to the web root,
which the existing Next.js page handles. The web image gets
`NEXT_PUBLIC_API_BASE_URL=/`, so API calls stay same-origin and use the
unprefixed FastAPI paths.

MCP is private Cloud Map service `opspilot-mcp` in namespace `local`, giving
the exact URL `http://opspilot-mcp.local:8001/mcp`. Only the API security group
can connect to MCP. API, MCP, worker, and the one-off migration task each have
PostgreSQL ingress from their own security group; the database is not public.
The MCP `/health` endpoint performs a database readiness probe and is used by
the ECS container health check; protocol requests require `MCP_AUTH_TOKEN`.

RDS is PostgreSQL 17.2, `db.t4g.micro`, Multi-AZ, encrypted, 20-GiB initial
storage with 100-GiB autoscaling ceiling, seven-day backups, and deletion
protection. ECS receives `DATABASE_HOST`, `DATABASE_PORT`,
`DATABASE_NAME=opspilot`, and `DATABASE_USER`/`DATABASE_PASSWORD` from the
generated RDS secret's JSON keys. Only each task's ECS execution role can read
its injected secrets; runtime creates `DATABASE_URL` and `DATABASE_URL_SYNC`
with `sslmode=require`.

## Cognito and secrets

By default (`-c enableGoogleAuth=true`), the user pool has Google federation enabled. Stack parameters require
`CertificateArn`, `GoogleClientId`, and `PublicWebHostname`; pre-create
`opspilot/runtime/google-oauth-client` in Secrets Manager with JSON key
`client_secret`. Cognito redirects to
`https://PublicWebHostname/` and logs out to
`https://PublicWebHostname/`. The web build receives
`NEXT_PUBLIC_COGNITO_DOMAIN`, `NEXT_PUBLIC_COGNITO_CLIENT_ID`,
`NEXT_PUBLIC_COGNITO_REDIRECT_URI`, `NEXT_PUBLIC_COGNITO_LOGOUT_URI`, and
`NEXT_PUBLIC_ENABLE_LOCAL_OPERATOR_AUTH` as
build args. Stack outputs include `CognitoRegion`, `CognitoUserPoolId`,
`CognitoAppClientId`, `CognitoDomain`, `CognitoRedirectUri`,
`CognitoLogoutUri`, and `EnableLocalOperatorAuth`.

When `-c enableGoogleAuth=false` is passed, Cognito resources and the
`GoogleClientId` parameter are omitted, `ENABLE_LOCAL_OPERATOR_AUTH=true` is
set on `opspilot-api`, `EnableLocalOperatorAuth` outputs `"true"`, and
`CONTROL_PLANE_ADMIN_PASSWORD` (`opspilot/runtime/control-plane-admin-password`)
plus `CONTROL_PLANE_JWT_SECRET` (`opspilot/runtime/control-plane-jwt-secret`)
are injected from Secrets Manager.

Generated application secrets are injected as `OPSPILOT_API_SECRET` and
`MCP_AUTH_TOKEN` from `opspilot/runtime/api-secret` and
`opspilot/runtime/mcp-auth-token`. With `enableGoogleAuth=true`, production sets
`ENABLE_LOCAL_OPERATOR_AUTH=false` and local operator JWT/password credentials
are not injected.

Optional integration credentials are absent by default. To enable them, create
and populate the required Secrets Manager secrets below as plain string values,
then synthesize/deploy with CDK context `-c enableOptionalIntegrations=true`
(optionally filtering to a comma-separated allowlist with
`-c optionalSecrets=KEY1,KEY2,...` so ECS tasks only reference secrets that
exist in Secrets Manager). Never put their values in CDK context, workflow
inputs, or source. API gets the requested list; worker gets only Gemini,
Langfuse, Slack bot, and Telegram bot credentials; MCP gets only Gemini and n8n
webhook credentials. Each execution role can read only secrets injected into its
own task; web has no application secret access.

| ECS environment variable | Secrets Manager name |
| --- | --- |
| `GEMINI_API_KEY` | `opspilot/runtime/gemini-api-key` |
| `OPENAI_API_KEY` | `opspilot/runtime/openai-api-key` |
| `ANTHROPIC_API_KEY` | `opspilot/runtime/anthropic-api-key` |
| `LANGFUSE_SECRET_KEY` | `opspilot/runtime/langfuse-secret-key` |
| `OPSPILOT_SECRET` | `opspilot/runtime/opspilot-secret` |
| `CRON_SECRET` | `opspilot/runtime/cron-secret` |
| `SLACK_CLIENT_SECRET` | `opspilot/runtime/slack-client-secret` |
| `SLACK_SIGNING_SECRET` | `opspilot/runtime/slack-signing-secret` |
| `SLACK_APP_TOKEN` | `opspilot/runtime/slack-app-token` |
| `SLACK_BOT_TOKEN` | `opspilot/runtime/slack-bot-token` |
| `TELEGRAM_BOT_TOKEN` | `opspilot/runtime/telegram-bot-token` |
| `TELEGRAM_WEBHOOK_SECRET` | `opspilot/runtime/telegram-webhook-secret` |
| `GMAIL_IMAP_APP_PASSWORD` | `opspilot/runtime/gmail-imap-app-password` |
| `N8N_API_KEY` | `opspilot/runtime/n8n-api-key` |
| `N8N_WEBHOOK_SECRET` | `opspilot/runtime/n8n-webhook-secret` |
| `JIRA_API_TOKEN` | `opspilot/runtime/jira-api-token` |
| `HUBSPOT_ACCESS_TOKEN` | `opspilot/runtime/hubspot-access-token` |

Set `GOOGLE_ALLOWED_EMAILS` in the CDK deployment environment. Non-secret
integration endpoints and identifiers (such as `N8N_BASE_URL` and
`JIRA_BASE_URL`) are configuration, not secret values. Set `N8N_BASE_URL` in
the CDK environment to enable the MCP webhook-backed tools. Set
`LANGFUSE_PUBLIC_KEY` in the CDK environment to enable tracing; the secret key
is supplied through Secrets Manager. The stack sets `LANGFUSE_ENVIRONMENT` to
`production`.

## Deployment and monitoring

The separate deployment workflow runs on pushes to `main` and
`workflow_dispatch` from `main`. It builds the root `Dockerfile.api`,
`Dockerfile.mcp`, and `Dockerfile.web` on GitHub-hosted runners and pushes
immutable commit-SHA images to ECR repositories `opspilot-api`,
`opspilot-mcp`, and `opspilot-web`. It checks each commit-SHA tag before
building to safely reuse images after a partial push. It registers API,
worker, MCP, web, and migration task-definition revisions with those exact
images, runs `alembic upgrade head` once as a Fargate task, then updates all
four services and waits for stability. It does not run `cdk deploy`.

GitHub Actions uses OIDC role `opspilot-github-actions-deploy`; set repository
Actions variable `AWS_ROLE_ARN` to output `GitHubActionsRoleArn`. The role trust
subject is `repo:jaypiasco/opspilot:environment:production`. Configure the
GitHub `production` environment to allow deployment from `main`; IAM also
requires OIDC `ref=refs/heads/main` and audience `sts.amazonaws.com`. ECR push
rights are scoped to the three application repositories; ECS update rights to
the four services; task registration to the `opspilot-*` task-definition
family; and `iam:PassRole` to the task and execution roles.

Initial provisioning is an operator action and has not been run here:

```sh
cd infra
npm ci
npx cdk bootstrap aws://ACCOUNT_ID/ap-southeast-1
npx cdk deploy OpsPilotStack \
  -c serviceDesiredCount=0 \
  -c enableOptionalIntegrations=false \
  --parameters OpsPilotStack:CertificateArn=ACM_CERTIFICATE_ARN \
  --parameters OpsPilotStack:GoogleClientId=GOOGLE_OAUTH_CLIENT_ID \
  --parameters OpsPilotStack:PublicWebHostname=YOUR_HOSTNAME
```

Before the first deploy, create the Google OAuth secret. Create optional
integration secrets only if enabling them. `serviceDesiredCount=0` permits
creation of the empty immutable ECR repositories without placeholder images.
Configure `AWS_ROLE_ARN` and the `production` environment, then dispatch the
deploy workflow; it publishes SHA images, runs the migration, and starts one
task per service. Normal subsequent CDK deployments default to one task per
service. Point `PublicWebHostname` at the ALB CNAME output after deployment.

The worker log group has a metric filter named
`opspilot-worker-dlq-transition`, matching JSON event
`{"event":"worker.dlq.transitioned"}` into `OpsPilot/Worker` metric
`DlqTransitionCount`. Alarm `opspilot-worker-dlq` triggers at one or more
transitions in a five-minute period. Runtime must emit that payload-free event
only after the database `dlq` status update commits. The worker emits the event
with only event ID and attempt count after commit, and focused tests verify the
ordering; CloudWatch metric behavior remains unverified until deployed.

RDS deletion protection and retain policies on the database, ECR repositories,
runtime secrets, Cognito, and log groups guard stack deletion by default. Stack
cleanup is opt-in only. After an approved database backup, inspect the change
set first and explicitly approve the destructive diff:

```sh
npx cdk diff OpsPilotStack -c allowDataDeletion=true
npx cdk deploy OpsPilotStack -c allowDataDeletion=true
npx cdk destroy OpsPilotStack -c allowDataDeletion=true
```

The opt-in deploy is required: `cdk destroy -c allowDataDeletion=true` alone
does not update the existing CloudFormation template's RDS deletion protection
or deletion policies. Verify the deploy updated those settings before
destroying. Never use that context for production data without an approved
backup and explicit deletion review. CI never bootstraps, deploys, destroys, or
mutates AWS.

## Local validation

From `infra/`, run:

```sh
npm ci
npm run build
npm test
npm run synth
```

These are local template checks and do not deploy or mutate AWS resources.
