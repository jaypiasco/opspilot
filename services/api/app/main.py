import asyncio
import contextlib
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text

from packages.core.db import get_engine
from services.api.app.routers.admin import admin_router, auth_router
from services.api.app.routers.ingest import router as ingest_router
from services.api.app.routers.kb import router as kb_router
from services.api.app.worker import worker_loop

logger = logging.getLogger("opspilot.api")


async def _default_event_handler(job: dict) -> dict:
    # Wired to LangGraph orchestrator once packages.agents is imported
    from packages.agents.graph import run_opspilot_event

    return await run_opspilot_event(job)


@asynccontextmanager
async def lifespan(app: FastAPI):
    stop_event = asyncio.Event()
    worker_task = asyncio.create_task(worker_loop(_default_event_handler, stop_event))
    try:
        yield
    finally:
        stop_event.set()
        worker_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await worker_task


app = FastAPI(
    title="OpsPilot API & Security Gate",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://127.0.0.1:3000"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(ingest_router)
app.include_router(kb_router)
app.include_router(auth_router)
app.include_router(admin_router)


@app.get("/health")
async def health_check():
    db_ok = False
    try:
        async with get_engine().connect() as conn:
            await conn.execute(text("SELECT 1"))
            db_ok = True
    except Exception:
        db_ok = False
    return {"status": "ok", "database": "connected" if db_ok else "unreachable"}
