"""One-shot database setup for the Streamlit app.

    python setup_db.py                 # create DB if missing, load schema + demo data + v6-v9 migrations, build bylaws index
    python setup_db.py --embeddings    # also build semantic embeddings (needs sentence-transformers, downloads bge-m3)
    python setup_db.py --keep-index    # skip rebuilding the bylaws index

WARNING: schema.sql DROPS and recreates every prototype table. Use it on the demo database only.
DATABASE_URL defaults to postgresql://postgres:postgres@localhost:5432/advisor
"""
import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

try:
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
except ImportError:
    pass

import psycopg  # noqa: E402
from psycopg.conninfo import conninfo_to_dict, make_conninfo  # noqa: E402

from advisor import config  # noqa: E402

FILES = ["schema.sql", "seed_catalog.sql", "seed_students.sql", "migration_v6_registration_exceptions.sql", "migration_v7_load_rules_demo.sql",
         "migration_v8_seat_alerts.sql", "migration_v9_monitoring_email.sql"]


def ensure_database() -> None:
    info = conninfo_to_dict(config.DATABASE_URL)
    dbname = info.get("dbname") or "advisor"
    admin = make_conninfo(config.DATABASE_URL, dbname="postgres")
    with psycopg.connect(admin, autocommit=True) as conn:
        exists = conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (dbname,)).fetchone()
        if not exists:
            conn.execute(f'CREATE DATABASE "{dbname}"')
            print(f"created database {dbname}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--embeddings", action="store_true")
    ap.add_argument("--keep-index", action="store_true")
    args = ap.parse_args()

    ensure_database()
    with psycopg.connect(config.DATABASE_URL, autocommit=True) as conn:
        for name in FILES:
            conn.execute((ROOT / name).read_text(encoding="utf-8"))
            print("OK  ", name)
        n_students = conn.execute("SELECT count(*) FROM students").fetchone()[0]
        n_sections = conn.execute("SELECT count(*) FROM course_sections WHERE term = '2026-SPRING'").fetchone()[0]
    print(f"students: {n_students}, sections for 2026-SPRING: {n_sections}")
    if not args.keep_index:
        from advisor.rag.index import build_index
        print(f"bylaws index: {build_index(with_embeddings=args.embeddings)} chunks")
    print("Done. Start the app with:  streamlit run app.py")


if __name__ == "__main__":
    main()
