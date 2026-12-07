from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from advisor.auth import make_password_hash

path = Path(__file__).resolve().parents[1] / "seed_students.sql"
text = path.read_text()

# The user seed block contains 20 student accounts. The demo password is the
# student's number, but only its PBKDF2-SHA256 hash is written to the database.
def replace_student(match: re.Match[str]) -> str:
    number = match.group(1)
    return f"('{number}', 's{number}', '{make_password_hash(number, iterations=200_000)}'"

student_pattern = r"\('(\d{8})',\s*'s\d{8}',\s*'[^']+'"
text, count = re.subn(student_pattern, replace_student, text)
if count != 20:
    raise SystemExit(f"Expected 20 student login rows, updated {count}")

admin_hash = make_password_hash("advisor123", iterations=200_000)
admin_pattern = r"(VALUES \(NULL, 'advisor_admin', ')[^']+(')"
text, count_admin = re.subn(admin_pattern, rf"\g<1>{admin_hash}\g<2>", text)
if count_admin != 1:
    raise SystemExit(f"Expected one admin login row, updated {count_admin}")

path.write_text(text)
print("Updated demo login hashes: each student password equals their student number; admin=advisor123")
