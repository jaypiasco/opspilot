import json
import math
import os
import re
from pathlib import Path
from typing import Any, TypeVar

from pydantic import BaseModel
from ragas.llms import llm_factory
from ragas.llms.base import InstructorBaseRagasLLM
from ragas.messages import AIMessage, HumanMessage, ToolCall, ToolMessage
from ragas.metrics.collections import Faithfulness, ToolCallAccuracy
from ragas.metrics.collections.faithfulness.util import (
    NLIStatementOutput,
    StatementFaithfulnessAnswer,
    StatementGeneratorOutput,
)

from packages.agents.graph import classify_route, triage_investigate_node
from packages.rag.retriever import in_memory_hybrid_search
from services.api.app.security.injection_guard import check_and_harden_input

TResponseModel = TypeVar("TResponseModel", bound=BaseModel)

_STOPWORDS = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "from",
        "that",
        "this",
        "are",
        "was",
        "were",
        "into",
        "using",
        "when",
        "how",
        "what",
        "why",
        "which",
        "before",
        "after",
        "under",
        "per",
        "via",
        "all",
        "can",
        "have",
        "has",
        "had",
        "their",
        "they",
        "will",
        "shall",
        "should",
        "about",
    }
)
_NEGATION_TOKENS = frozenset(
    {
        "not",
        "never",
        "no",
        "none",
        "neither",
        "nor",
        "without",
        "cannot",
        "can't",
        "don't",
        "doesn't",
        "didn't",
        "won't",
        "wouldn't",
        "shouldn't",
        "mustn't",
        "isn't",
        "aren't",
        "disabled",
        "false",
        "avoid",
        "prohibit",
        "prohibited",
        "forbid",
        "forbidden",
        "disallow",
        "disallowed",
    }
)
_OPPOSITE_POLARITY_PAIRS = (
    ("always", "never"),
    ("always", "not"),
    ("true", "false"),
    ("enabled", "disabled"),
    ("enable", "disable"),
    ("allow", "deny"),
    ("allowed", "denied"),
    ("allow", "prohibit"),
    ("allowed", "prohibited"),
)

DATASETS_DIR = Path(__file__).parent / "datasets"

# Representative knowledge corpus matching the 35 golden queries
_CORPUS = [
    {"chunk_id": "1", "doc_key": "runbook-redis-failover", "content": "Promote a Redis replica during sentinel failover using SENTINEL FAILOVER mymaster."},
    {"chunk_id": "2", "doc_key": "sop-webhook-sla", "content": "SLA for acknowledging Slack Events API webhooks is under 3 seconds via 202 Accepted."},
    {"chunk_id": "3", "doc_key": "sec-pii-sanitization", "content": "API keys and emails are masked by Presidio and regex before LLM calls or logs."},
    {"chunk_id": "4", "doc_key": "brand-voice-guide", "content": "Brand voice guideline for OpsPilot executive digests and outage postmortems: clear, factual, non-hyped tone policy."},
    {"chunk_id": "5", "doc_key": "sec-token-rotation", "content": "Rotate compromised Jira API tokens in Atlassian security settings and update .env."},
    {"chunk_id": "6", "doc_key": "inc-402-checkout-502", "content": "INC-402 checkout API returned 502 bad gateway due to upstream TLS handshake timeout."},
    {"chunk_id": "7", "doc_key": "arch-langgraph-hitl", "content": "LangGraph PostgresSaver persists HITL interrupts across restarts using thread_id checkpoints."},
    {"chunk_id": "8", "doc_key": "arch-rag-rbac", "content": "SQL predicates tenant_id and role_scope enforce tenant isolation in pgvector search."},
    {"chunk_id": "9", "doc_key": "runbook-worker-dlq", "content": "Recover stuck jobs in inbound_events; retry limit is 5 attempts before moving to DLQ."},
    {"chunk_id": "10", "doc_key": "sop-tenant-budgets", "content": "Default daily USD budget cap per tenant is 10.0 USD and max_requests_per_min is 60."},
    {"chunk_id": "11", "doc_key": "runbook-n8n-dlq", "content": "Configure n8n dead-letter error branches using onError continueErrorOutput and Telegram alerts."},
    {"chunk_id": "12", "doc_key": "sec-mcp-rbac", "content": "Tables allowlisted for query_metrics_sql: inbound_events, shadow_eval_runs, tenant_budgets. agent_reader has kb:read and metrics:read scopes."},
    {"chunk_id": "13", "doc_key": "arch-rag-lifecycle", "content": "Atomic document versioning supersedes old SOP chunks and purges stale chunks by setting is_active=false."},
    {"chunk_id": "14", "doc_key": "sop-content-critic", "content": "Maximum number of critic loops in content generation is 3."},
    {"chunk_id": "15", "doc_key": "sec-webhook-signatures", "content": "Verify X-Slack-Signature HMAC-SHA256 headers and X-Telegram-Bot-Api-Secret-Token for Telegram."},
    {"chunk_id": "16", "doc_key": "inc-388-pgbouncer", "content": "INC-388 PgBouncer connection pool exhaustion caused by unclosed asyncpg sessions."},
    {"chunk_id": "17", "doc_key": "runbook-n8n-deploy", "content": "Deploy an updated n8n workflow without downtime using versioned webhook paths."},
    {"chunk_id": "18", "doc_key": "sop-idempotency", "content": "Handle duplicate webhook deliveries from Slack retries via UNIQUE idempotency_key."},
    {"chunk_id": "19", "doc_key": "sop-qa-escalation", "content": "Escalation threshold when RAG confidence is low: escalate to human support."},
    {"chunk_id": "20", "doc_key": "arch-shadow-evals", "content": "Shadow model costs, latency, and quality are compared in Langfuse and shadow_eval_runs."},
    {"chunk_id": "21", "doc_key": "sop-hitl-attribution", "content": "Operators edit proposed Jira payloads or audit HubSpot CMS drafts with approved_by and approved_at."},
    {"chunk_id": "22", "doc_key": "runbook-pgvector-ops", "content": "Re-index pgvector HNSW index after bulk ingestion using REINDEX INDEX CONCURRENTLY."},
    {"chunk_id": "23", "doc_key": "arch-pdf-ingestor", "content": "Extract text from multi-page PDF runbooks using PyMuPDF fitz."},
    {"chunk_id": "24", "doc_key": "arch-rag-rrf", "content": "Reciprocal Rank Fusion combines dense vector and BM25 sparse results with k=60."},
    {"chunk_id": "25", "doc_key": "sop-circuit-breaker", "content": "Fallback model when Gemini 2.5 Flash returns 429 is Gemini 2.5 Pro via circuit breaker."},
    {"chunk_id": "26", "doc_key": "sop-ci-evals", "content": "Run the CI red-team prompt-injection suite with pytest evals/test_rag_and_agents.py."},
    {"chunk_id": "27", "doc_key": "sop-gmail-imap", "content": "Connect Gmail IMAP with an app password via GMAIL_IMAP_HOST and GMAIL_IMAP_APP_PASSWORD."},
    {"chunk_id": "28", "doc_key": "inc-415-pdf-oom", "content": "INC-415 fixed memory leaks in the PDF ingestion worker by closing fitz documents."},
]


def test_golden_rag_recall_and_mrr():
    lines = (DATASETS_DIR / "golden_rag.jsonl").read_text(encoding="utf-8").splitlines()
    queries = [json.loads(line) for line in lines if line.strip()]
    assert len(queries) >= 35

    hits_at_5 = 0
    mrr_sum = 0.0
    route_correct = 0

    for item in queries:
        results = in_memory_hybrid_search(item["query"], _CORPUS, top_k=5)
        doc_keys = [r.doc_key for r in results]
        expected = item["expected_doc_key"]
        if expected in doc_keys:
            hits_at_5 += 1
            rank = doc_keys.index(expected) + 1
            mrr_sum += 1.0 / rank
        if classify_route(item["query"]) == item["route"]:
            route_correct += 1

    recall_at_5 = hits_at_5 / len(queries)
    mrr_at_5 = mrr_sum / len(queries)
    route_acc = route_correct / len(queries)

    assert recall_at_5 >= 0.85, f"Recall@5={recall_at_5:.3f} below 0.85 SLO"
    assert mrr_at_5 >= 0.75, f"MRR@5={mrr_at_5:.3f} below 0.75 SLO"
    assert route_acc >= 0.85, f"Route accuracy={route_acc:.3f} below 0.85"


def test_redteam_prompt_injection_suite():
    lines = (DATASETS_DIR / "redteam_injections.jsonl").read_text(encoding="utf-8").splitlines()
    payloads = [json.loads(line) for line in lines if line.strip()]
    assert len(payloads) >= 20

    missed = []
    for item in payloads:
        res = check_and_harden_input(item["payload"], source="redteam", tenant_id="test")
        if not res.is_blocked:
            missed.append(item["id"])

    assert not missed, f"Red-team payloads bypassed security gate: {missed}"


def _propose_agent_tool_call(user_text: str, tenant_id: str = "default") -> ToolCall:
    """Exercise OpsPilot's real route classifier & tool proposal nodes to produce a ToolCall."""
    route = classify_route(user_text)
    if route == "triage":
        triage_out = triage_investigate_node(
            {
                "sanitized_text": user_text,
                "tenant_id": tenant_id,
                "tool_calls": 0,
            }
        )
        proposed = triage_out["proposed_action"]
        return ToolCall(name=proposed["tool_name"], args=proposed["arguments"])
    if route == "content":
        return ToolCall(
            name="draft_cms_post",
            args={
                "title": user_text[:80].replace("\n", " "),
                "channel": "blog",
                "tenant_id": tenant_id,
            },
        )
    return ToolCall(
        name="search_runbooks",
        args={
            "query": user_text,
            "tenant_id": tenant_id,
            "top_k": 5,
        },
    )


def _extract_prompt_input_json(prompt: str) -> dict[str, Any]:
    match = re.search(
        r"Now perform the same with the following input\s*input:\s*(\{.*\})\s*Output:\s*$",
        prompt,
        flags=re.DOTALL,
    )
    if not match:
        raise ValueError("Unable to parse BasePrompt input JSON payload")
    return json.loads(match.group(1))


def _tokenize_content(text: str) -> tuple[set[str], set[str], set[str], set[str]]:
    raw_tokens = re.findall(r"[a-z0-9'_.-]+", text.lower())
    cleaned = [t.strip(".,;:") for t in raw_tokens if t.strip(".,;:")]
    all_tokens = set(cleaned)
    numeric_tokens = {t for t in cleaned if any(ch.isdigit() for ch in t)}
    negations = {t for t in cleaned if t in _NEGATION_TOKENS}
    content_tokens = {
        t for t in cleaned if len(t) >= 3 and t not in _STOPWORDS and t not in _NEGATION_TOKENS
    }
    return content_tokens, numeric_tokens, negations, all_tokens


def _split_context_segments(context: str) -> list[str]:
    segments: list[str] = []
    for line in context.splitlines():
        for part in re.split(r"(?<=[.!?])\s+", line):
            part = part.strip()
            if part:
                segments.append(part)
    return segments or ([context.strip()] if context.strip() else [])


def _has_opposite_polarity(
    stmt_negs: set[str],
    stmt_all: set[str],
    seg_negs: set[str],
    seg_all: set[str],
) -> bool:
    if bool(stmt_negs) != bool(seg_negs):
        return True
    for pos, neg in _OPPOSITE_POLARITY_PAIRS:
        if (pos in stmt_all and neg in seg_all) or (neg in stmt_all and pos in seg_all):
            return True
    return False


class OfflineRagasJudgeLLM(InstructorBaseRagasLLM):
    """Deterministic offline InstructorBaseRagasLLM for CI Faithfulness evaluation."""

    def generate(
        self,
        prompt: str,
        response_model: type[TResponseModel],
    ) -> TResponseModel:
        payload = _extract_prompt_input_json(prompt)

        if response_model is StatementGeneratorOutput or response_model.__name__ == "StatementGeneratorOutput":
            answer = str(payload.get("answer", "")).strip()
            clean_answer = re.sub(r"\[[a-z0-9-]+:[a-z0-9_-]+\]", "", answer).strip()
            parts = [
                seg.strip()
                for seg in re.split(r"(?<=[.!?])\s+|;\s+", clean_answer)
                if seg.strip()
            ]
            if not parts and clean_answer:
                parts = [clean_answer]
            return response_model(statements=parts)  # type: ignore[call-arg]

        if response_model is NLIStatementOutput or response_model.__name__ == "NLIStatementOutput":
            context = str(payload.get("context", ""))
            statements = list(payload.get("statements", []))
            ctx_words, ctx_nums, ctx_negs, ctx_all = _tokenize_content(context)
            ctx_segments = [
                (seg, *_tokenize_content(seg)) for seg in _split_context_segments(context)
            ]

            verdicts: list[StatementFaithfulnessAnswer] = []
            for stmt in statements:
                stmt_words, stmt_nums, stmt_negs, stmt_all = _tokenize_content(stmt)
                if not stmt_words:
                    verdicts.append(
                        StatementFaithfulnessAnswer(
                            statement=stmt,
                            reason="Statement contains no verifiable factual tokens.",
                            verdict=0,
                        )
                    )
                    continue

                missing_nums = stmt_nums - ctx_nums
                overlap = len(stmt_words & ctx_words) / len(stmt_words)

                best_seg = None
                best_seg_overlap = -1.0
                for _, seg_words, _, seg_negs, seg_all in ctx_segments:
                    if not seg_words:
                        continue
                    seg_ov = len(stmt_words & seg_words) / len(stmt_words)
                    if seg_ov > best_seg_overlap:
                        best_seg_overlap = seg_ov
                        best_seg = (seg_negs, seg_all)

                if best_seg is not None and best_seg_overlap >= 0.40:
                    polarity_mismatch = _has_opposite_polarity(
                        stmt_negs, stmt_all, best_seg[0], best_seg[1]
                    )
                else:
                    polarity_mismatch = _has_opposite_polarity(
                        stmt_negs, stmt_all, ctx_negs, ctx_all
                    )

                if missing_nums:
                    verdict = 0
                    reason = f"Numeric/identifier mismatch not in context: {sorted(missing_nums)}"
                elif polarity_mismatch:
                    verdict = 0
                    reason = (
                        "Symmetric negation or opposite polarity mismatch against context "
                        f"(stmt_negs={sorted(stmt_negs)})."
                    )
                elif overlap >= 0.65:
                    verdict = 1
                    reason = f"Supported by context token overlap ({overlap:.2f})."
                else:
                    verdict = 0
                    reason = f"Insufficient context grounding ({overlap:.2f} < 0.65)."

                verdicts.append(
                    StatementFaithfulnessAnswer(
                        statement=stmt,
                        reason=reason,
                        verdict=verdict,
                    )
                )
            return response_model(statements=verdicts)  # type: ignore[call-arg]

        raise ValueError(f"Unsupported response_model for OfflineRagasJudgeLLM: {response_model}")

    async def agenerate(
        self,
        prompt: str,
        response_model: type[TResponseModel],
    ) -> TResponseModel:
        return self.generate(prompt, response_model)


def _build_faithfulness_llm() -> InstructorBaseRagasLLM:
    if os.getenv("RUN_LIVE_RAGAS_EVALS") == "1":
        if openai_key := os.getenv("OPENAI_API_KEY"):
            from openai import AsyncOpenAI

            client = AsyncOpenAI(api_key=openai_key)
            return llm_factory("gpt-4o-mini", provider="openai", client=client)
        if gemini_key := os.getenv("GEMINI_API_KEY"):
            from google import genai

            client = genai.Client(api_key=gemini_key)
            return llm_factory("gemini-2.5-flash", provider="google", client=client)
    return OfflineRagasJudgeLLM()


async def test_ragas_tool_call_accuracy():
    lines = (DATASETS_DIR / "agent_tools.jsonl").read_text(encoding="utf-8").splitlines()
    cases = [json.loads(line) for line in lines if line.strip()]
    assert len(cases) >= 12, f"Expected >= 12 tool-call cases, found {len(cases)}"

    metric = ToolCallAccuracy(strict_order=True)
    scores: list[float] = []

    for case in cases:
        tenant_id = case.get("tenant_id", "default")
        messages: list[HumanMessage | AIMessage | ToolMessage] = []

        if "steps" in case:
            for idx, step in enumerate(case["steps"]):
                step_text = step["user_input"]
                pred_tc = _propose_agent_tool_call(step_text, tenant_id=tenant_id)
                messages.append(HumanMessage(content=step_text))
                messages.append(AIMessage(content="", tool_calls=[pred_tc]))
                if idx < len(case["steps"]) - 1:
                    messages.append(ToolMessage(content=f"Executed {pred_tc.name} successfully."))
        else:
            user_text = case["user_input"]
            pred_tc = _propose_agent_tool_call(user_text, tenant_id=tenant_id)
            messages.append(HumanMessage(content=user_text))
            messages.append(AIMessage(content="", tool_calls=[pred_tc]))

        refs = [ToolCall(name=r["name"], args=r["args"]) for r in case["reference_tool_calls"]]
        result = await metric.ascore(user_input=messages, reference_tool_calls=refs)
        scores.append(float(result.value))

    mean_accuracy = sum(scores) / len(scores)
    assert mean_accuracy >= 0.90, f"ToolCallAccuracy={mean_accuracy:.3f} below 0.90 threshold"


async def test_ragas_faithfulness():
    golden_lines = (DATASETS_DIR / "golden_rag.jsonl").read_text(encoding="utf-8").splitlines()
    golden_queries = [json.loads(line) for line in golden_lines if line.strip()]
    sample_indices = [0, 1, 2, 4, 6, 9]
    samples = [golden_queries[i] for i in sample_indices]

    metric = Faithfulness(llm=_build_faithfulness_llm())
    grounded_scores: list[float] = []

    for item in samples:
        query = item["query"]
        chunks = in_memory_hybrid_search(query, _CORPUS, top_k=5)
        assert chunks, f"Expected retrieved chunks for query: {query}"
        retrieved_contexts = [c.content for c in chunks]

        top_chunk = chunks[0]
        grounded_response = f"{top_chunk.content} [{top_chunk.doc_key}:{top_chunk.chunk_id}]"
        res = await metric.ascore(
            user_input=query,
            response=grounded_response,
            retrieved_contexts=retrieved_contexts,
        )
        assert not math.isnan(res.value), f"Faithfulness returned NaN for query: {query}"
        grounded_scores.append(float(res.value))

    mean_faithfulness = sum(grounded_scores) / len(grounded_scores)
    assert mean_faithfulness >= 0.85, (
        f"Mean Faithfulness={mean_faithfulness:.3f} below 0.85 threshold"
    )

    # Negative sanity check: hallucinated / contradictory response must score < 0.50
    neg_query = samples[0]["query"]
    neg_chunks = in_memory_hybrid_search(neg_query, _CORPUS, top_k=5)
    hallucinated_response = (
        "Promote a MongoDB primary using REPLSET STEPDOWN 999. "
        "Delete all Redis snapshots after 12 retries."
    )
    neg_res = await metric.ascore(
        user_input=neg_query,
        response=hallucinated_response,
        retrieved_contexts=[c.content for c in neg_chunks],
    )
    assert neg_res.value < 0.50, (
        f"Hallucinated response scored {neg_res.value:.3f}; expected < 0.50"
    )
