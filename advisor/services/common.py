"""Shared queries used by several services."""
from __future__ import annotations

import re

from .. import db


def normalize_code(text: str) -> str:
    """'elc 141' -> 'ELC141'."""
    return re.sub(r"[\s\-_]+", "", text or "").upper()


def passed_codes(student_id: int) -> set[str]:
    rows = db.fetch_all(
        """SELECT DISTINCT e.course_code FROM enrollments e
           JOIN grade_scale g ON g.letter = e.grade
           WHERE e.student_id = %(sid)s AND e.status = 'COMPLETED' AND g.is_passing""",
        {"sid": student_id},
    )
    return {r["course_code"] for r in rows}


def in_progress_codes(student_id: int) -> set[str]:
    rows = db.fetch_all(
        "SELECT DISTINCT course_code FROM enrollments WHERE student_id = %(sid)s AND status = 'IN_PROGRESS'",
        {"sid": student_id},
    )
    return {r["course_code"] for r in rows}


def failed_codes(student_id: int, passed: set[str]) -> set[str]:
    """Courses with a counted failing grade (F, BF, WF, DS, DN) that are not passed yet."""
    rows = db.fetch_all(
        """SELECT DISTINCT e.course_code FROM enrollments e
           JOIN grade_scale g ON g.letter = e.grade
           WHERE e.student_id = %(sid)s AND e.status = 'COMPLETED'
             AND NOT g.is_passing AND g.counts_in_gpa""",
        {"sid": student_id},
    )
    return {r["course_code"] for r in rows} - passed


def courses_by_code(codes: set[str] | None = None) -> dict[str, dict]:
    rows = db.fetch_all(
        """SELECT code, name_en, name_ar, credit_hours, course_type, plan_semester,
                  min_completed_hours, offered_in, prereq_note, description, is_active
           FROM courses"""
    )
    out = {r["code"]: r for r in rows}
    if codes is not None:
        out = {c: v for c, v in out.items() if c in codes}
    return out


def prereq_map(program_id: int) -> dict[str, list[dict]]:
    rows = db.fetch_all(
        "SELECT course_code, prereq_code, kind FROM prerequisites WHERE program_id = %(pid)s",
        {"pid": program_id},
    )
    out: dict[str, list[dict]] = {}
    for r in rows:
        out.setdefault(r["course_code"], []).append({"code": r["prereq_code"], "kind": r["kind"]})
    return out


def program_groups(program_id: int) -> list[dict]:
    """Requirement groups of a program with their course codes.
    required = number of courses to finish (None in the table = all of them)."""
    groups = db.fetch_all(
        """SELECT id, name, block, courses_to_complete FROM requirement_groups
           WHERE program_id = %(pid)s ORDER BY id""",
        {"pid": program_id},
    )
    links = db.fetch_all(
        """SELECT rgc.group_id, rgc.course_code FROM requirement_group_courses rgc
           JOIN requirement_groups rg ON rg.id = rgc.group_id
           WHERE rg.program_id = %(pid)s ORDER BY rgc.course_code""",
        {"pid": program_id},
    )
    members: dict[int, list[str]] = {}
    for l in links:
        members.setdefault(l["group_id"], []).append(l["course_code"])
    out = []
    for g in groups:
        codes = members.get(g["id"], [])
        out.append(
            {
                "id": g["id"],
                "name": g["name"],
                "block": g["block"],
                "courses": codes,
                "required": g["courses_to_complete"] if g["courses_to_complete"] else len(codes),
                "is_choice": g["courses_to_complete"] is not None and g["courses_to_complete"] < len(codes),
            }
        )
    return out
