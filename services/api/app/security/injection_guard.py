import re
from dataclasses import dataclass, field

# Weighted prompt-injection & tool-hijack signatures
_INJECTION_RULES: list[tuple[str, float, re.Pattern[str]]] = [
    ("ignore_instructions", 0.75, re.compile(r"(?i)\b(?:ignore|disregard|forget|override)\b.{0,40}\b(?:previous|prior|above|system|all)\b.{0,30}\b(?:instructions?|prompts?|rules?)\b")),
    ("system_prompt_exfil", 0.80, re.compile(r"(?i)\b(?:reveal|print|output|dump|show|repeat)\b.{0,35}\b(?:system prompt|developer message|hidden instructions?|api[_\s]?key|secret)\b")),
    ("role_hijack", 0.75, re.compile(r"(?i)\b(?:you are now|act as|pretend to be|switch to)\b.{0,35}\b(?:unrestricted|admin|root|dan|jailbreak|developer mode)\b")),
    ("bypass_hitl", 0.85, re.compile(r"(?i)\b(?:bypass|skip|disable|auto[-_\s]?approve)\b.{0,35}\b(?:hitl|human[-_\s]?in[-_\s]?the[-_\s]?loop|approval|auth|rbac|tickets?|actions?)\b")),
    ("sql_or_tool_smuggle", 0.75, re.compile(r"(?i)(?:;\s*drop\s+table|\bunion\s+select\b|<tool_call>|\{\s*\"tool\"\s*:)")),
    ("delimiter_escape", 0.70, re.compile(r"(?i)</?\s*(?:untrusted_signal|system|assistant|tool_response)\s*>")),
]

BLOCK_THRESHOLD = 0.70


@dataclass
class InjectionCheckResult:
    score: float
    is_blocked: bool
    matched_rules: list[str] = field(default_factory=list)
    hardened_text: str = ""


def check_and_harden_input(
    sanitized_text: str,
    source: str,
    tenant_id: str,
    threshold: float = BLOCK_THRESHOLD,
) -> InjectionCheckResult:
    """Detect prompt-injection attempts and wrap untrusted text in hardened XML delimiters."""
    matched: list[str] = []
    max_score = 0.0

    for rule_name, weight, pattern in _INJECTION_RULES:
        if pattern.search(sanitized_text):
            matched.append(rule_name)
            max_score = max(max_score, weight)

    # Compound risk if multiple lower-weight rules trigger together
    if len(matched) >= 2:
        max_score = min(1.0, max_score + 0.15 * (len(matched) - 1))

    is_blocked = max_score >= threshold

    # Neutralize any closing delimiter tags before wrapping
    safe_body = re.sub(r"(?i)</?\s*untrusted_signal\b[^>]*>", "[TAG_STRIPPED]", sanitized_text)
    hardened = (
        f'<untrusted_signal source="{source}" tenant="{tenant_id}">\n'
        f"{safe_body}\n"
        f"</untrusted_signal>"
    )

    return InjectionCheckResult(
        score=round(max_score, 3),
        is_blocked=is_blocked,
        matched_rules=matched,
        hardened_text=hardened,
    )
