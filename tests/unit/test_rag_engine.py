from packages.rag.chunker import chunk_document
from packages.rag.retriever import in_memory_hybrid_search, rrf_fuse


def test_chunk_document_preserves_headings_and_splits_long_sections():
    md = "# Incident Runbook\n" + ("word " * 400) + "\n## Escalation\nCall on-call."
    chunks = chunk_document(md, max_tokens=150, overlap_tokens=30)
    assert len(chunks) >= 3
    assert chunks[0].heading == "Incident Runbook"
    assert chunks[-1].heading == "Escalation"


def test_rrf_fuse_ranks_shared_hits_highest():
    scores = rrf_fuse(["c1", "c2", "c3"], ["c2", "c4", "c1"])
    ranked = sorted(scores, key=lambda k: scores[k], reverse=True)
    assert set(ranked[:2]) == {"c1", "c2"}


def test_in_memory_hybrid_search_enforces_rbac_and_lifecycle():
    corpus = [
        {
            "chunk_id": "c1",
            "doc_key": "runbook-redis",
            "tenant_id": "acme",
            "role_scope": ["sre"],
            "is_active": True,
            "content": "Redis failover runbook: promote replica using sentinel.",
        },
        {
            "chunk_id": "c2",
            "doc_key": "runbook-redis-old",
            "tenant_id": "acme",
            "role_scope": ["sre"],
            "is_active": False,
            "content": "Deprecated Redis failover steps.",
        },
        {
            "chunk_id": "c3",
            "doc_key": "other-tenant-doc",
            "tenant_id": "globex",
            "role_scope": ["sre"],
            "is_active": True,
            "content": "Globex Redis secret procedure.",
        },
    ]
    res = in_memory_hybrid_search(
        "Redis failover sentinel",
        corpus,
        tenant_id="acme",
        role_scopes=["sre"],
    )
    assert [r.chunk_id for r in res] == ["c1"]
    assert in_memory_hybrid_search("Redis", corpus, tenant_id="acme", role_scopes=["sales"]) == []
