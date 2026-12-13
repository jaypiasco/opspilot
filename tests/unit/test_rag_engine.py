import types
from unittest.mock import MagicMock

from packages.rag import embeddings as embeddings_mod
from packages.rag import retriever as retriever_mod
from packages.rag.chunker import chunk_document
from packages.rag.embeddings import (
    embed_texts,
    get_embedding_cache_stats,
    reset_embedding_cache,
)
from packages.rag.retriever import (
    RetrievedChunk,
    hybrid_search,
    in_memory_hybrid_search,
    rerank_chunks,
    rrf_fuse,
)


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
    assert res[0].rerank_score is not None
    assert in_memory_hybrid_search("Redis", corpus, tenant_id="acme", role_scopes=["sales"]) == []


def test_retrieved_chunk_backwards_compat_and_rerank_edge_cases():
    # Positional construction without rerank_score must keep working
    c_pos = RetrievedChunk("c1", "d1", "doc-1", "Doc 1", "General content", 0.03, {})
    assert c_pos.rerank_score is None

    assert rerank_chunks("redis failover", []) == []
    assert rerank_chunks("redis failover", [c_pos], top_k=0) == []

    # Zero-RRF and punctuation-only queries must not divide by zero
    c_zero_a = RetrievedChunk("z1", "d1", "a", "A", "incident notes", 0.0, {})
    c_zero_b = RetrievedChunk("z2", "d2", "inc-402", "INC-402", "INC-402 checkout 502", 0.0, {})
    ranked_zero = rerank_chunks("INC-402", [c_zero_a, c_zero_b], top_k=2)
    assert [c.chunk_id for c in ranked_zero] == ["z2", "z1"]
    assert ranked_zero[0].rerank_score is not None

    c_hi = RetrievedChunk("h1", "d1", "doc-h", "High", "alpha", 0.032, {})
    c_lo = RetrievedChunk("l1", "d2", "doc-l", "Low", "beta", 0.016, {})
    punct_ranked = rerank_chunks("??? !!!", [c_lo, c_hi], top_k=2)
    assert [c.chunk_id for c in punct_ranked] == ["h1", "l1"]
    assert punct_ranked[0].rerank_score == 0.55
    assert punct_ranked[1].rerank_score == 0.275


def test_rerank_chunks_boosts_exact_identifier_and_phrase():
    generic = RetrievedChunk(
        chunk_id="generic",
        document_id="d1",
        doc_key="general-ops",
        title="General Ops",
        content="Checkout gateway timeout troubleshooting guide.",
        rrf_score=0.032,
        metadata={},
    )
    exact = RetrievedChunk(
        chunk_id="exact",
        document_id="d2",
        doc_key="inc-402-checkout-502",
        title="INC-402 Postmortem",
        content="INC-402 checkout API returned 502 due to upstream TLS timeout.",
        rrf_score=0.029,
        metadata={},
    )
    reranked = rerank_chunks("Why did checkout API fail in INC-402?", [generic, exact], top_k=2)
    assert [c.chunk_id for c in reranked] == ["exact", "generic"]
    assert reranked[0].rerank_score is not None
    assert reranked[0].rerank_score > (reranked[1].rerank_score or 0.0)


def test_in_memory_hybrid_search_rerank_toggle():
    corpus = [
        {
            "chunk_id": "c1",
            "doc_key": "doc-1",
            "content": "Redis failover steps using sentinel.",
        },
        {
            "chunk_id": "c2",
            "doc_key": "doc-2",
            "content": "SENTINEL FAILOVER command promotes replica.",
        },
    ]
    no_rerank = in_memory_hybrid_search("SENTINEL FAILOVER", corpus, top_k=2, rerank=False)
    assert len(no_rerank) == 2
    assert all(c.rerank_score is None for c in no_rerank)

    with_rerank = in_memory_hybrid_search("SENTINEL FAILOVER", corpus, top_k=2, rerank=True)
    assert len(with_rerank) == 2
    assert all(c.rerank_score is not None for c in with_rerank)


async def test_hybrid_search_rerank_toggle_async(monkeypatch):
    class _FakeRow:
        def __init__(self, chunk_id: str, doc_key: str, title: str, content: str):
            self.chunk_id = chunk_id
            self.document_id = f"doc-{chunk_id}"
            self.doc_key = doc_key
            self.title = title
            self.content = content
            self.metadata = {}

    class _FakeResult:
        def __init__(self, rows):
            self._rows = rows

        def fetchall(self):
            return self._rows

    class _FakeDB:
        def __init__(self):
            self.calls = 0

        async def execute(self, _stmt, _params=None):
            self.calls += 1
            if self.calls % 2 == 1:
                return _FakeResult(
                    [
                        _FakeRow("c1", "generic-ops", "General", "gateway troubleshooting"),
                        _FakeRow("c2", "inc-402", "INC-402", "INC-402 gateway 502"),
                    ]
                )
            return _FakeResult(
                [
                    _FakeRow("c1", "generic-ops", "General", "gateway troubleshooting"),
                    _FakeRow("c2", "inc-402", "INC-402", "INC-402 gateway 502"),
                ]
            )

    reset_embedding_cache()
    async def _no_op_persist():
        return None

    monkeypatch.setattr(retriever_mod, "persist_embedding_cache_stats", _no_op_persist)
    db = _FakeDB()
    reranked = await hybrid_search(db, query="INC-402", tenant_id="default", top_k=2, rerank=True)
    assert [c.chunk_id for c in reranked] == ["c2", "c1"]
    assert all(c.rerank_score is not None for c in reranked)

    raw = await hybrid_search(db, query="INC-402", tenant_id="default", top_k=2, rerank=False)
    assert [c.chunk_id for c in raw] == ["c1", "c2"]
    assert all(c.rerank_score is None for c in raw)
    reset_embedding_cache()


def test_embed_texts_lru_cache_stats_and_mode_separation(monkeypatch):
    reset_embedding_cache()
    assert get_embedding_cache_stats() == {
        "hits": 0,
        "misses": 0,
        "total_requests": 0,
        "hit_rate": None,
    }

    local_settings = types.SimpleNamespace(
        gemini_api_key="",
        embedding_model="gemini-embedding-001",
        embedding_dim=8,
    )
    monkeypatch.setattr(embeddings_mod, "get_settings", lambda: local_settings)

    vecs1 = embed_texts(["alpha", "beta"])
    assert len(vecs1) == 2
    assert get_embedding_cache_stats() == {
        "hits": 0,
        "misses": 2,
        "total_requests": 2,
        "hit_rate": 0.0,
    }

    # Mutating caller copy must not corrupt cached vector
    original_first = list(vecs1[0])
    vecs1[0][0] = 999.0

    vecs2 = embed_texts(["alpha", "gamma"])
    assert vecs2[0] == original_first
    assert get_embedding_cache_stats() == {
        "hits": 1,
        "misses": 3,
        "total_requests": 4,
        "hit_rate": 0.25,
    }

    # Mode separation: gemini key must NOT hit local cache entry for "alpha"
    gemini_settings = types.SimpleNamespace(
        gemini_api_key="live-key",
        embedding_model="gemini-embedding-001",
        embedding_dim=8,
    )
    monkeypatch.setattr(embeddings_mod, "get_settings", lambda: gemini_settings)

    mock_client = MagicMock()
    mock_client.models.embed_content.return_value = types.SimpleNamespace(
        embeddings=[types.SimpleNamespace(values=[0.5] * 8)]
    )
    monkeypatch.setattr(embeddings_mod.genai, "Client", lambda api_key: mock_client)

    gem_vecs1 = embed_texts(["alpha"])
    assert gem_vecs1 == [[0.5] * 8]
    assert mock_client.models.embed_content.call_count == 1

    gem_vecs2 = embed_texts(["alpha"])
    assert gem_vecs2 == [[0.5] * 8]
    assert mock_client.models.embed_content.call_count == 1
    assert get_embedding_cache_stats() == {
        "hits": 2,
        "misses": 4,
        "total_requests": 6,
        "hit_rate": round(2 / 6, 4),
    }

    reset_embedding_cache()
    assert get_embedding_cache_stats()["total_requests"] == 0


def test_embed_texts_cache_bounded_lru_and_transient_gemini_error(monkeypatch):
    reset_embedding_cache()
    local_settings = types.SimpleNamespace(
        gemini_api_key="",
        embedding_model="gemini-embedding-001",
        embedding_dim=4,
    )
    monkeypatch.setattr(embeddings_mod, "get_settings", lambda: local_settings)

    embed_texts([f"doc-{i}" for i in range(1030)])
    assert len(embeddings_mod._EMBEDDING_CACHE) == 1024

    # Transient Gemini error falls back without poisoning gemini cache
    reset_embedding_cache()
    gemini_settings = types.SimpleNamespace(
        gemini_api_key="live-key",
        embedding_model="gemini-embedding-001",
        embedding_dim=4,
    )
    monkeypatch.setattr(embeddings_mod, "get_settings", lambda: gemini_settings)

    def _fail_client(api_key):
        raise RuntimeError("transient outage")

    monkeypatch.setattr(embeddings_mod.genai, "Client", _fail_client)
    fallback_vecs = embed_texts(["transient-query"])
    assert len(fallback_vecs) == 1
    assert len(embeddings_mod._EMBEDDING_CACHE) == 0
    reset_embedding_cache()


def test_embed_texts_concurrent_thread_safety_and_lru_eviction(monkeypatch):
    import threading
    from concurrent.futures import ThreadPoolExecutor

    reset_embedding_cache()
    local_settings = types.SimpleNamespace(
        gemini_api_key="",
        embedding_model="gemini-embedding-001",
        embedding_dim=16,
    )
    monkeypatch.setattr(embeddings_mod, "get_settings", lambda: local_settings)

    num_threads = 16
    per_thread_iters = 150
    expected_requests = num_threads * per_thread_iters * 3
    lock = threading.Lock()
    completed = [0]

    def _worker(tid: int) -> None:
        for i in range(per_thread_iters):
            texts = [f"hot-{i % 20}", f"unique-{tid}-{i}", f"warm-{(tid + i) % 300}"]
            vecs = embed_texts(texts)
            assert len(vecs) == 3
            assert len(vecs[0]) == 16
            vecs[0][0] = -9999.0
            with lock:
                completed[0] += 3

    try:
        with ThreadPoolExecutor(max_workers=num_threads) as pool:
            futures = [pool.submit(_worker, t) for t in range(num_threads)]
            for fut in futures:
                fut.result()

        stats = get_embedding_cache_stats()
        assert completed[0] == expected_requests
        assert stats["total_requests"] == expected_requests
        assert stats["hits"] + stats["misses"] == stats["total_requests"]
        assert len(embeddings_mod._EMBEDDING_CACHE) <= 1024
        assert embed_texts(["hot-0"])[0][0] != -9999.0
    finally:
        reset_embedding_cache()

