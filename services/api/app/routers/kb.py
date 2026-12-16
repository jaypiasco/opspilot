import hmac

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, UploadFile, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from packages.core.config import Settings, get_settings
from packages.core.db import get_db, is_serverless
from packages.rag.ingestor import extract_text_from_pdf, ingest_document
from packages.rag.retriever import hybrid_search
from services.api.app.security.auth import OperatorPrincipal, verify_operator_token

router = APIRouter(prefix="/kb", tags=["knowledge-base"])

_DEV_DEFAULT_API_SECRET = "opspilot-dev-hmac-secret"
_kb_bearer = HTTPBearer(auto_error=False)


def _resolve_kb_shared_secrets(settings: Settings) -> list[str]:
    secrets: list[str] = []
    if settings.opspilot_secret:
        secrets.append(settings.opspilot_secret)
        if (
            settings.opspilot_api_secret
            and settings.opspilot_api_secret != _DEV_DEFAULT_API_SECRET
            and settings.opspilot_api_secret not in secrets
        ):
            secrets.append(settings.opspilot_api_secret)
    elif is_serverless() and settings.opspilot_api_secret == _DEV_DEFAULT_API_SECRET:
        return []
    elif settings.opspilot_api_secret:
        secrets.append(settings.opspilot_api_secret)
    return secrets


def verify_kb_ingest_auth(
    x_opspilot_secret: str | None = Header(default=None, alias="X-OpsPilot-Secret"),
    creds: HTTPAuthorizationCredentials | None = Depends(_kb_bearer),
) -> OperatorPrincipal:
    if x_opspilot_secret is not None:
        secrets = _resolve_kb_shared_secrets(get_settings())
        if not secrets or not any(
            hmac.compare_digest(x_opspilot_secret, secret) for secret in secrets
        ):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid X-OpsPilot-Secret",
            )
        return OperatorPrincipal(username="n8n-service", role="operator")
    if creds is not None:
        return verify_operator_token(creds)
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Missing operator JWT or X-OpsPilot-Secret",
    )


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
    _: OperatorPrincipal = Depends(verify_kb_ingest_auth),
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


@router.get("/documents")
async def list_kb_documents(
    tenant_id: str | None = None,
    db: AsyncSession = Depends(get_db),
    _: OperatorPrincipal = Depends(verify_operator_token),
):
    rows = await db.execute(
        text(
            """
            SELECT
                d.id::text AS id,
                d.tenant_id,
                d.doc_key,
                d.title,
                d.doc_type,
                d.role_scope,
                d.source_uri,
                d.version,
                d.created_at,
                COUNT(c.id)::int AS chunk_count
            FROM documents d
            LEFT JOIN document_chunks c ON c.document_id = d.id
            WHERE d.is_active = TRUE
              AND (CAST(:tenant_id AS text) IS NULL OR d.tenant_id = :tenant_id)
            GROUP BY d.id
            ORDER BY d.created_at DESC
            LIMIT 100
            """
        ),
        {"tenant_id": tenant_id},
    )
    return {"items": [dict(r._mapping) for r in rows.fetchall()]}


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
