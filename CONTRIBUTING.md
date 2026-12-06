# Contributing to OpsPilot

Thank you for contributing to OpsPilot.

## Development Setup

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
```

## Pull Request Checklist

1. Create a descriptive branch (`feat/...`, `fix/...`, `docs/...`, `chore/...`).
2. Keep security invariants intact (PII redaction, `<untrusted_signal>` isolation, tenant/RBAC scoping, HITL gates).
3. Run all checks before opening a PR:
   ```powershell
   ruff check packages services tests evals
   pytest tests/ evals/ -v
   cd apps/web && npm run lint && npm run build
   ```
4. Never commit `.env` files, API keys, or raw customer payloads.
