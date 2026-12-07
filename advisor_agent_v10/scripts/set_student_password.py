"""Set a student's password without storing plaintext.

Run from the project directory, for example:
  python scripts/set_student_password.py 20214002
The password is requested interactively and only its PBKDF2 hash is written.
"""
from __future__ import annotations

import getpass
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from advisor import auth, db  # noqa: E402


if len(sys.argv) != 2:
    raise SystemExit("Usage: python scripts/set_student_password.py STUDENT_NUMBER")

student_number = sys.argv[1].strip()
password = getpass.getpass("New password: ")
confirmation = getpass.getpass("Repeat new password: ")
if not password or password != confirmation:
    raise SystemExit("Passwords are empty or do not match.")

student = db.fetch_one(
    "SELECT id FROM students WHERE student_number = %(number)s",
    {"number": student_number},
)
if student is None:
    raise SystemExit(f"No student found with number {student_number}.")

with db.transaction() as cur:
    cur.execute(
        """
        UPDATE users
        SET password_hash = %(password_hash)s
        WHERE student_id = %(student_id)s AND role = 'student'
        """,
        {"password_hash": auth.make_password_hash(password), "student_id": student["id"]},
    )
    if cur.rowcount != 1:
        raise SystemExit("No student user account exists for this student number.")

print(f"Password updated for student {student_number}.")
