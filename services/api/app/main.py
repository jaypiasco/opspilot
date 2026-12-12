import asyncio
import contextlib
import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text

from packages.agents.graph import close_checkpointer, init_checkpointer_tables
from packages.core.config import get_settings
from packages.core.db import dispose_engine, get_engine, is_serverless
from packages.core.logging import configure_logging
from services.api.app.routers.admin import admin_router, auth_router, cron_router
from services.api.app.routers.ingest import router as ingest_router
from services.api.app.routers.kb import router as kb_router
from services.api.app.worker import default_event_handler, worker_loop

configure_logging()
logger = logging.getLogger("opspilot.api")


def _should_run_inline_worker() -> bool:
    enabled = os.getenv("RUN_INLINE_WORKER", "").strip().lower() in ("1", "true", "yes")
    return enabled and not is_serverless()


_default_event_handler = default_event_handler


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_checkpointer_tables()
    stop_event = asyncio.Event()
    worker_task = None
    if _should_run_inline_worker():
        worker_task = asyncio.create_task(worker_loop(_default_event_handler, stop_event))
    try:
        yield
    finally:
        if worker_task is not None:
            stop_event.set()
            worker_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await worker_task
        await close_checkpointer()
        await dispose_engine()


app = FastAPI(
    title="OpsPilot API & Security Gate",
    version="0.1.0",
    lifespan=lifespan,
)

_settings = get_settings()
_cors_origins = [
    origin.strip() for origin in _settings.cors_origins.split(",") if origin.strip()
]
if not _cors_origins:
    _cors_origins = ["http://localhost:3000", "http://127.0.0.1:3000"]

app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(ingest_router)
app.include_router(kb_router)
app.include_router(auth_router)
app.include_router(admin_router)
app.include_router(cron_router)


@app.get("/health")
async def health_check():
    db_ok = False
    try:
        async with get_engine().connect() as conn:
            await conn.execute(text("SELECT 1"))
            db_ok = True
    except Exception as exc:
        logger.warning("Health check database probe failed: %s", exc)
        db_ok = False
    return {"status": "ok", "database": "connected" if db_ok else "unreachable"}
