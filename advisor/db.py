"""Tiny database layer. All services go through fetch_all / fetch_one so tests can swap it out.

Queries use psycopg3 named parameters:  WHERE id = %(id)s
"""
from __future__ import annotations

from contextlib import contextmanager
from decimal import Decimal
from typing import Any

from . import config


def _clean(value: Any) -> Any:
    if isinstance(value, Decimal):
        return float(value)
    return value


def _connect():
    import psycopg  # imported lazily so the package imports without a driver installed
    from psycopg.rows import dict_row

    return psycopg.connect(config.DATABASE_URL, row_factory=dict_row)


def fetch_all(sql: str, params: dict | None = None) -> list[dict]:
    with _connect() as conn, conn.cursor() as cur:
        cur.execute(sql, params or {})
        rows = cur.fetchall()
    return [{k: _clean(v) for k, v in row.items()} for row in rows]


def fetch_one(sql: str, params: dict | None = None) -> dict | None:
    rows = fetch_all(sql, params)
    return rows[0] if rows else None


@contextmanager
def transaction():
    """One explicit transaction: yields a dict-row cursor, commits on success, rolls back on any error.
    Used only by the registration / exception-request write paths."""
    import psycopg  # noqa: F401
    from psycopg.rows import dict_row

    with psycopg.connect(config.DATABASE_URL, row_factory=dict_row) as conn:
        with conn.cursor() as cur:
            yield cur
        # leaving the outer `with` commits; an exception raised inside rolls the transaction back
