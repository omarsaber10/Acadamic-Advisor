"""Authentication helpers for the Streamlit demo.

Passwords are never compared or stored as plaintext. The seed format is compatible
with Django-style PBKDF2-SHA256 hashes:
pbkdf2_sha256$iterations$base64_salt$base64_digest
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets

from . import db


PBKDF2_ALGORITHM = "pbkdf2_sha256"
DEFAULT_ITERATIONS = 300_000


def make_password_hash(password: str, iterations: int = DEFAULT_ITERATIONS) -> str:
    if not password:
        raise ValueError("Password cannot be empty")
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return "$".join(
        (
            PBKDF2_ALGORITHM,
            str(iterations),
            base64.b64encode(salt).decode("ascii"),
            base64.b64encode(digest).decode("ascii"),
        )
    )


def verify_password(password: str, encoded: str) -> bool:
    try:
        algorithm, iterations_text, salt_text, digest_text = encoded.split("$", 3)
        if algorithm != PBKDF2_ALGORITHM:
            return False
        iterations = int(iterations_text)
        salt = base64.b64decode(salt_text.encode("ascii"), validate=True)
        expected = base64.b64decode(digest_text.encode("ascii"), validate=True)
        actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError):
        return False


def authenticate(identifier: str, password: str) -> dict | None:
    """Authenticate by student number or admin username."""
    identifier = (identifier or "").strip()
    if not identifier or not password:
        return None
    row = db.fetch_one(
        """
        SELECT u.id AS user_id, u.username, u.password_hash, u.role, u.student_id,
               s.student_number, s.full_name, s.status,
               p.code AS program
        FROM users u
        LEFT JOIN students s ON s.id = u.student_id
        LEFT JOIN programs p ON p.id = s.program_id
        WHERE s.student_number = %(identifier)s OR u.username = %(identifier)s
        LIMIT 1
        """,
        {"identifier": identifier},
    )
    if row is None or not verify_password(password, row["password_hash"]):
        return None
    return _safe_user(row)


def _safe_user(row: dict) -> dict:
    return {
        "user_id": row["user_id"],
        "username": row["username"],
        "role": row["role"],
        "student_id": row["student_id"],
        "student_number": row.get("student_number"),
        "full_name": row.get("full_name"),
        "status": row.get("status"),
        "program": row.get("program"),
    }
