from dataclasses import dataclass

ROLE_SCOPES: dict[str, set[str]] = {
    "agent_reader": {"kb:read", "metrics:read"},
    "agent_triage": {"kb:read", "metrics:read", "tickets:write"},
    "agent_content": {"kb:read", "cms:write"},
    "operator": {"kb:read", "metrics:read", "tickets:write", "cms:write", "admin:hitl"},
}


@dataclass
class ScopeCheckError(PermissionError):
    message: str

    def __str__(self) -> str:
        return self.message


def require_scope(caller_role: str, required_scope: str) -> None:
    allowed = ROLE_SCOPES.get(caller_role, set())
    if required_scope not in allowed:
        raise ScopeCheckError(f"Role '{caller_role}' lacks required scope '{required_scope}'")
