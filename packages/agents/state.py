from typing import Any, Literal, TypedDict

RouteType = Literal["qa", "content", "triage", "escalate"]


class OpsPilotState(TypedDict, total=False):
    thread_id: str
    tenant_id: str
    source: str
    sanitized_text: str
    metadata: dict[str, Any]
    route: RouteType
    retrieved_chunks: list[dict[str, Any]]
    answer: str
    citations: list[str]
    draft: str
    critique_feedback: str
    critic_passed: bool
    critic_loops: int
    tool_calls: int
    proposed_action: dict[str, Any] | None
    hitl_pending: bool
    hitl_approved: bool | None
    execution_result: dict[str, Any] | None
    error: str | None
