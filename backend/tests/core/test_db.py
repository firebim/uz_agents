"""Database engine URL normalization, pool bounds and Supabase RLS table coverage."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from sqlmodel import SQLModel

from app.core.db import (
    DB_MAX_OVERFLOW,
    DB_POOL_RECYCLE_SECONDS,
    DB_POOL_SIZE,
    make_engine,
    normalize_database_url,
)
from app.main import create_all_tables

REPO_ROOT = Path(__file__).resolve().parents[3]
SUPABASE_RLS_SQL = REPO_ROOT / "ops" / "deploy" / "supabase_rls_lockdown.sql"


@pytest.mark.spec("REQ-000-12")
@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (
            "postgres://app:pw@db.example.test:5432/postgres",
            "postgresql+psycopg://app:pw@db.example.test:5432/postgres",
        ),
        (
            "postgresql://app:pw@db.example.test:5432/postgres?sslmode=require",
            "postgresql+psycopg://app:pw@db.example.test:5432/postgres?sslmode=require",
        ),
        (
            "postgresql+psycopg://app:pw@db.example.test:5432/postgres",
            "postgresql+psycopg://app:pw@db.example.test:5432/postgres",
        ),
        (
            "postgresql+asyncpg://app:pw@db.example.test:5432/postgres",
            "postgresql+asyncpg://app:pw@db.example.test:5432/postgres",
        ),
        ("sqlite://", "sqlite://"),
        ("sqlite:///tmp/test.db", "sqlite:///tmp/test.db"),
    ],
)
def test_normalize_database_url(raw: str, expected: str) -> None:
    assert normalize_database_url(raw) == expected


@pytest.mark.spec("REQ-000-12")
@pytest.mark.spec("REQ-000-13")
@pytest.mark.parametrize(
    "url",
    [
        "postgres://app:pw@db.example.test:5432/postgres",
        "postgresql://app:pw@db.example.test:5432/postgres?sslmode=require",
        "postgresql+psycopg://app:pw@db.example.test:5432/postgres",
    ],
)
def test_make_engine_normalizes_postgres_and_sets_pool_bounds(url: str) -> None:
    engine = make_engine(url)
    try:
        assert engine.url.drivername == "postgresql+psycopg"
        assert engine.dialect.driver == "psycopg"
        assert engine.pool._pre_ping is True  # noqa: SLF001
        assert engine.pool.size() == DB_POOL_SIZE
        assert engine.pool._max_overflow == DB_MAX_OVERFLOW  # noqa: SLF001
        assert engine.pool._recycle == DB_POOL_RECYCLE_SECONDS  # noqa: SLF001
    finally:
        engine.dispose()


def test_supabase_rls_sql_covers_every_table() -> None:
    """Every table created by ``create_all_tables`` has an RLS statement in the deploy SQL."""
    engine = make_engine("sqlite://")
    try:
        create_all_tables(engine)
    finally:
        engine.dispose()
    expected_tables = set(SQLModel.metadata.tables.keys())
    assert len(expected_tables) >= 22

    sql = SUPABASE_RLS_SQL.read_text(encoding="utf-8")
    sql_code = "\n".join(line for line in sql.splitlines() if not line.lstrip().startswith("--"))
    locked_tables = set(
        re.findall(
            r"ALTER TABLE IF EXISTS public\.([a-z0-9_]+) ENABLE ROW LEVEL SECURITY;",
            sql_code,
        )
    )
    assert locked_tables == expected_tables
    assert "FORCE ROW LEVEL SECURITY" not in sql_code.upper()
    # Every table is also listed in the REVOKE block and the final verification SELECT.
    for table in expected_tables:
        assert sql_code.count(f"'{table}'") >= 2, f"{table} missing in REVOKE or SELECT block"
