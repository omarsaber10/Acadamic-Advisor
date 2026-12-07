"""Deterministic academic-rule checks for the Academic Rules Agent."""
from __future__ import annotations

from .. import db, terms
from . import catalog, common, student


def resolve_course_code(student_id: int, course: str) -> tuple[str | None, dict | None]:
    """Resolve a course code or name. Ambiguous names are never silently guessed."""
    query = (course or "").strip()
    if not query:
        return None, {"error": "course is required"}
    code = common.normalize_code(query)
    info = common.courses_by_code()
    if code in info:
        return code, None
    found = catalog.search_courses(student_id, query, limit=10).get("courses", [])
    if len(found) == 1:
        return found[0]["code"], None
    if len(found) > 1:
        exact_program = [c for c in found if c.get("in_my_program")]
        if len(exact_program) == 1:
            return exact_program[0]["code"], None
        return None, {"error": f"More than one course matches '{query}'. Specify its course code.",
                      "matches": [{"code": c["code"], "name": c["name_en"]} for c in found]}
    return None, {"error": f"No course matched '{query}'."}


def check_prerequisites(student_id: int, course: str, term: str | None = None) -> dict:
    """Check prerequisites, earned-hour threshold, current-term dependency, and term offering."""
    prof = student.get_profile_row(student_id)
    if prof is None:
        return {"error": f"No student with id {student_id}."}
    if prof["status"] != "ACTIVE":
        return {
            "error": f"Student status is {prof['status']}; prerequisite and course-planning advice is disabled.",
            "student_status": prof["status"], "eligible_now": False,
            "reasons_not_eligible": [f"Student status is {prof['status']}; ask the academic office for guidance."],
        }
    code, err = resolve_course_code(student_id, course)
    if err:
        return err

    term_code = terms.resolve_term(term)
    season = terms.term_season(term_code)
    info = common.courses_by_code()
    course_info = info[code]
    if not course_info.get("is_active", True):
        return {"course_code": code, "course_name": course_info["name_en"], "term": term_code,
                "student_status": prof["status"], "eligible_now": False, "conditional": False,
                "prerequisites": [], "missing_prerequisites": [], "conditional_requirements": [],
                "corequisites_to_take_together": [], "reasons_not_eligible": ["Course is inactive in the catalog."],
                "notes": ["This is an advisory validation result, not an official registration."]}
    prereq_map = common.prereq_map(prof["program_id"])
    prereqs = prereq_map.get(code, [])
    passed = common.passed_codes(student_id)
    in_progress = common.in_progress_codes(student_id) - passed
    is_future = term_code != terms.current_term()
    checked_prerequisites = []
    missing = []
    conditional = []
    corequisites = []
    reasons = []

    for prereq in prereqs:
        pc = prereq["code"]
        kind = prereq["kind"]
        if pc in passed:
            state = "passed"
        elif kind == "CO":
            state = "may_be_taken_together"
            corequisites.append(pc)
        elif pc in in_progress and is_future:
            state = "conditional_on_current_course_passing"
            conditional.append(pc)
        elif pc in in_progress:
            state = "in_progress_not_yet_passed"
            missing.append(pc)
        else:
            state = "not_passed"
            missing.append(pc)
        checked_prerequisites.append({"code": pc, "kind": kind, "status": state})

    if missing:
        reasons.append("Missing passed prerequisite(s): " + ", ".join(sorted(set(missing))))
    min_hours = int(course_info["min_completed_hours"] or 0)
    if int(prof["earned_hours"] or 0) < min_hours:
        if is_future and int(prof["earned_hours"] or 0) + int(prof["in_progress_hours"] or 0) >= min_hours:
            conditional.append(f"{min_hours} earned hours after current courses pass")
        else:
            reasons.append(f"Requires {min_hours} earned credit hours; student has {prof['earned_hours']}")

    if course_info["course_type"] == "TRAINING" and season != "SUMMER":
        reasons.append("Field training is only recommended in summer (bylaw rule in current project).")
    offered = {r["course_code"] for r in db.fetch_all(
        "SELECT course_code FROM course_offerings WHERE term = %(term)s", {"term": term_code}
    )}
    if offered:
        if code not in offered:
            reasons.append(f"Course is not listed as offered in {term_code}.")
        offering_source = "course_offerings table"
    else:
        if season in ("FALL", "SPRING") and course_info["offered_in"] not in ("ANY", season):
            reasons.append(f"Catalog says this course is normally offered in {course_info['offered_in']}.")
        offering_source = "catalog season rule (no term-specific offerings were seeded)"

    if code in passed:
        reasons.append("Student has already passed this course.")
    if course_info["course_type"] == "TRAINING" and season != "SUMMER":
        eligible = False
    else:
        eligible = not reasons and not conditional
    if conditional and not reasons:
        eligible = False

    return {
        "course_code": code,
        "course_name": course_info["name_en"],
        "term": term_code,
        "student_status": prof["status"],
        "eligible_now": eligible,
        "conditional": bool(conditional) and not reasons,
        "prerequisites": checked_prerequisites,
        "missing_prerequisites": sorted(set(missing)),
        "conditional_requirements": sorted(set(conditional)),
        "corequisites_to_take_together": sorted(set(corequisites)),
        "earned_hours": prof["earned_hours"],
        "minimum_earned_hours_required": min_hours,
        "offering_source": offering_source,
        "reasons_not_eligible": reasons,
        "notes": ["This is an advisory validation result, not an official registration."],
    }
