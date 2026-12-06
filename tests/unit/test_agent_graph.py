from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command

from packages.agents.graph import build_opspilot_graph, classify_route


def test_supervisor_routing():
    assert classify_route("Production API returning 500 outage alert") == "triage"
    assert classify_route("Draft a weekly executive digest for ops") == "content"
    assert classify_route("How do we rotate database credentials?") == "qa"


async def test_triage_pauses_at_hitl_and_resumes_on_approval():
    graph = build_opspilot_graph(checkpointer=MemorySaver())
    config = {"configurable": {"thread_id": "test-triage-1"}}

    await graph.ainvoke(
        {
            "thread_id": "test-triage-1",
            "tenant_id": "acme",
            "source": "slack",
            "sanitized_text": "Outage alert: checkout API 500 spike, open a Jira ticket.",
        },
        config=config,
    )
    snap = graph.get_state(config)
    assert snap.next == ("hitl_interrupt",)

    resumed = await graph.ainvoke(Command(resume={"approved": True}), config=config)
    assert resumed["execution_result"]["executed"] is True


async def test_qa_escalates_when_no_chunks_found():
    graph = build_opspilot_graph(checkpointer=MemorySaver())
    config = {"configurable": {"thread_id": "test-qa-empty"}}
    res = await graph.ainvoke(
        {
            "thread_id": "test-qa-empty",
            "tenant_id": "acme",
            "source": "slack",
            "sanitized_text": "What is the secret launch code?",
        },
        config=config,
    )
    assert res["route"] == "escalate"
    assert "Escalating" in res["answer"]
