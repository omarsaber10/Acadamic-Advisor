"""Tools 3 and 4: course search and course details (with prerequisites for the student's program)."""
from __future__ import annotations

from .. import db
from . import common, student


# ---------------------------------------------------------------------------------------------
# Tool 3 - find a course code from a name (English or Arabic) or a partial code
# ---------------------------------------------------------------------------------------------
def search_courses(student_id: int | None, query: str, limit: int = 8) -> dict:
    query = (query or "").strip()
    if not query:
        return {"error": "query is empty"}
    limit = max(1, min(int(limit), 20))
    code_like = common.normalize_code(query)
    pattern = "%" + "%".join(query.split()) + "%"
    prof = student.get_profile_row(student_id) if student_id else None
    rows = db.fetch_all(
        """
        SELECT c.code, c.name_en, c.name_ar, c.credit_hours, c.course_type, c.plan_semester,
               EXISTS (SELECT 1 FROM requirement_group_courses rgc
                       JOIN requirement_groups rg ON rg.id = rgc.group_id
                       WHERE rgc.course_code = c.code AND rg.program_id = %(pid)s) AS in_my_program
        FROM courses c
        WHERE c.is_active
          AND (c.code = %(code)s OR c.code LIKE %(code_prefix)s
               OR c.name_en ILIKE %(pat)s OR c.name_ar ILIKE %(pat)s)
        ORDER BY (c.code = %(code)s) DESC, in_my_program DESC, c.code
        LIMIT %(limit)s
        """,
        {
            "pid": prof["program_id"] if prof else -1,
            "code": code_like,
            "code_prefix": code_like + "%",
            "pat": pattern,
            "limit": limit,
        },
    )
    return {"count": len(rows), "courses": rows}


# ---------------------------------------------------------------------------------------------
# Tool 4 - details of one course for this student's program
# ---------------------------------------------------------------------------------------------
def get_course_details(student_id: int | None, course: str) -> dict:
    code = common.normalize_code(course)
    info = common.courses_by_code().get(code)
    if info is None:
        # maybe the user gave a name, not a code
        found = search_courses(student_id, course, limit=5)
        return {"error": f"No course with code '{code}'.", "did_you_mean": found.get("courses", [])}

    prof = student.get_profile_row(student_id) if student_id else None
    program_id = prof["program_id"] if prof else None

    prereq_rows = []
    unlocks = []
    groups = []
    if program_id is not None:
        pm = common.prereq_map(program_id)
        prereq_rows = pm.get(code, [])
        unlocks = sorted(c for c, ps in pm.items() if any(p["code"] == code for p in ps))
        groups = [g["name"] for g in common.program_groups(program_id) if code in g["courses"]]
    else:
        # no student context: show the prerequisites as listed in every program
        rows = db.fetch_all(
            """SELECT p.code AS program, pr.prereq_code AS code, pr.kind
               FROM prerequisites pr JOIN programs p ON p.id = pr.program_id
               WHERE pr.course_code = %(c)s ORDER BY p.code, pr.prereq_code""",
            {"c": code},
        )
        prereq_rows = rows

    names = common.courses_by_code({p["code"] for p in prereq_rows} | set(unlocks))
    passed = common.passed_codes(student_id) if student_id else set()
    in_prog = common.in_progress_codes(student_id) if student_id else set()

    def describe(p: dict) -> dict:
        out = {"code": p["code"], "name": names.get(p["code"], {}).get("name_en"), "kind": p["kind"]}
        if student_id:
            out["student_status"] = "passed" if p["code"] in passed else "in_progress" if p["code"] in in_prog else "not_passed"
        if "program" in p:
            out["program"] = p["program"]
        return out

    result = {
        "code": code,
        "name_en": info["name_en"],
        "name_ar": info["name_ar"],
        "credit_hours": info["credit_hours"],
        "course_type": info["course_type"],
        "plan_semester": info["plan_semester"],
        "offered_in": info["offered_in"],
        "min_completed_hours_required": info["min_completed_hours"],
        "prerequisite_note": info["prereq_note"],
        "description": info["description"],
        "is_active": info["is_active"],
        "prerequisites": [describe(p) for p in prereq_rows],
        "unlocks_courses": [{"code": c, "name": names.get(c, {}).get("name_en")} for c in unlocks],
        "requirement_groups": groups,
    }
    if student_id:
        result["student_status"] = "passed" if code in passed else "in_progress" if code in in_prog else "not_taken_or_failed"
    return result
