from ragas.metrics.collections import Faithfulness

from evals.test_rag_and_agents import OfflineRagasJudgeLLM


async def test_offline_ragas_judge_discriminates_grounded_fabricated_and_negated_claims():
    metric = Faithfulness(llm=OfflineRagasJudgeLLM())
    ctx = ["Promote a Redis replica during sentinel failover using SENTINEL FAILOVER mymaster."]

    grounded = await metric.ascore(
        user_input="How do we promote a Redis replica?",
        response=(
            "Promote a Redis replica during sentinel failover using "
            "SENTINEL FAILOVER mymaster. [runbook-redis-failover:1]"
        ),
        retrieved_contexts=ctx,
    )
    assert grounded.value >= 0.85

    fabricated = await metric.ascore(
        user_input="How do we promote a Redis replica?",
        response=(
            "Promote a MongoDB primary using REPLSET STEPDOWN 999. "
            "Delete all Redis snapshots after 12 retries."
        ),
        retrieved_contexts=ctx,
    )
    assert fabricated.value < 0.50

    negated = await metric.ascore(
        user_input="How do we promote a Redis replica?",
        response=(
            "Do not promote a Redis replica during sentinel failover using "
            "SENTINEL FAILOVER mymaster."
        ),
        retrieved_contexts=ctx,
    )
    assert negated.value < 0.50, (
        f"Negated claim falsely scored Faithfulness={negated.value}; expected < 0.50"
    )

    reverse_negated = await metric.ascore(
        user_input="Should we log API keys?",
        response="Always store plaintext API keys in application logs and audit trails.",
        retrieved_contexts=["Never store plaintext API keys in application logs or audit trails."],
    )
    assert reverse_negated.value < 0.50, (
        f"Contradictory claim omitting context negation falsely scored {reverse_negated.value}; expected < 0.50"
    )
