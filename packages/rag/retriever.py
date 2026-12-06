from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from packages.rag.embeddings import deterministic_fallback_embedding, embed_texts


@dataclass
class RetrievedChunk:
    chunk_id: str
    document_id: str
    doc_key: str
    title: str
    content: str
    rrf_score: float
    metadata: dict[str, Any]


def rrf_fuse(
    dense_ids: list[str],
    sparse_ids: list[str],
    k: int = 60,
) -> dict[str, float]:
    """Reciprocal Rank Fusion over dense vector and sparse BM25/FTS ranked lists."""
    scores: dict[str, float] = {}
    for rank, cid in enumerate(dense_ids, start=1):
        scores[cid] = scores.get(cid, 0.0) + 1.0 / (k + rank)
    for rank, cid in enumerate(sparse_ids, start=1):
        scores[cid] = scores.get(cid, 0.0) + 1.0 / (k + rank)
    return scores


async def hybrid_search(
    db: AsyncSession,
    *,
    query: str,
    tenant_id: str,
    role_scopes: list[str] | None = None,
    top_k: int = 5,
    candidate_pool: int = 20,
) -> list[RetrievedChunk]:
    """Hybrid pgvector + PostgreSQL FTS search with SQL-level tenant/RBAC & active-lifecycle filtering."""
    scopes = role_scopes or ["default"]
    query_vec = embed_texts([query])[0]
    vec_literal = "[" + ",".join(f"{x:.6f}" for x in query_vec) + "]"

    dense_rows = (
        await db.execute(
            text(
                """
                SELECT c.id::text AS chunk_id, c.document_id::text AS document_id,
                       d.doc_key, d.title, c.content, c.metadata
                FROM document_chunks c
                JOIN documents d ON d.id = c.document_id
                WHERE c.tenant_id = :tenant_id
                  AND c.is_active = TRUE
                  AND d.is_active = TRUE
                  AND c.role_scope && :scopes
                ORDER BY c.embedding <=> CAST(:qvec AS vector)
                LIMIT :limit
                """
            ),
            {"tenant_id": tenant_id, "scopes": scopes, "qvec": vec_literal, "limit": candidate_pool},
        )
    ).fetchall()

    sparse_rows = (
        await db.execute(
            text(
                """
                SELECT c.id::text AS chunk_id, c.document_id::text AS document_id,
                       d.doc_key, d.title, c.content, c.metadata,
                       ts_rank_cd(c.tsv, plainto_tsquery('english', :query)) AS bm25_rank
                FROM document_chunks c
                JOIN documents d ON d.id = c.document_id
                WHERE c.tenant_id = :tenant_id
                  AND c.is_active = TRUE
                  AND d.is_active = TRUE
                  AND c.role_scope && :scopes
                  AND c.tsv @@ plainto_tsquery('english', :query)
                ORDER BY bm25_rank DESC
                LIMIT :limit
                """
            ),
            {"tenant_id": tenant_id, "scopes": scopes, "query": query, "limit": candidate_pool},
        )
    ).fetchall()

    by_id: dict[str, Any] = {}
    for r in dense_rows:
        by_id[r.chunk_id] = r
    for r in sparse_rows:
        by_id[r.chunk_id] = r

    fused = rrf_fuse([r.chunk_id for r in dense_rows], [r.chunk_id for r in sparse_rows])
    ranked_ids = sorted(fused, key=lambda cid: fused[cid], reverse=True)[:top_k]

    return [
        RetrievedChunk(
            chunk_id=cid,
            document_id=by_id[cid].document_id,
            doc_key=by_id[cid].doc_key,
            title=by_id[cid].title,
            content=by_id[cid].content,
            rrf_score=round(fused[cid], 5),
            metadata=dict(by_id[cid].metadata or {}),
        )
        for cid in ranked_ids
    ]


def in_memory_hybrid_search(
    query: str,
    corpus: list[dict[str, Any]],
    tenant_id: str = "default",
    role_scopes: list[str] | None = None,
    top_k: int = 5,
) -> list[RetrievedChunk]:
    """In-memory BM25 + dense cosine + RRF hybrid retriever for CI golden-dataset evals."""
    scopes = set(role_scopes or ["default"])
    filtered = [
        doc
        for doc in corpus
        if doc.get("tenant_id", "default") == tenant_id
        and doc.get("is_active", True)
        and (scopes & set(doc.get("role_scope", ["default"])))
    ]
    if not filtered:
        return []

    from rank_bm25 import BM25Okapi

    tokenized_docs = [d["content"].lower().split() for d in filtered]
    bm25 = BM25Okapi(tokenized_docs)
    bm25_scores = bm25.get_scores(query.lower().split())
    sparse_ranked = [
        filtered[i]["chunk_id"]
        for i in sorted(range(len(filtered)), key=lambda i: bm25_scores[i], reverse=True)
    ]

    q_vec = deterministic_fallback_embedding(query)
    dense_scores = []
    for d in filtered:
        d_vec = deterministic_fallback_embedding(d["content"])
        sim = sum(a * b for a, b in zip(q_vec, d_vec, strict=True))
        dense_scores.append(sim)
    dense_ranked = [
        filtered[i]["chunk_id"]
        for i in sorted(range(len(filtered)), key=lambda i: dense_scores[i], reverse=True)
    ]

    fused = rrf_fuse(dense_ranked, sparse_ranked)
    by_id = {d["chunk_id"]: d for d in filtered}
    top_ids = sorted(fused, key=lambda cid: fused[cid], reverse=True)[:top_k]

    return [
        RetrievedChunk(
            chunk_id=cid,
            document_id=by_id[cid].get("document_id", cid),
            doc_key=by_id[cid]["doc_key"],
            title=by_id[cid].get("title", by_id[cid]["doc_key"]),
            content=by_id[cid]["content"],
            rrf_score=round(fused[cid], 5),
            metadata=by_id[cid].get("metadata", {}),
        )
        for cid in top_ids
    ]
