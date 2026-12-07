"""Tools 1, 2, 5: student profile, transcript, credit-hour limit."""
from __future__ import annotations

from .. import config, db, terms

VALID_STATUSES = {"COMPLETED", "IN_PROGRESS", "INCOMPLETE", "WITHDRAWN"}


# ---------------------------------------------------------------------------------------------
# Tool 1 - student profile
# ---------------------------------------------------------------------------------------------
def get_profile_row(student_id: int) -> dict | None:
    """Raw profile used by the other services (one row, or None)."""
    return db.fetch_one(
        """
        SELECT ss.student_id, ss.student_number, ss.full_name, ss.status,
               ss.cgpa, ss.last_term_gpa, ss.earned_hours, ss.in_progress_hours, ss.level,
               s.program_id, s.admission_term,
               p.code AS program_code, p.name_en AS program_name,
               p.total_hours_required, p.min_graduation_gpa,
               (SELECT l.name FROM study_levels l WHERE l.level = ss.level) AS level_name
        FROM student_summary ss
        JOIN students s ON s.id = ss.student_id
        JOIN programs p ON p.id = s.program_id
        WHERE ss.student_id = %(sid)s
        """,
        {"sid": student_id},
    )


def get_student_profile(student_id: int) -> dict:
    from . import audit  # local import: audit imports this module

    row = get_profile_row(student_id)
    if row is None:
        return {"error": f"No student with id {student_id}."}
    hs = audit.hours_summary(student_id, row)
    cgpa = row["cgpa"]
    return {
        "student_number": row["student_number"],
        "name": row["full_name"],
        "status": row["status"],
        "can_get_registration_advice": row["status"] == "ACTIVE",
        "program": {"code": row["program_code"], "name": row["program_name"]},
        "admission_term": row["admission_term"],
        "current_term": terms.current_term(),
        "current_term_label": terms.term_label(terms.current_term()),
        "next_term": terms.next_term(),
        "next_term_label": terms.term_label(terms.next_term()),
        "cumulative_gpa": cgpa,
        "last_main_term_gpa": row["last_term_gpa"],
        "academic_warning": cgpa is not None and cgpa < 2.0,
        "earned_hours": row["earned_hours"],
        "in_progress_hours": row["in_progress_hours"],
        "total_hours_required": row["total_hours_required"],
        "remaining_hours": hs["remaining"],
        "remaining_hours_after_current_term": hs["remaining_after_current"],
        "surplus_earned_hours": hs["surplus"],
        "level": row["level"],
        "level_name": row["level_name"],
        "min_graduation_gpa": row["min_graduation_gpa"],
        "next_term_credit_limit": get_credit_limit(student_id, terms.term_type(terms.next_term())),
    }


# ---------------------------------------------------------------------------------------------
# Tool 2 - transcript
# ---------------------------------------------------------------------------------------------
def get_transcript(student_id: int, term: str | None = None, status: str | None = None) -> dict:
    if status is not None:
        status = status.upper()
        if status not in VALID_STATUSES:
            return {"error": f"status must be one of {sorted(VALID_STATUSES)}"}
    rows = db.fetch_all(
        """
        SELECT e.term, e.course_code, c.name_en AS course_name, c.credit_hours,
               e.grade, e.status, g.points AS grade_points
        FROM enrollments e
        JOIN courses c ON c.code = e.course_code
        JOIN terms t   ON t.code = e.term
        LEFT JOIN grade_scale g ON g.letter = e.grade
        WHERE e.student_id = %(sid)s
          AND (%(term)s::text IS NULL OR e.term = %(term)s)
          AND (%(status)s::text IS NULL OR e.status = %(status)s)
        ORDER BY t.seq, e.course_code
        """,
        {"sid": student_id, "term": term.upper() if term else None, "status": status},
    )
    gpas = db.fetch_all(
        "SELECT term, term_gpa, term_hours FROM student_term_gpa WHERE student_id = %(sid)s",
        {"sid": student_id},
    )
    gpa_by_term = {g["term"]: g for g in gpas}
    by_term: dict[str, dict] = {}
    for r in rows:
        t = by_term.setdefault(
            r["term"],
            {"term": r["term"], "term_gpa": (gpa_by_term.get(r["term"]) or {}).get("term_gpa"), "courses": []},
        )
        t["courses"].append({k: r[k] for k in ("course_code", "course_name", "credit_hours", "grade", "status")})
    return {"count": len(rows), "terms": list(by_term.values())}


# ---------------------------------------------------------------------------------------------
# Academic status summary (kept separate from the broader profile response)
# ---------------------------------------------------------------------------------------------
def get_academic_status(student_id: int) -> dict:
    """Return a focused, database-grounded academic-status snapshot for the Profile Agent."""
    prof = get_student_profile(student_id)
    if "error" in prof:
        return prof
    from . import audit

    degree = audit.get_degree_audit(student_id)
    return {
        "student_number": prof["student_number"],
        "status": prof["status"],
        "can_get_registration_advice": prof["can_get_registration_advice"],
        "cumulative_gpa": prof["cumulative_gpa"],
        "last_main_term_gpa": prof["last_main_term_gpa"],
        "academic_warning": prof["academic_warning"],
        "earned_hours": prof["earned_hours"],
        "in_progress_hours": prof["in_progress_hours"],
        "remaining_hours": prof["remaining_hours"],
        "level": prof["level"],
        "level_name": prof["level_name"],
        "degree_audit": degree if "error" not in degree else None,
        "warnings": ([] if prof["status"] == "ACTIVE" else [
            f"Student status is {prof['status']}; registration/course-planning advice is disabled."
        ]),
    }


# ---------------------------------------------------------------------------------------------
# Tool 5 - credit-hour limit by GPA band (Table 5, Art. 40)
# ---------------------------------------------------------------------------------------------
def get_credit_limit(student_id: int, term_type: str | None = None) -> dict:
    """term_type: 'MAIN' or 'SUMMER' (default: type of the next main term)."""
    term_type = (term_type or "MAIN").upper()
    if term_type not in ("MAIN", "SUMMER"):
        return {"error": "term_type must be MAIN or SUMMER"}
    prof = get_profile_row(student_id)
    if prof is None:
        return {"error": f"No student with id {student_id}."}

    cgpa, last = prof["cgpa"], prof["last_term_gpa"]
    notes: list[str] = []
    if config.CREDIT_LIMIT_GPA_BASIS == "cumulative":
        gpa, basis = cgpa, "cumulative GPA"
    else:
        gpa, basis = (last, "last main-term GPA") if last is not None else (cgpa, "cumulative GPA")
    if gpa is None:
        gpa, basis = config.NEW_STUDENT_DEFAULT_GPA, "assumed GPA (new student, no grades yet)"
        notes.append("ASSUMPTION: the student has no GPA yet, so a default band was used. Confirm with the bylaws.")
    if cgpa is not None and cgpa < 2.0 and gpa >= 2.0:
        gpa, basis = cgpa, "cumulative GPA (academic warning, Art. 40)"
        notes.append("Cumulative GPA is below 2.00 (academic warning): only the minimum load is allowed.")

    band = db.fetch_one(
        """SELECT min_gpa, max_gpa, min_hours, max_hours, max_courses, min_program_courses, note
           FROM gpa_credit_limits
           WHERE term_type = %(tt)s AND min_gpa <= %(gpa)s AND %(gpa)s < max_gpa""",
        {"tt": term_type, "gpa": gpa},
    )
    if band is None:
        return {"error": f"No credit-limit band found for GPA {gpa}."}
    return {
        "term_type": term_type,
        "gpa_used": gpa,
        "gpa_basis": basis,
        "min_hours": band["min_hours"],
        "max_hours": band["max_hours"],
        "max_courses": band["max_courses"],
        "min_program_courses": band["min_program_courses"],
        "max_university_courses": (config.MAX_UNIVERSITY_COURSES_PER_MAIN_TERM if term_type == "MAIN"
                                    else config.MAX_UNIVERSITY_COURSES_PER_SUMMER),
        "band_note": band["note"],
        "notes": notes,
    }
