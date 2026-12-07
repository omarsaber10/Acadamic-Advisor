"""Persistence for the write paths (registrations, exception requests, audit log).

Services talk to a `Store`; `PgStore` is the real PostgreSQL implementation.  The tests use an in-memory store
with the same method names, so the business rules can be tested without a database.

All writes happen inside ONE transaction: the registration row and the affected section rows are locked
(SELECT ... FOR UPDATE, always in ascending id order) before anything is changed, so two requests cannot both
take the last seat, and a student cannot end up with two registration rows for a term.
"""
from __future__ import annotations

import json
from contextlib import contextmanager

from .. import db


class PgTx:
    def __init__(self, cur):
        self.cur = cur

    # ---- helpers ---------------------------------------------------------------------------
    def _all(self, sql: str, params: dict | None = None) -> list[dict]:
        self.cur.execute(sql, params or {})
        rows = self.cur.fetchall()
        out = []
        for r in rows:
            out.append({k: (float(v) if v.__class__.__name__ == "Decimal" else v) for k, v in r.items()})
        return out

    def _one(self, sql: str, params: dict | None = None) -> dict | None:
        rows = self._all(sql, params)
        return rows[0] if rows else None

    # ---- registrations ---------------------------------------------------------------------
    def get_registration(self, student_id: int, term: str, for_update: bool = False) -> dict | None:
        reg = self._one(
            "SELECT id, student_id, term, status, revision FROM registrations "
            "WHERE student_id = %(sid)s AND term = %(term)s" + (" FOR UPDATE" if for_update else ""),
            {"sid": student_id, "term": term},
        )
        if reg is None:
            return None
        reg["items"] = self._all(
            """SELECT ri.course_code, ri.section_id, ri.credit_hours, ri.conditional, ri.exception_id,
                      c.name_en AS course_name, s.section_code
               FROM registration_items ri
               JOIN courses c ON c.code = ri.course_code
               JOIN course_sections s ON s.id = ri.section_id
               WHERE ri.registration_id = %(rid)s ORDER BY ri.course_code""",
            {"rid": reg["id"]},
        )
        return reg

    def get_sections(self, section_ids: list[int], for_update: bool = False) -> dict[int, dict]:
        ids = sorted({int(i) for i in section_ids})
        if not ids:
            return {}
        rows = self._all(
            """SELECT s.id AS section_id, s.term, s.course_code, s.section_code, s.capacity, s.enrolled_count,
                      s.status, s.instructor, c.name_en AS course_name, c.credit_hours
               FROM course_sections s JOIN courses c ON c.code = s.course_code
               WHERE s.id = ANY(%(ids)s) ORDER BY s.id""" + (" FOR UPDATE OF s" if for_update else ""),
            {"ids": ids},
        )
        out = {int(r["section_id"]): {**r, "meeting_times": []} for r in rows}
        for m in self._all(
            """SELECT section_id, day_of_week, start_time, end_time, meeting_type
               FROM section_meeting_times WHERE section_id = ANY(%(ids)s) ORDER BY section_id, day_of_week, start_time""",
            {"ids": ids},
        ):
            if int(m["section_id"]) in out:
                out[int(m["section_id"])]["meeting_times"].append({
                    "day": m["day_of_week"], "start": str(m["start_time"])[:5], "end": str(m["end_time"])[:5],
                    "meeting_type": m["meeting_type"]})
        return out

    def save_registration(self, student_id: int, term: str, existing: dict | None, items: list[dict]) -> int:
        """Create the term's registration (or re-activate/replace the existing one) and set its items."""
        if existing is None:
            row = self._one(
                "INSERT INTO registrations (student_id, term) VALUES (%(sid)s, %(term)s) RETURNING id",
                {"sid": student_id, "term": term})
            reg_id = int(row["id"])
        else:
            reg_id = int(existing["id"])
            self.cur.execute(
                "UPDATE registrations SET status = 'ACTIVE', revision = revision + 1, updated_at = now() WHERE id = %(id)s",
                {"id": reg_id})
            self.cur.execute("DELETE FROM registration_items WHERE registration_id = %(id)s", {"id": reg_id})
        for it in items:
            self.cur.execute(
                """INSERT INTO registration_items (registration_id, course_code, section_id, credit_hours, conditional, exception_id)
                   VALUES (%(rid)s, %(code)s, %(sec)s, %(h)s, %(cond)s, %(exc)s)""",
                {"rid": reg_id, "code": it["course_code"], "sec": it["section_id"], "h": it["credit_hours"],
                 "cond": bool(it.get("conditional")), "exc": it.get("exception_id")})
        return reg_id

    def clear_registration(self, reg_id: int) -> None:
        self.cur.execute("DELETE FROM registration_items WHERE registration_id = %(id)s", {"id": reg_id})
        self.cur.execute(
            "UPDATE registrations SET status = 'REMOVED', revision = revision + 1, updated_at = now() WHERE id = %(id)s",
            {"id": reg_id})

    def adjust_seats(self, section_id: int, delta: int) -> None:
        # the CHECK (enrolled_count <= capacity AND >= 0) on course_sections is the last line of defence
        self.cur.execute(
            "UPDATE course_sections SET enrolled_count = enrolled_count + %(d)s WHERE id = %(id)s",
            {"d": delta, "id": section_id})

    # ---- exception requests ----------------------------------------------------------------
    def approved_exceptions(self, student_id: int, term: str) -> list[dict]:
        return self._all(
            """SELECT id, request_no, exception_type, course_codes, params FROM exception_requests
               WHERE student_id = %(sid)s AND term = %(term)s AND status = 'APPROVED' AND consumed_at IS NULL
               ORDER BY id""",
            {"sid": student_id, "term": term})

    def mark_exception_used(self, exception_id: int) -> None:
        self.cur.execute("UPDATE exception_requests SET consumed_at = now() WHERE id = %(id)s", {"id": exception_id})

    def insert_exception(self, rec: dict) -> dict:
        return self._one(
            """INSERT INTO exception_requests (student_id, term, exception_type, course_codes, justification, params,
                                               policy_refs, approver_role, status)
               VALUES (%(sid)s, %(term)s, %(type)s, %(codes)s, %(just)s, %(params)s::jsonb, %(refs)s::jsonb, %(role)s, 'DRAFT')
               RETURNING id, request_no, status, created_at""",
            {"sid": rec["student_id"], "term": rec["term"], "type": rec["exception_type"],
             "codes": list(rec["course_codes"]), "just": rec["justification"],
             "params": json.dumps(rec.get("params") or {}, ensure_ascii=False),
             "refs": json.dumps(rec.get("policy_refs") or [], ensure_ascii=False, default=str),
             "role": rec.get("approver_role")})

    def get_exception(self, request_no: str, for_update: bool = False) -> dict | None:
        return self._one(
            """SELECT id, request_no, student_id, term, exception_type, course_codes, justification, params, policy_refs,
                      approver_role, status, created_at, submitted_at, decided_by, decision_note, decided_at, consumed_at
               FROM exception_requests WHERE request_no = %(no)s""" + (" FOR UPDATE" if for_update else ""),
            {"no": request_no})

    def list_exceptions(self, student_id: int) -> list[dict]:
        return self._all(
            """SELECT id, request_no, student_id, term, exception_type, course_codes, justification, params, policy_refs,
                      approver_role, status, created_at, submitted_at, decided_by, decision_note, decided_at, consumed_at
               FROM exception_requests WHERE student_id = %(sid)s ORDER BY id DESC""",
            {"sid": student_id})

    def set_exception_status(self, request_no: str, status: str, **fields) -> None:
        sets = ["status = %(status)s"]
        params = {"no": request_no, "status": status}
        for key in ("submitted_at", "decided_by", "decision_note", "decided_at"):
            if key in fields:
                if fields[key] == "now":
                    sets.append(f"{key} = now()")
                else:
                    sets.append(f"{key} = %({key})s")
                    params[key] = fields[key]
        self.cur.execute(f"UPDATE exception_requests SET {', '.join(sets)} WHERE request_no = %(no)s", params)

    def is_admin(self, username: str) -> bool:
        row = self._one("SELECT 1 AS ok FROM users WHERE username = %(u)s AND role = 'admin'", {"u": username})
        return row is not None

    # ---- audit -----------------------------------------------------------------------------
    def log(self, student_id: int | None, action: str, details: dict) -> None:
        self.cur.execute(
            "INSERT INTO audit_logs (student_id, action, details) VALUES (%(sid)s, %(a)s, %(d)s::jsonb)",
            {"sid": student_id, "a": action, "d": json.dumps(details, ensure_ascii=False, default=str)})


class PgStore:
    @contextmanager
    def transaction(self):
        with db.transaction() as cur:
            yield PgTx(cur)
