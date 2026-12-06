import re
from dataclasses import dataclass, field

# Deterministic high-precision secret & PII regex patterns
_SECRET_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("API_KEY", re.compile(r"\b(?:sk-[a-zA-Z0-9_-]{16,}|pk-lf-[a-zA-Z0-9_-]{12,}|sk-lf-[a-zA-Z0-9_-]{12,}|xox[bap]-[a-zA-Z0-9-]{12,}|xapp-[a-zA-Z0-9-]{12,}|pat-[a-zA-Z0-9-]{12,}|AIza[0-9A-Za-z_-]{20,}|ATATT[0-9A-Za-z_=-]{20,})\b")),
    ("AWS_ACCESS_KEY", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("BEARER_TOKEN", re.compile(r"(?i)\bBearer\s+[A-Za-z0-9\-._~+/]+=*")),
    ("EMAIL_ADDRESS", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")),
    ("PHONE_NUMBER", re.compile(r"(?<!\w)(?:\+?\d{1,3}[\s.-]?)?(?:\(\d{2,4}\)|\d{3})[\s.-]?\d{3}[\s.-]?\d{4}\b")),
    ("ACCOUNT_ID", re.compile(r"\b(?:acct|cus|usr|org)_[A-Za-z0-9]{6,}\b")),
    ("SSN", re.compile(r"\b\d{3}-\d{2}-\d{4}\b")),
]

_PRESIDIO_ANALYZER = None
_PRESIDIO_INIT_ATTEMPTED = False


def _get_presidio_analyzer():
    global _PRESIDIO_ANALYZER, _PRESIDIO_INIT_ATTEMPTED
    if _PRESIDIO_INIT_ATTEMPTED:
        return _PRESIDIO_ANALYZER
    _PRESIDIO_INIT_ATTEMPTED = True
    try:
        from presidio_analyzer import AnalyzerEngine

        _PRESIDIO_ANALYZER = AnalyzerEngine()
    except Exception:
        # Fallback cleanly to deterministic regexes when spaCy model is not installed
        _PRESIDIO_ANALYZER = None
    return _PRESIDIO_ANALYZER


@dataclass
class RedactionResult:
    sanitized_text: str
    redaction_summary: dict[str, int] = field(default_factory=dict)

    @property
    def total_redactions(self) -> int:
        return sum(self.redaction_summary.values())


def sanitize_pii(text: str, use_presidio: bool = True) -> RedactionResult:
    """Mask PII and secrets deterministically before any LLM call or log write."""
    if not text:
        return RedactionResult(sanitized_text="")

    summary: dict[str, int] = {}
    masked = text

    # 1. Deterministic secret & PII regex pass (always runs first for API keys/tokens)
    for entity_type, pattern in _SECRET_PATTERNS:
        matches = list(pattern.finditer(masked))
        if matches:
            summary[entity_type] = summary.get(entity_type, 0) + len(matches)
            masked = pattern.sub(f"<REDACTED_{entity_type}>", masked)

    # 2. Optional Presidio NER pass (PERSON, LOCATION, CREDIT_CARD, etc.)
    if use_presidio:
        analyzer = _get_presidio_analyzer()
        if analyzer is not None:
            try:
                results = analyzer.analyze(
                    text=masked,
                    entities=["PERSON", "CREDIT_CARD", "IBAN_CODE", "IP_ADDRESS"],
                    language="en",
                )
                if results:
                    from presidio_anonymizer import AnonymizerEngine

                    anonymizer = AnonymizerEngine()
                    anon = anonymizer.anonymize(text=masked, analyzer_results=results)
                    masked = anon.text
                    for r in results:
                        summary[r.entity_type] = summary.get(r.entity_type, 0) + 1
            except Exception:
                pass

    return RedactionResult(sanitized_text=masked, redaction_summary=summary)
