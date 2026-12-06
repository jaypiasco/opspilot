# Security Policy

## Reporting a Vulnerability

If you discover a security vulnerability in OpsPilot (such as PII redaction bypasses, prompt-injection escapes, RBAC/tenant isolation gaps, or HITL gate bypasses), please report it privately to the repository maintainer rather than opening a public GitHub issue.

## Security Invariants

- Never commit `.env`, `.env.local`, or live API/webhook signing secrets.
- All external payloads must pass through signature verification, idempotency checks, and Presidio PII masking before persistence or LLM invocation.
- State-mutating MCP/n8n actions must remain gated behind authenticated operator HITL approval.
