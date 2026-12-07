"""Configure the local PostgreSQL URL using the same direct connection style as psycopg."""
from __future__ import annotations

from getpass import getpass
from pathlib import Path
from urllib.parse import quote

import psycopg
from psycopg.conninfo import conninfo_to_dict
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
ENV_FILE = ROOT / ".env"
EXAMPLE_FILE = ROOT / ".env.example"
DEFAULT_HOST = "localhost"
DEFAULT_PORT = 5432
DEFAULT_USER = "postgres"
MAINTENANCE_DATABASE = "postgres"


def _read_current_url() -> str | None:
    if not ENV_FILE.exists():
        return None
    return dotenv_values(ENV_FILE).get("DATABASE_URL")


def _connection_parameters(database_url: str | None = None, password: str | None = None) -> dict:
    """Build psycopg keyword arguments; avoid rewriting a URL with make_conninfo."""
    if database_url:
        parsed = conninfo_to_dict(database_url)
        return {
            "host": parsed.get("host") or DEFAULT_HOST,
            "port": int(parsed.get("port") or DEFAULT_PORT),
            "dbname": MAINTENANCE_DATABASE,
            "user": parsed.get("user") or DEFAULT_USER,
            "password": parsed.get("password") or "",
            "connect_timeout": 5,
        }
    return {
        "host": DEFAULT_HOST,
        "port": DEFAULT_PORT,
        "dbname": MAINTENANCE_DATABASE,
        "user": DEFAULT_USER,
        "password": password or "",
        "connect_timeout": 5,
    }


def _test_connection(database_url: str | None = None, password: str | None = None) -> tuple[bool, str]:
    """Verify the login against the built-in postgres database, not the project DB."""
    params = _connection_parameters(database_url, password)
    try:
        with psycopg.connect(**params):
            return True, ""
    except Exception as exc:  # noqa: BLE001 - report the real safe driver/server error
        message = str(exc).strip() or repr(exc)
        secret = params.get("password") or ""
        if secret:
            message = message.replace(secret, "[hidden]")
        lowered = message.lower()
        if "password authentication failed" in lowered:
            return False, "PostgreSQL rejected the password for role 'postgres'. The password accepted by psql should normally work; confirm the same server, host, and port are being used."
        if "role \"postgres\" does not exist" in lowered or "role 'postgres' does not exist" in lowered:
            return False, "The server is reachable, but it has no PostgreSQL role named 'postgres'."
        if "connection refused" in lowered or "could not connect" in lowered:
            return False, f"Could not connect to PostgreSQL at {params['host']}:{params['port']}. {message}"
        if "no password supplied" in lowered:
            return False, "No PostgreSQL password was supplied."
        return False, f"{type(exc).__name__}: {message}"


def _save_url(password: str, host: str = DEFAULT_HOST, port: int = DEFAULT_PORT, user: str = DEFAULT_USER) -> None:
    if ENV_FILE.exists():
        lines = ENV_FILE.read_text(encoding="utf-8-sig").splitlines()
    elif EXAMPLE_FILE.exists():
        lines = EXAMPLE_FILE.read_text(encoding="utf-8-sig").splitlines()
    else:
        lines = []

    database_url = (
        f"postgresql://{quote(user, safe='')}:{quote(password, safe='')}"
        f"@{host}:{port}/advisor"
    )
    lines = [line for line in lines if line.partition("=")[0].strip() != "DATABASE_URL"]
    lines.insert(0, f"DATABASE_URL={database_url}")
    ENV_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    current_url = _read_current_url()
    if current_url:
        ok, reason = _test_connection(database_url=current_url)
        if ok:
            print("Database credentials in .env are valid.")
            return 0
        print(f"The DATABASE_URL in .env could not be verified: {reason}")
    else:
        print("No DATABASE_URL was found in .env.")

    print("\nEnter the password for your local PostgreSQL user 'postgres'.")
    print("The password is hidden and will be saved only after the Python connection succeeds.")
    for attempt in range(1, 4):
        password = getpass("PostgreSQL password (press Enter to cancel): ")
        if not password:
            print("Database setup cancelled. No password was saved.")
            return 1

        ok, reason = _test_connection(password=password)
        if ok:
            _save_url(password)
            print("Python successfully connected to PostgreSQL. DATABASE_URL saved to .env.")
            return 0

        print(f"Python PostgreSQL connection failed: {reason}")
        if attempt < 3:
            print(f"Please try again ({attempt}/3).")

    print("Could not verify the PostgreSQL connection. No new credentials were saved.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
