import hashlib
import json
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from packages.rag.chunker import chunk_document
from packages.rag.embeddings import embed_texts, persist_embedding_cache_stats


@dataclass
class IngestResult:
    document_id: str
    doc_key: str
    version: int
    chunks_created: int
    skipped_unchanged: bool = False


def extract_text_from_pdf(pdf_bytes: bytes) -> str:
    """Extract clean text from a PDF using PyMuPDF (fitz)."""
    import fitz

    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    pages = [page.get_text("text") for page in doc]
    doc.close()
    return "\n\n".join(p.strip() for p in pages if p.strip())


async def ingest_document(
    db: AsyncSession,
    *,
    tenant_id: str,
    doc_key: str,
    title: str,
    content: str,
    doc_type: str = "runbook",
    role_scope: list[str] | None = None,
    source_uri: str | None = None,
) -> IngestResult:
    """Atomically ingest or update a document; supersedes prior versions when content_hash changes."""
    scopes = role_scope or ["default"]
    content_hash = hashlib.sha256(content.encode("utf-8")).hexdigest()

    existing = (
        await db.execute(
            text(
                """
                SELECT id, version, content_hash
                FROM documents
                WHERE tenant_id = :tenant_id AND doc_key = :doc_key AND is_active = TRUE
                LIMIT 1
                """
            ),
            {"tenant_id": tenant_id, "doc_key": doc_key},
        )
    ).fetchone()

    if existing and existing.content_hash == content_hash:
        return IngestResult(
            document_id=str(existing.id),
            doc_key=doc_key,
            version=existing.version,
            chunks_created=0,
            skipped_unchanged=True,
        )

    next_version = (existing.version + 1) if existing else 1

    if existing:
        await db.execute(
            text("UPDATE documents SET is_active = FALSE WHERE id = :doc_id"),
            {"doc_id": existing.id},
        )
        await db.execute(
            text("UPDATE document_chunks SET is_active = FALSE WHERE document_id = :doc_id"),
            {"doc_id": existing.id},
        )

    new_doc = (
        await db.execute(
            text(
                """
                INSERT INTO documents (tenant_id, doc_key, title, doc_type, role_scope, source_uri, content_hash, version, is_active)
                VALUES (:tenant_id, :doc_key, :title, :doc_type, :role_scope, :source_uri, :content_hash, :version, TRUE)
                RETURNING id
                """
            ),
            {
                "tenant_id": tenant_id,
                "doc_key": doc_key,
                "title": title,
                "doc_type": doc_type,
                "role_scope": scopes,
                "source_uri": source_uri,
                "content_hash": content_hash,
                "version": next_version,
            },
        )
    ).fetchone()
    doc_id = new_doc.id

    chunks = chunk_document(content)
    embeddings = embed_texts([c.content for c in chunks])
    await persist_embedding_cache_stats()

    for chunk, emb in zip(chunks, embeddings, strict=True):
        emb_literal = "[" + ",".join(f"{x:.6f}" for x in emb) + "]"
        await db.execute(
            text(
                """
                INSERT INTO document_chunks (
                    document_id, tenant_id, role_scope, is_active,
                    chunk_index, content, token_count, metadata, embedding
                )
                VALUES (
                    :document_id, :tenant_id, :role_scope, TRUE,
                    :chunk_index, :content, :token_count, CAST(:metadata AS jsonb), CAST(:embedding AS vector)
                )
                """
            ),
            {
                "document_id": doc_id,
                "tenant_id": tenant_id,
                "role_scope": scopes,
                "chunk_index": chunk.index,
                "content": chunk.content,
                "token_count": chunk.token_count,
                "metadata": json.dumps({"title": title, "doc_type": doc_type, "heading": chunk.heading}),
                "embedding": emb_literal,
            },
        )

    await db.commit()
    return IngestResult(
        document_id=str(doc_id),
        doc_key=doc_key,
        version=next_version,
        chunks_created=len(chunks),
    )
