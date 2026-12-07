"""Test harness (no pytest needed: plain unittest).  Uses a real PostgreSQL loaded with schema.sql + a catalog + seed_students.sql.

Connection: env TEST_PG_HOST / TEST_PG_PORT / TEST_PG_DB (defaults match the sandbox).  When psycopg is
installed the normal advisor.db is used; otherwise queries go through the `psql` CLI (shim below)."""
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# Match the notebook's PostgreSQL installation by default; the old sandbox-only socket/port
# caused every notebook test to fail outside that special environment.
HOST = os.getenv("TEST_PG_HOST", os.getenv("PGHOST", "localhost"))
PORT = os.getenv("TEST_PG_PORT", os.getenv("PGPORT", "5432"))
DB = os.getenv("TEST_PG_DB", os.getenv("PGDATABASE", "advisor"))
USER = os.getenv("PGUSER", "postgres")
PASSWORD = os.getenv("PGPASSWORD", "")

if not PASSWORD:
    try:
        from urllib.parse import urlparse
        PASSWORD = urlparse(os.getenv("DATABASE_URL", "")).password or ""
    except Exception:
        PASSWORD = ""


def _lit(v):
    if v is None:
        return "NULL"
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, (list, tuple, set)):
        return "ARRAY[" + ",".join(_lit(x) for x in v) + "]::text[]"
    return "'" + str(v).replace("'", "''") + "'"


def psql_fetch_all(sql, params=None):
    params = params or {}
    rendered = re.sub(r"%\((\w+)\)s", lambda m: _lit(params[m.group(1)]), sql)
    wrapped = f"SELECT COALESCE(json_agg(t), '[]'::json) FROM ({rendered}) t;"
    env = os.environ.copy()
    if PASSWORD:
        env["PGPASSWORD"] = PASSWORD
    proc = subprocess.run(
        ["psql", "-h", HOST, "-p", PORT, "-U", USER, "-d", DB, "-At", "-v", "ON_ERROR_STOP=1"],
        input=wrapped, capture_output=True, text=True, env=env,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip())
    return json.loads(proc.stdout.strip() or "[]")


def install():
    """Route advisor.db through psql when psycopg is not installed."""
    from advisor import db

    try:
        import psycopg  # noqa: F401
        return
    except ImportError:
        pass
    db.fetch_all = psql_fetch_all
    db.fetch_one = lambda sql, params=None: (psql_fetch_all(sql, params) or [None])[0]


def database_ready() -> bool:
    """Check the configured test database once so integration tests can skip cleanly offline."""
    try:
        from advisor import db
        if not shutil.which("psql"):
            try:
                import psycopg  # noqa: F401
            except ImportError:
                return False
        return bool(db.fetch_one("SELECT 1 AS ok"))
    except Exception:
        return False


DATABASE_READY = database_ready()


def sid(number: str) -> int:
    from advisor import db

    return db.fetch_one("SELECT id FROM students WHERE student_number = %(n)s", {"n": number})["id"]


install()
