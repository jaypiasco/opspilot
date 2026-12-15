import asyncio
import logging
import signal
import time
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from packages.core.db import dispose_engine, get_session_factory
from packages.core.logging import configure_logging

configure_logging()
logger = logging.getLogger("opspilot.worker")
event_logger = structlog.get_logger("opspilot.worker")

EventHandler = Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]


async def default_event_handler(job: dict[str, Any]) -> dict[str, Any]:
    from packages.agents.graph import run_opspilot_event

    return await run_opspilot_event(job)


async def check_and_increment_tenant_budget(db: AsyncSession, tenant_id: str) -> bool:
    """Ensure tenant has not exceeded daily USD/token caps; auto-reset on new UTC day."""
    await db.execute(
        text(
            """
            INSERT INTO tenant_budgets (tenant_id)
            VALUES (:tenant_id)
            ON CONFLICT (tenant_id) DO NOTHING
            """
        ),
        {"tenant_id": tenant_id},
    )
    row = (
        await db.execute(
            text(
                """
                UPDATE tenant_budgets
                SET tokens_used_today = CASE WHEN budget_date < CURRENT_DATE THEN 0 ELSE tokens_used_today END,
                    usd_used_today = CASE WHEN budget_date < CURRENT_DATE THEN 0.0 ELSE usd_used_today END,
                    budget_date = CURRENT_DATE,
                    updated_at = NOW()
                WHERE tenant_id = :tenant_id
                RETURNING daily_token_cap, daily_usd_cap, tokens_used_today, usd_used_today
                """
            ),
            {"tenant_id": tenant_id},
        )
    ).fetchone()
    if row is None:
        return True
    return (row.tokens_used_today < row.daily_token_cap) and (row.usd_used_today < row.daily_usd_cap)


async def claim_next_inbound_event(db: AsyncSession) -> dict[str, Any] | None:
    """Atomically claim one pending event using PostgreSQL FOR UPDATE SKIP LOCKED."""
    row = (
        await db.execute(
            text(
                """
                WITH next_job AS (
                    SELECT id
                    FROM inbound_events
                    WHERE status = 'pending'
                       OR (status = 'processing' AND locked_at < NOW() - INTERVAL '5 minutes')
                    ORDER BY created_at ASC
                    LIMIT 1
                    FOR UPDATE SKIP LOCKED
                )
                UPDATE inbound_events e
                SET status = 'processing',
                    attempts = e.attempts + 1,
                    locked_at = NOW(),
                    updated_at = NOW()
                FROM next_job
                WHERE e.id = next_job.id
                RETURNING e.id, e.idempotency_key, e.tenant_id, e.source,
                          e.sanitized_text, e.thread_id, e.attempts, e.metadata
                """
            )
        )
    ).fetchone()
    await db.commit()
    return dict(row._mapping) if row else None


async def process_one_event(handler: EventHandler) -> bool:
    factory = get_session_factory()
    job: dict[str, Any] | None = None
    try:
        async with factory() as db:
            job = await claim_next_inbound_event(db)
            if not job:
                return False

            event_id = str(job["id"])
            tenant_id = job["tenant_id"]
            thread_id = job["thread_id"] or str(uuid.uuid4())

            within_budget = await check_and_increment_tenant_budget(db, tenant_id)
            if not within_budget:
                await db.execute(
                    text(
                        """
                        UPDATE inbound_events
                        SET status = 'failed', last_error = 'Tenant daily budget cap exceeded', updated_at = NOW()
                        WHERE id = CAST(:id AS uuid)
                        """
                    ),
                    {"id": event_id},
                )
                await db.commit()
                return True
            await db.commit()

        result = await handler({**job, "thread_id": thread_id})
        final_status = "awaiting_hitl" if result.get("hitl_pending") else "completed"
        async with factory() as db:
            await db.execute(
                text(
                    """
                    UPDATE inbound_events
                    SET status = :status, thread_id = :thread_id, locked_at = NULL, updated_at = NOW()
                    WHERE id = CAST(:id AS uuid)
                    """
                ),
                {"status": final_status, "thread_id": thread_id, "id": event_id},
            )
            await db.commit()
        return True
    except Exception as exc:
        if job is None:
            raise
        event_id = str(job["id"])
        logger.exception("Failed processing inbound_event %s", event_id)
        next_status = "dlq" if job["attempts"] >= 5 else "pending"
        async with factory() as db:
            await db.execute(
                text(
                    """
                    UPDATE inbound_events
                    SET status = :status, last_error = :err, locked_at = NULL, updated_at = NOW()
                    WHERE id = CAST(:id AS uuid)
                    """
                ),
                {"status": next_status, "err": str(exc)[:1000], "id": event_id},
            )
            await db.commit()
        if next_status == "dlq":
            event_logger.warning(
                "worker.dlq.transitioned",
                event_id=event_id,
                attempts=job["attempts"],
            )
        return True


async def drain_pending_events(
    handler: EventHandler,
    *,
    max_jobs: int = 10,
    time_budget_seconds: float = 20.0,
) -> dict[str, Any]:
    start = time.monotonic()
    processed = 0
    more_pending = False

    while processed < max_jobs and (time.monotonic() - start) < time_budget_seconds:
        did_process = await process_one_event(handler)
        if not did_process:
            more_pending = False
            break
        processed += 1
    else:
        if processed > 0:
            more_pending = True

    elapsed_ms = int((time.monotonic() - start) * 1000)
    return {
        "processed": processed,
        "more_pending": more_pending,
        "elapsed_ms": elapsed_ms,
    }


async def worker_loop(handler: EventHandler, stop_event: asyncio.Event, poll_seconds: float = 1.5):
    while not stop_event.is_set():
        try:
            processed = await process_one_event(handler)
            if not processed:
                await asyncio.sleep(poll_seconds)
        except Exception:
            logger.exception("Worker loop error")
            await asyncio.sleep(poll_seconds)


async def run_worker() -> None:
    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for signum in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(signum, stop_event.set)
        except (NotImplementedError, RuntimeError):
            continue
    try:
        if not await _initialize_checkpointer():
            raise RuntimeError("Unable to initialize the worker Postgres checkpointer.")
        await worker_loop(default_event_handler, stop_event)
    finally:
        try:
            await _close_checkpointer()
        finally:
            await dispose_engine()


async def _initialize_checkpointer() -> bool:
    from packages.agents.graph import init_checkpointer_tables

    return await init_checkpointer_tables()


async def _close_checkpointer() -> None:
    from packages.agents.graph import close_checkpointer

    await close_checkpointer()


if __name__ == "__main__":
    asyncio.run(run_worker())
