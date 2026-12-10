"""Connecting to the database (DATABASE_URL), and the time helpers every query uses."""

from __future__ import annotations

from datetime import datetime, UTC
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine, make_url


def now() -> datetime:
    return datetime.now(UTC)


def iso_ms(value: datetime | None) -> str | None:
    """Like iso(), to the millisecond."""
    if value is None:
        return None
    if value.tzinfo is None:  # SQLite returns naive datetimes: they are UTC
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat(timespec="milliseconds")


def iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:  # SQLite returns naive datetimes: they are UTC
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat(timespec="seconds")


def engine_for(database_url: str) -> Engine:
    """postgresql://... (psycopg driver) or sqlite:///path. A SQLite file's folder is created."""
    url = make_url(database_url)
    if url.drivername in ("postgresql", "postgres"):
        url = url.set(drivername="postgresql+psycopg")
    if url.get_backend_name() == "sqlite" and url.database and url.database != ":memory:":
        Path(url.database).parent.mkdir(parents=True, exist_ok=True)
    return create_engine(url, pool_pre_ping=True)
