# OpsPilot AWS Architecture

**Status:** Planned target architecture; not evidence of a deployed AWS environment  
**Region:** `ap-southeast-1`  
**Infrastructure as code:** AWS CDK, TypeScript (`infra/`; stack construct `OpsPilotStack`)  
**Availability Zones:** Two (`maxAzs: 2`, required for the ALB); development uses a single-AZ database and single NAT gateway

This document describes the AWS hosting target and the implementation validated by CDK/runtime checks; it does not claim that AWS has been deployed. The application hostname is `opspilot.fablemotion.me`; `fablemotion.me` is hosted on Cloudflare DNS (`fablemotion.me` zone). The ACM certificate and DNS records must be provisioned as described below. See [`specs.md`](../specs.md) for application contracts, data model, and SLOs.

## Request and trust-boundary flow

```text
Public ingress:
Internet -> shared public ALB (HTTP redirects to HTTPS)
  /health, /ingest*, /kb/*, /auth/*, /admin/*, /cron/*, /openapi.json, /docs, /redoc -> API
  all other paths -> web

Private VPC:
ECS Fargate services: web | API | MCP | worker (production; inline in dev)
API + worker -> RDS PostgreSQL 17 (Multi-AZ production; single-AZ dev)
MCP -> Cloud Map private DNS registration
API agent graph -> MCP service (private Streamable HTTP; bearer authorization)

 Cognito (Google IdP) -> operator sign-in
 Secrets Manager -> runtime secret references
 CloudWatch -> service logs, metrics; worker DLQ metric filter and alarm
 Langfuse -> LLM traces and evaluations
 GitHub Actions OIDC -> deployment role
```

Production uses four ECS Fargate services (web, API, MCP, worker) in private application subnets across two AZs. The `dev` CDK profile retains two AZs (`maxAzs: 2`) for the ALB, uses a single NAT gateway, a single-AZ `db.t4g.micro`, runs the worker inline with the API (`RUN_INLINE_WORKER="1"`), and keeps the `opspilot-worker` ECS service at `desiredCount: 0`. Production retains two NAT gateways, a Multi-AZ database, and a dedicated worker service (`desiredCount: 1`). The baseline uses one 0.5-vCPU/1-GiB task per deployed service; higher replica counts require a separate cost calculation. One internet-facing ALB is shared by web and API: HTTP redirects to HTTPS, and the HTTPS listener routes `/health`, `/ingest*`, `/kb/*`, `/auth/*`, `/admin/*`, `/cron/*`, `/openapi.json`, `/docs`, and `/redoc` to API; other paths route to web. The listener uses `ELBSecurityPolicy-TLS13-1-2-2021-06`.

The MCP service is registered in a private AWS Cloud Map namespace for service discovery. Its `streamable-http` endpoint is `http://opspilot-mcp.local:8001/mcp`; it is not exposed through the public ALB or a public IP. The agent graph consumes `MCP_SERVER_URL` to connect to this endpoint using the Streamable HTTP client and sends `Authorization: Bearer <MCP_AUTH_TOKEN>` on MCP requests. MCP ingress is limited by security group to the API task security group; `GET /health` is unauthenticated database readiness and is used by the ECS container health check, while MCP protocol requests require the bearer token. RDS accepts database traffic only from approved application task security groups; it has no public ingress. Application tasks receive only the outbound access required for approved external APIs and AWS services.

## Identity, secrets, and deployment

* **Operator identity:** The Cognito Hosted UI **authorization-code flow with PKCE** is implemented in the web client. `NEXT_PUBLIC_COGNITO_REDIRECT_URI` uses the HTTPS root URL (no callback rewrite). Sign-out calls the Cognito Hosted UI `/logout` endpoint and sets its `logout_uri` to the HTTPS root URL via `NEXT_PUBLIC_COGNITO_LOGOUT_URI`; infrastructure tests confirm that root URL in the Cognito logout allowlist. The `/logout` path is the Hosted UI endpoint, not the post-logout redirect URI. The API validates presented Cognito ID tokens using cached JWKS signature, issuer, client audience, expiry, `token_use=id`, verified email, and a non-empty operator email allowlist. Local HS256/password auth is available only when `ENABLE_LOCAL_OPERATOR_AUTH=true` and Cognito is not configured.
* **Runtime secrets:** AWS Secrets Manager stores database credentials, webhook/signing secrets, MCP bearer token, and LLM/SaaS credentials. CDK/task definitions contain secret references, not plaintext values. Grant each task role access only to the secrets it needs, avoid logging secret values, and define an owner-approved rotation procedure.
* **CI/CD identity:** `.github/workflows/deploy-aws.yml` obtains short-lived AWS credentials through OIDC, restricted to `jaypiasco/opspilot` on `main` and the `opspilot-github-actions-deploy` role. Configure the `AWS_ROLE_ARN` Actions variable with that role ARN. Separate deployment and runtime task roles; do not use long-lived AWS access keys. Do not require local Docker builds.
* **Network boundary:** Only the ALB accepts public application ingress. Keep ECS tasks private, restrict service-to-service ingress to required security groups and ports, and isolate database access from public and unrelated workloads. Do not expose MCP or PostgreSQL through public listeners.

The infrastructure injects database host/port/name and database username/password from the RDS secret; the runtime derives `DATABASE_URL` and `DATABASE_URL_SYNC` with `sslmode=require`. It also injects the following application settings; optional vendor credentials are added only when `enableOptionalIntegrations=true`:

| Scope | Runtime environment names |
| --- | --- |
| API/runtime | `PORT`, `DATABASE_HOST`, `DATABASE_PORT`, `DATABASE_NAME`, `DATABASE_USER`, `DATABASE_PASSWORD`, derived `DATABASE_URL`/`DATABASE_URL_SYNC`, `CORS_ORIGINS`, `MCP_SERVER_URL` (agent graph Streamable HTTP endpoint), `RUN_INLINE_WORKER`, `OPSPILOT_API_SECRET`, `MCP_AUTH_TOKEN` (sent as bearer Authorization by the MCP client), `COGNITO_REGION`, `COGNITO_USER_POOL_ID`, `COGNITO_APP_CLIENT_ID`, `GOOGLE_ALLOWED_EMAILS`, `ENABLE_LOCAL_OPERATOR_AUTH`, `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_ENVIRONMENT`, `N8N_BASE_URL` |
| Web | `NEXT_PUBLIC_COGNITO_DOMAIN`, `NEXT_PUBLIC_COGNITO_CLIENT_ID`, `NEXT_PUBLIC_COGNITO_REDIRECT_URI`, `NEXT_PUBLIC_COGNITO_LOGOUT_URI`, `NEXT_PUBLIC_API_BASE_URL` |

The OIDC deployment role is restricted to this repository's `main` branch and the `production` GitHub environment. The workflow builds root `Dockerfile.api`, `Dockerfile.mcp`, and `Dockerfile.web` remotely, pushes immutable commit-SHA tags to `opspilot-api`, `opspilot-mcp`, and `opspilot-web`, registers service and migration task definitions, runs `alembic upgrade head` once, then updates all four ECS services. It skips an image build when the same commit-SHA tag already exists. Infrastructure tests confirm the HTTPS root as both the Cognito callback and post-logout `logout_uri`; `/logout` is the Cognito Hosted UI endpoint path, not the redirect target. Optional integration credentials and their execution-role secret mappings are listed in [`infra/README.md`](../infra/README.md); task-specific, non-secret settings must be supplied through the CDK environment where documented. TLS certificate/DNS ownership and secret rotation remain deployment-specific.

## Data, observability, and preserved controls

Production targets a PostgreSQL 17.2 `db.t4g.micro` Multi-AZ database; the `dev` profile uses a single-AZ `db.t4g.micro`. Both are in isolated/private subnets and encrypted at rest using AWS KMS; production has deletion protection and retention enabled. Enable the `pgvector` and `pgcrypto` extensions required by the application. Treat the instance class as a planned baseline, not a capacity guarantee. Verify automated backup retention, point-in-time recovery, storage sizing, deletion protection, and restore testing before production cutover. Apply Alembic changes using backward-compatible expand/contract releases.

CloudWatch receives service logs and infrastructure/service metrics. The worker emits `worker.dlq.transitioned` only after the `dlq` status update commits, logging only event ID and attempt count; focused tests verify this ordering. The metric filter and alarm are confirmed by infrastructure tests, but live CloudWatch behavior has not been verified before deployment. No other alarm thresholds are specified here. Langfuse remains the destination for LLM traces and shadow evaluation data.

The following CDK outputs/configuration are confirmed by the passing infrastructure tests:

| Item | Confirmed target |
| --- | --- |
| `PublicWebHostname` | Drives `WebUrl` and `ApiUrl` |
| `LoadBalancerDnsName` | Exported ALB DNS target; create/update a Cloudflare DNS CNAME (`proxied: false`) for only `opspilot.fablemotion.me` |
| Cognito callback allowlist/output | `https://${PublicWebHostname}` (HTTPS root; matches runtime redirect) |
| Cognito logout allowlist/output | `https://${PublicWebHostname}` (HTTPS root, matching the runtime `logout_uri`) |
| DLQ metric filter | `opspilot-worker-dlq-transition` maps `worker.dlq.transitioned` to `OpsPilot/Worker:DlqTransitionCount` |
| DLQ alarm | `opspilot-worker-dlq`; threshold `>= 1`, Sum over 300 seconds |

This AWS plan does not change or add application security controls; existing application behavior remains as currently specified.

## Cost estimate

Use **approximately USD $220–$350/month** as a production planning target for a lightly used, always-on environment in `ap-southeast-1`, not a quote, measured bill, or guaranteed price. This rough estimate assumes two-AZ networking with one NAT gateway per AZ, one ALB, four always-on small Fargate tasks (one each for web/API/MCP/worker), a small Multi-AZ PostgreSQL database with encrypted storage and backups, modest CloudWatch usage, and baseline Secrets Manager usage. The `dev` profile differs (one NAT, single-AZ database, inline worker); this production estimate does not represent a dev-profile bill. Confirm current regional rates and actual usage in the AWS Pricing Calculator.

| Cost category | Estimated monthly cost (USD) |
| --- | ---: |
| ECS Fargate (four small always-on tasks) | $50–$75 |
| Multi-AZ RDS PostgreSQL | $45–$85 |
| Application Load Balancer | $25–$45 |
| Two NAT gateways | $85–$105 |
| CloudWatch, ECR, Secrets Manager, Cloud Map, and data transfer | $15–$40 |
| **Estimated baseline total** | **$220–$350** |

Actual costs can vary with optional higher-replica/HA profiles (including two replicas for API or MCP), request-driven scaling, NAT processing or cross-AZ transfer, internet egress, optional WAF/edge services, database/storage/IOPS, backups and snapshots, ECR storage/transfer, log retention, Langfuse hosting/usage, LLM and embedding tokens, other SaaS charges, domain fees, taxes, and support plans. Higher replica counts require a separate cost calculation; validate the actual architecture and current regional rates in the AWS Pricing Calculator before approval.

## Release, migration, and rollback

The intended release path is `.github/workflows/deploy-aws.yml` using GitHub Actions OIDC to AWS. It passes Cognito and same-origin API values from CloudFormation outputs to the web image build, then runs the migration task and rolls out services. The initial CDK deployment with `serviceDesiredCount=0` is tested. DNS stays on Cloudflare (`fablemotion.me` zone); only the `opspilot` subdomain points to the ALB (`proxied: false`).

**API/worker image footprint:** The runtime workstream confirms the worker reuses the API ECR image, which installs spaCy model `en_core_web_lg` 3.8.0 for Presidio NER. This adds several hundred megabytes to the shared image, increasing ECR storage/transfer and Fargate image-pull/startup costs for both API and worker tasks; measure the final image in CI. No local Docker build was run for this documentation update.

The initial infrastructure deployment is separate from application CI. Before running these commands, use a dedicated non-root IAM identity with the required CDK bootstrap/deployment permissions; verify `aws sts get-caller-identity` and stop if the returned ARN is the account root. Confirm the AWS account and `ap-southeast-1` region. Request the ALB certificate in ACM in `ap-southeast-1` for the exact hostname `opspilot.fablemotion.me`; select DNS validation and publish the exact ACM-provided validation CNAME record(s) in the Cloudflare DNS zone for `fablemotion.me` (`proxied: false`). Wait until ACM reports the certificate as `ISSUED` before deploying. The apex/root domain `fablemotion.me` and unrelated records must not be moved or changed for this setup.

Local validation passed: Ruff; Python tests/evals (86 passed); frontend lint, TypeScript check, and production build; `npm audit` (zero advisories after pinning compatible PostCSS); and infrastructure `npm test` (10 passed), build, and synth. The tested initial CDK deployment uses `serviceDesiredCount=0`; Cognito callback and post-logout redirect both use the HTTPS root. The web client calls the Cognito Hosted UI `/logout` endpoint with that root as the `logout_uri`. No Docker build was run, so container-image runtime/model verification remains unperformed. If using a Cognito custom domain, confirm its certificate requirements for the selected configuration. Provision the Google OAuth client secret and any vendor/API credentials in Secrets Manager before enabling the related integrations. Never put secret values in source, task definitions, or workflow logs.

Validate CDK changes and perform infrastructure deployment from `infra/`. For a first deployment, set `serviceDesiredCount=0` so no ECS service starts against bootstrap image tags before CI publishes application images. Use the `dev` profile explicitly for every diff/deploy and teardown operation; replace each placeholder with its reviewed value:

```powershell
aws sts get-caller-identity
aws configure get region
cd infra
npm ci
npm test
npm run build
npm run synth
npx cdk bootstrap aws://<ACCOUNT_ID>/ap-southeast-1
npx cdk diff OpsPilotStack --parameters "OpsPilotStack:CertificateArn=<ACM_CERTIFICATE_ARN>" --parameters "OpsPilotStack:GoogleClientId=<GOOGLE_OAUTH_CLIENT_ID>" --parameters "OpsPilotStack:PublicWebHostname=opspilot.fablemotion.me" -c profile=dev -c serviceDesiredCount=0
npx cdk deploy OpsPilotStack --parameters "OpsPilotStack:CertificateArn=<ACM_CERTIFICATE_ARN>" --parameters "OpsPilotStack:GoogleClientId=<GOOGLE_OAUTH_CLIENT_ID>" --parameters "OpsPilotStack:PublicWebHostname=opspilot.fablemotion.me" -c profile=dev -c serviceDesiredCount=0 --require-approval broadening
```

These are documentation examples only; AWS commands have not been run. Review the synthesized template and diff, confirm the account/region and approvals, and execute only when infrastructure provisioning is explicitly authorized. The explicit parameters avoid missing-value prompts; the CDK broadening approval remains an intentional security confirmation. The tested Cognito callback and post-logout redirect are the HTTPS root; `/logout` is the Hosted UI endpoint path. After deployment, read the `LoadBalancerDnsName` stack output with `aws cloudformation describe-stacks --stack-name OpsPilotStack --query "Stacks[0].Outputs[?OutputKey=='LoadBalancerDnsName'].OutputValue | [0]" --output text`, then in Cloudflare DNS (`fablemotion.me` zone) add/update a CNAME with name `opspilot` and target exactly that ALB DNS name (`proxied: false`). Do not change the apex/root record or any other `fablemotion.me` records. Verify that only `opspilot.fablemotion.me` resolves to the ALB using `nslookup opspilot.fablemotion.me` (or `dig opspilot.fablemotion.me CNAME`); verify certificate status with `aws acm describe-certificate --certificate-arn <ACM_CERTIFICATE_ARN> --region ap-southeast-1 --query "Certificate.Status" --output text` and expect `ISSUED`; once services are running, verify the HTTPS health endpoint with `curl.exe -fsS https://opspilot.fablemotion.me/health`. After CI has published the application images, the workflow registers the immutable images, runs the database migration, and starts services (`opspilot-api`, `opspilot-mcp`, `opspilot-web` at 1, `opspilot-worker` at 0 in `dev` when `RUN_INLINE_WORKER=1`). For later dev updates, run `npx cdk diff OpsPilotStack -c profile=dev` before `npx cdk deploy OpsPilotStack -c profile=dev --require-approval broadening`, with any required stack parameters retained.

Before production cutover, deploy and test in parallel: validate PostgreSQL extensions/migrations, liveness and readiness, queue processing, Cloud Map MCP registration and isolated API-security-group reachability/authentication, Cognito Google sign-in, HITL approval, and backup restoration. Verify the agent graph's MCP client can reach the private endpoint using `MCP_SERVER_URL` and bearer authorization. Move data using a reviewed consistent backup/restore or approved replication procedure; the exact mechanism, write-pause, and acceptable replication lag remain implementation decisions. Lower DNS TTL before cutover where DNS is used, prevent split-brain workers, direct ingress to the ALB, and monitor the existing operational signals.

For rollback, route ingress to the still-available previous deployment if acceptance checks fail. Pause AWS workers before restarting previous workers, then reconcile in-flight and queued work using idempotency keys and audit records. Confirm which database is authoritative and reconcile writes made after cutover before changing database direction. Do not discard writes or reverse destructive schema changes blindly; preserve both environments and backups through the explicitly approved rollback window.

## Teardown safeguards

Destroy is not a routine rollback. The RDS target is deletion-protected and retained. CDK requires the explicit `allowDataDeletion=true` context to update the stack template for deletion; use the sequence below only for an explicitly approved disposable stack after account, stack identity, data-retention requirements, backups, and deletion impact have been checked. Review the diff first, then deploy the opt-in context to update the live template, then destroy using the same context. Do not run it against the retained production stack:

```powershell
aws sts get-caller-identity
aws cloudformation describe-stacks --stack-name <confirmed-disposable-stack-name> --query "Stacks[0].{Status:StackStatus,TerminationProtection:EnableTerminationProtection}"
cd infra
npx cdk diff <confirmed-disposable-stack-name> -c profile=dev -c allowDataDeletion=true
npx cdk deploy <confirmed-disposable-stack-name> -c profile=dev -c allowDataDeletion=true --require-approval broadening
npx cdk destroy <confirmed-disposable-stack-name> -c profile=dev -c allowDataDeletion=true
```

Use the same `profile=dev` context for diff, deploy, and destroy; `allowDataDeletion=true` is required on all three steps. Never use `--force`, destroy production/shared resources, or disable termination protection to enable deletion. The current `OpsPilotStack` contains both application and stateful resources; it does not provide separate disposable stacks. Any database teardown requires a separate explicit review of backup validity, retention, recovery, and data ownership. These commands are documentation only and have not been executed.
