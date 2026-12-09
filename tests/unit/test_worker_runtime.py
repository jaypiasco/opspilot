from contextlib import asynccontextmanager
from typing import Any

import pytest

from services.api.app import worker


class _Row:
    def __init__(self, values: dict[str, Any]):
        self._mapping = values
        for key, value in values.items():
            setattr(self, key, value)


class _Result:
    def __init__(self, row: _Row | None = None):
        self._row = row

    def fetchone(self):
        return self._row


@pytest.mark.parametrize(("attempts", "expected_status", "expect_dlq_event"), [
    (4, "pending", False),
    (5, "dlq", True),
])
async def test_worker_emits_dlq_event_only_after_committed_transition(
    monkeypatch, attempts, expected_status, expect_dlq_event
):
    timeline: list[str] = []
    events: list[tuple[str, dict[str, Any]]] = []
    session_count = 0

    class _Session:
        def __init__(self, index: int):
            self.index = index

        async def execute(self, statement, _params=None):
            query = str(statement)
            if "FROM next_job" in query:
                return _Result(
                    _Row(
                        {
                            "id": "event-uuid",
                            "idempotency_key": "webhook:event-1",
                            "tenant_id": "tenant-a",
                            "source": "webhook",
                            "sanitized_text": "redacted",
                            "thread_id": None,
                            "attempts": attempts,
                            "metadata": {},
                        }
                    )
                )
            if "RETURNING daily_token_cap" in query:
                return _Result(
                    _Row(
                        {
                            "daily_token_cap": 1000,
                            "daily_usd_cap": 25.0,
                            "tokens_used_today": 0,
                            "usd_used_today": 0.0,
                        }
                    )
                )
            return _Result()

        async def commit(self):
            timeline.append(f"commit-{self.index}")

    def session_factory():
        nonlocal session_count
        session_count += 1
        session = _Session(session_count)

        @asynccontextmanager
        async def context():
            yield session

        return context()

    class _EventLogger:
        def warning(self, event: str, **kwargs):
            timeline.append("dlq-event")
            events.append((event, kwargs))

    monkeypatch.setattr(worker, "get_session_factory", lambda: session_factory)
    monkeypatch.setattr(worker, "event_logger", _EventLogger())

    async def failing_handler(_job):
        raise RuntimeError("no sensitive payload in event")

    assert await worker.process_one_event(failing_handler) is True
    assert session_count == 2
    if expect_dlq_event:
        assert timeline.index("commit-2") < timeline.index("dlq-event")
        assert events == [
            (
                "worker.dlq.transitioned",
                {"event_id": "event-uuid", "attempts": attempts},
            )
        ]
    else:
        assert "dlq-event" not in timeline
        assert events == []


async def test_standalone_worker_entrypoint_runs_worker_loop(monkeypatch):
    calls = {}

    class FakeLoop:
        def add_signal_handler(self, signum, callback):
            calls.setdefault("signals", []).append(signum)

    async def fake_worker_loop(handler, stop_event):
        calls["handler"] = handler
        calls["stop_event"] = stop_event

    async def fake_initialize():
        calls["initialized"] = True
        return True

    async def fake_close():
        calls["closed"] = True

    async def fake_dispose():
        calls["disposed"] = True

    monkeypatch.setattr(worker.asyncio, "get_running_loop", lambda: FakeLoop())
    monkeypatch.setattr(worker, "worker_loop", fake_worker_loop)
    monkeypatch.setattr(worker, "_initialize_checkpointer", fake_initialize)
    monkeypatch.setattr(worker, "_close_checkpointer", fake_close)
    monkeypatch.setattr(worker, "dispose_engine", fake_dispose)
    await worker.run_worker()
    assert calls["handler"] is worker.default_event_handler
    assert calls["stop_event"] is not None
    assert len(calls["signals"]) == 2
    assert calls["initialized"] is True
    assert calls["closed"] is True
    assert calls["disposed"] is True


async def test_standalone_worker_fails_startup_when_checkpointer_is_unavailable(monkeypatch):
    calls = {"loop": False, "closed": False, "disposed": False}

    class FakeLoop:
        def add_signal_handler(self, _signum, _callback):
            pass

    async def fake_initialize():
        return False

    async def fake_worker_loop(_handler, _stop_event):
        calls["loop"] = True

    async def fake_close():
        calls["closed"] = True

    async def fake_dispose():
        calls["disposed"] = True

    monkeypatch.setattr(worker.asyncio, "get_running_loop", lambda: FakeLoop())
    monkeypatch.setattr(worker, "worker_loop", fake_worker_loop)
    monkeypatch.setattr(worker, "_initialize_checkpointer", fake_initialize)
    monkeypatch.setattr(worker, "_close_checkpointer", fake_close)
    monkeypatch.setattr(worker, "dispose_engine", fake_dispose)

    with pytest.raises(RuntimeError, match="Unable to initialize"):
        await worker.run_worker()
    assert calls == {"loop": False, "closed": True, "disposed": True}
