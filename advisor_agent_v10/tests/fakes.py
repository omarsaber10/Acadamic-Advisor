"""In-memory stand-ins so the business rules can be tested without PostgreSQL / psycopg."""
from __future__ import annotations

import copy
import sys
from contextlib import contextmanager
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


class MemoryTx:
    def __init__(self, data):
        self.d = data

    def get_registration(self, student_id, term, for_update=False):
        reg = self.d["registrations"].get((student_id, term))
        if reg is None:
            return None
        out = dict(reg)
        out["items"] = [dict(i) for i in self.d["items"].get(reg["id"], [])]
        return out

    def get_sections(self, ids, for_update=False):
        return {int(i): copy.deepcopy(self.d["sections"][int(i)]) for i in set(ids) if int(i) in self.d["sections"]}

    def save_registration(self, student_id, term, existing, items):
        key = (student_id, term)
        if existing is None:
            if key in self.d["registrations"]:
                raise RuntimeError('duplicate key value violates unique constraint "registrations_student_id_term_key"')
            self.d["seq"] += 1
            self.d["registrations"][key] = {"id": self.d["seq"], "student_id": student_id, "term": term, "status": "ACTIVE", "revision": 1}
        else:
            reg = self.d["registrations"][key]
            reg["status"] = "ACTIVE"
            reg["revision"] += 1
        rid = self.d["registrations"][key]["id"]
        self.d["items"][rid] = [{**i, "course_name": "", "section_code": self.d["sections"][i["section_id"]]["section_code"]} for i in items]
        return rid

    def clear_registration(self, reg_id):
        for reg in self.d["registrations"].values():
            if reg["id"] == reg_id:
                reg["status"] = "REMOVED"
                reg["revision"] += 1
        self.d["items"][reg_id] = []

    def adjust_seats(self, section_id, delta):
        s = self.d["sections"][section_id]
        n = s["enrolled_count"] + delta
        if n < 0 or n > s["capacity"]:
            raise RuntimeError('violates check constraint "course_sections_check"')
        s["enrolled_count"] = n

    def approved_exceptions(self, student_id, term):
        return [dict(e) for e in self.d["exceptions"].values()
                if e["student_id"] == student_id and e["term"] == term and e["status"] == "APPROVED" and not e.get("consumed_at")]

    def mark_exception_used(self, exception_id):
        for e in self.d["exceptions"].values():
            if e["id"] == exception_id:
                e["consumed_at"] = "now"

    # exception requests
    def insert_exception(self, rec):
        self.d["exc_seq"] += 1
        no = f"EX-{self.d['exc_seq']:06d}"
        row = {"id": self.d["exc_seq"], "request_no": no, "status": "DRAFT", "created_at": "now", "submitted_at": None,
               "decided_by": None, "decision_note": None, "decided_at": None, "consumed_at": None, **copy.deepcopy(rec)}
        row["course_codes"] = list(rec["course_codes"])
        self.d["exceptions"][no] = row
        return {"id": row["id"], "request_no": no, "status": "DRAFT", "created_at": "now"}

    def get_exception(self, request_no, for_update=False):
        e = self.d["exceptions"].get(request_no)
        return copy.deepcopy(e) if e else None

    def list_exceptions(self, student_id):
        return [copy.deepcopy(e) for e in sorted(self.d["exceptions"].values(), key=lambda x: -x["id"]) if e["student_id"] == student_id]

    def set_exception_status(self, request_no, status, **fields):
        e = self.d["exceptions"][request_no]
        e["status"] = status
        for k, v in fields.items():
            e[k] = "now" if v == "now" else v

    def is_admin(self, username):
        return username in self.d["admins"]

    def log(self, student_id, action, details):
        self.d["audit"].append((student_id, action, details))


class MemoryStore:
    def __init__(self, sections=None, admins=("advisor_admin",)):
        self.d = {"registrations": {}, "items": {}, "sections": copy.deepcopy(sections or {}), "exceptions": {},
                  "seq": 0, "exc_seq": 0, "audit": [], "admins": set(admins)}

    @contextmanager
    def transaction(self):
        snapshot = copy.deepcopy(self.d)
        try:
            yield MemoryTx(self.d)
        except Exception:
            self.d.clear()
            self.d.update(snapshot)  # rollback
            raise


def section(sid, code, term="2026-SPRING", sec="S1", cap=30, enrolled=0, status="OPEN", times=None):
    return {"section_id": sid, "term": term, "course_code": code, "section_code": sec, "capacity": cap, "enrolled_count": enrolled,
            "status": status, "instructor": "X", "course_name": code, "credit_hours": 3, "meeting_times": times or []}


def mt(day, start, end):
    return {"day": day, "start": start, "end": end, "meeting_type": "LECTURE"}


def make_facts_loader(eligible, conditional=(), blocked=(), limit=None, passed=(), in_progress=(), remaining=40, hours=3):
    """Return a facts-loader replacement for registration._load_facts."""
    limit = limit or {"min_hours": 12, "max_hours": 18, "max_courses": 6, "min_program_courses": None, "max_university_courses": 2}
    info = {}
    entries = {}
    for kind, rows in (("e", eligible), ("c", conditional), ("b", blocked)):
        for r in rows:
            code = r["code"]
            info[code] = {"name_en": code, "credit_hours": r.get("credit_hours", hours), "course_type": r.get("course_type", "PROGRAM")}
    def loader(student_id, term, tx, sections, held):
        from advisor.services import registration as R
        return {"term": term, "term_allowed": term in ("2026-SPRING", "2026-SUMMER"), "sections": sections, "held_section_ids": set(held),
                "student_status": "ACTIVE", "eligible": {r["code"]: r for r in eligible},
                "conditional": {r["code"]: r for r in conditional}, "blocked": {r["code"]: r for r in blocked},
                "limit": limit, "passed": set(passed), "in_progress": set(in_progress), "info": info,
                "remaining_after_current": remaining, "approved_exceptions": tx.approved_exceptions(student_id, term)}
    return loader
