from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from packages.core.db import get_db
from packages.rag.ingestor import extract_text_from_pdf, ingest_document
from packages.rag.retriever import hybrid_search
from services.api.app.security.auth import OperatorPrincipal, verify_operator_token

router = APIRouter(prefix="/kb", tags=["knowledge-base"])


class KbIngestTextRequest(BaseModel):
    tenant_id: str = "default"
    doc_key: str
    title: str
    content: str
    doc_type: str = "runbook"
    role_scope: list[str] = Field(default_factory=lambda: ["default"])
    source_uri: str | None = None


class KbSearchRequest(BaseModel):
    tenant_id: str = "default"
    query: str
    role_scopes: list[str] = Field(default_factory=lambda: ["default"])
    top_k: int = 5


@router.post("/ingest")
async def ingest_text_doc(
    body: KbIngestTextRequest,
    db: AsyncSession = Depends(get_db),
    _: OperatorPrincipal = Depends(verify_operator_token),
):
    res = await ingest_document(
        db,
        tenant_id=body.tenant_id,
        doc_key=body.doc_key,
        title=body.title,
        content=body.content,
        doc_type=body.doc_type,
        role_scope=body.role_scope,
        source_uri=body.source_uri,
    )
    return res.__dict__


@router.post("/ingest/pdf")
async def ingest_pdf_doc(
    file: UploadFile = File(...),
    tenant_id: str = Form("default"),
    doc_key: str = Form(...),
    title: str = Form(...),
    doc_type: str = Form("runbook"),
    role_scope: str = Form("default"),
    db: AsyncSession = Depends(get_db),
    _: OperatorPrincipal = Depends(verify_operator_token),
):
    raw = await file.read()
    if not raw:
        raise HTTPException(status_code=400, detail="Empty PDF upload")
    try:
        text_content = extract_text_from_pdf(raw)
    except ImportError as exc:
        raise HTTPException(
            status_code=501,
            detail="PDF extraction is unavailable in this runtime; use POST /kb/ingest with extracted text.",
        ) from exc
    scopes = [s.strip() for s in role_scope.split(",") if s.strip()]
    res = await ingest_document(
        db,
        tenant_id=tenant_id,
        doc_key=doc_key,
        title=title,
        content=text_content,
        doc_type=doc_type,
        role_scope=scopes,
        source_uri=file.filename,
    )
    return res.__dict__


@router.post("/search")
async def search_kb(
    body: KbSearchRequest,
    db: AsyncSession = Depends(get_db),
):
    chunks = await hybrid_search(
        db,
        query=body.query,
        tenant_id=body.tenant_id,
        role_scopes=body.role_scopes,
        top_k=body.top_k,
    )
    return {"results": [c.__dict__ for c in chunks]}
