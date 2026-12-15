import os
from collections.abc import AsyncGenerator
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from packages.core.config import get_settings

_engine = None
_session_factory = None

_SSL_REQUIRE_MODES = {"require", "verify-ca", "verify-full"}


def is_serverless() -> bool:
    for var in ("VERCEL", "VERCEL_ENV", "SERVERLESS"):
        val = os.getenv(var, "").strip().lower()
        if val and val not in ("0", "false", "no"):
            return True
    return False


def _prepare_async_db_url(raw_url: str) -> tuple[str, dict[str, Any]]:
    """Strip asyncpg-incompatible query params and configure SSL/statement-cache args."""
    connect_args: dict[str, Any] = {}
    if not raw_url:
        return raw_url, connect_args

    parts = urlsplit(raw_url)
    if "asyncpg" not in parts.scheme.lower():
        return raw_url, connect_args

    connect_args["statement_cache_size"] = 0
    if not parts.query:
        return raw_url, connect_args

    kept_params: list[tuple[str, str]] = []
    for key, value in parse_qsl(parts.query, keep_blank_values=True):
        lowered = key.lower()
        if lowered == "sslmode":
            if value.lower() in _SSL_REQUIRE_MODES:
                connect_args["ssl"] = "require"
            continue
        if lowered == "channel_binding":
            continue
        kept_params.append((key, value))

    clean_url = urlunsplit(
        (parts.scheme, parts.netloc, parts.path, urlencode(kept_params), parts.fragment)
    )
    return clean_url, connect_args


def get_engine():
    global _engine
    if _engine is None:
        settings = get_settings()
        db_url, connect_args = _prepare_async_db_url(settings.database_url)
        kwargs: dict[str, Any] = {"connect_args": connect_args}
        if is_serverless():
            kwargs["poolclass"] = NullPool
        else:
            kwargs["pool_pre_ping"] = True
            kwargs["pool_size"] = settings.db_pool_size
            kwargs["max_overflow"] = settings.db_max_overflow
            kwargs["pool_timeout"] = settings.db_pool_timeout_seconds
            kwargs["pool_recycle"] = settings.db_pool_recycle_seconds
        _engine = create_async_engine(db_url, **kwargs)
    return _engine


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    global _session_factory
    if _session_factory is None:
        _session_factory = async_sessionmaker(
            get_engine(),
            class_=AsyncSession,
            expire_on_commit=False,
        )
    return _session_factory


async def dispose_engine() -> None:
    global _engine, _session_factory
    if _engine is not None:
        await _engine.dispose()
        _engine = None
    _session_factory = None


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    factory = get_session_factory()
    async with factory() as session:
        yield session
