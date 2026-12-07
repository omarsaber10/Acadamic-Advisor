"""Registration service - deliberately NOT an agent.

The student builds a registration in the Streamlit "Registration" page (drop-downs: term -> course group ->
course -> section) and presses a button; this module validates the final selection against the bylaws and writes it
in ONE database transaction.

Rules enforced on every write (create / update), re-checked inside the transaction after the section rows are locked:
  * at most ONE registration per student per term (UNIQUE (student_id, term) in the database + a check here);
    the student can edit it (update) or remove it, never create a second one;
  * student status must be ACTIVE; only the next main term and the following summer term are open for registration;
  * every course must be eligible: not passed, prerequisites passed (Art. 11-و; a prerequisite that is still
    IN PROGRESS gives a *conditional* registration when ALLOW_CONDITIONAL_REGISTRATION is on), earned-hours
    requirement, season / offering list, co-requisites registered together;
  * credit load from Table 5 / Art. 15: GPA-band minimum/maximum hours, maximum courses, minimum program courses,
    and maximum university courses (including the separate one-course summer cap);
  * exactly one section per course, belonging to the term and the course, OPEN and with a free seat;
  * no two chosen sections overlap in time;
  * an APPROVED credit-load exception (Art. 15-ج, one course only) may lift the minimum or maximum hours rule for
    the exact approved course plan; it never skips prerequisites, course-count rules, seats, or time-conflict checks.
Seat counters (course_sections.enrolled_count) are updated in the same transaction.
"""
from __future__ import annotations

from .. import terms
from . import common, planning, schedule, student
from .store import PgStore

PREREQ_PREFIXES = ("prerequisite ",)
EARNED_PREFIXES = ("needs ",)


def registration_terms() -> list[str]:
    """Return the next main term and the summer term that follows it.

    The current-term helper reports the active Fall/Spring term. We must advance from the
    *next main term* to reach its following summer; calling next_term twice from the current
    Fall term otherwise returns Spring twice.
    """
    next_main = terms.next_term(False)
    following = terms.next_term_code(next_main, include_summer=True)
    if terms.term_season(following) != "SUMMER":
        following = terms.next_term_code(following, include_summer=True)
    return list(dict.fromkeys([next_main, following]))


def _err(code: str, message: str, course: str | None = None) -> dict:
    return {"code": code, "message": message, "course": course}


def _classify_blocked(reason: str) -> str:
    if reason.startswith(PREREQ_PREFIXES):
        return "PREREQUISITE"
    if reason.startswith(EARNED_PREFIXES):
        return "EARNED_HOURS"
    return "NOT_OFFERED"


# ---------------------------------------------------------------------------------------------
# facts + pure rule check
# ---------------------------------------------------------------------------------------------
def _load_facts(student_id: int, term: str, tx, sections: dict, held_ids: set) -> dict:
    prof = student.get_profile_row(student_id)
    facts = {"term": term, "term_allowed": term in registration_terms(), "sections": sections,
             "held_section_ids": set(held_ids), "approved_exceptions": []}
    if prof is None:
        return {**facts, "error": f"No student with id {student_id}."}
    facts["student_status"] = prof["status"]
    if prof["status"] != "ACTIVE":
        return facts
    elig = planning.get_eligible_courses(student_id, term, include_blocked=True)
    if "error" in elig:
        return {**facts, "error": elig["error"]}
    facts["eligible"] = {c["code"]: c for c in elig["eligible"]}
    facts["conditional"] = {c["code"]: c for c in elig["conditional"]}
    facts["blocked"] = {c["code"]: c for c in elig.get("blocked", [])}
    facts["limit"] = elig["credit_limit"]
    facts["passed"] = common.passed_codes(student_id)
    facts["in_progress"] = common.in_progress_codes(student_id)
    facts["info"] = common.courses_by_code()
    facts["approved_exceptions"] = tx.approved_exceptions(student_id, term)
    return facts


def check_registration(facts: dict, selections: dict[str, int]) -> dict:
    """Pure rule check. `selections` maps course code -> section id (exactly one section per course)."""
    errors: list[dict] = []
    warnings: list[str] = []
    result = {"valid": False, "errors": errors, "warnings": warnings, "courses": [], "total_hours": 0,
              "course_count": 0, "credit_limit": None, "waived_exceptions": []}
    if facts.get("error"):
        errors.append(_err("STUDENT", facts["error"]))
        return result
    if facts.get("student_status") != "ACTIVE":
        errors.append(_err("STATUS", f"Student status is {facts.get('student_status')}; registration is not allowed."))
        return result
    term = facts["term"]
    if not facts["term_allowed"]:
        errors.append(_err("TERM_NOT_OPEN", f"{term} is not open for registration."))
        return result
    selections = {str(c).upper(): int(s) for c, s in (selections or {}).items()}
    if not selections:
        errors.append(_err("EMPTY", "Choose at least one course."))
        return result

    sections, held = facts["sections"], facts["held_section_ids"]
    pool = {**facts["eligible"], **facts["conditional"]}
    info = facts["info"]
    chosen_sections: list[dict] = []

    # --- sections: one per course, right term/course, open with a free seat ------------------
    taken_section_ids: dict[int, str] = {}
    for code, sid in selections.items():
        sec = sections.get(sid)
        if sec is None:
            errors.append(_err("NO_SECTION", f"Section {sid} does not exist.", code))
            continue
        if sec["term"] != term or sec["course_code"] != code:
            errors.append(_err("SECTION_MISMATCH", f"Section {sid} is not a {code} section of {term}.", code))
            continue
        if sid in taken_section_ids:
            errors.append(_err("DUPLICATE_SECTION", f"{code} and {taken_section_ids[sid]} point to the same section.", code))
        taken_section_ids[sid] = code
        if sid not in held:  # seats are only needed for sections the student does not already hold
            if sec["status"] != "OPEN":
                errors.append(_err("SECTION_CLOSED", f"{code} section {sec['section_code']} is {sec['status'].lower()}.", code))
            elif int(sec["enrolled_count"]) >= int(sec["capacity"]):
                errors.append(_err("SECTION_FULL", f"{code} section {sec['section_code']} is full.", code))
        chosen_sections.append(sec)

    # --- eligibility per course ------------------------------------------------------------------
    for code in selections:
        if code not in info:
            errors.append(_err("UNKNOWN_COURSE", f"{code} is not a known course.", code))
        elif code in facts["passed"]:
            errors.append(_err("ALREADY_PASSED", f"{code} is already passed.", code))
        elif code in facts["in_progress"]:
            errors.append(_err("ALREADY_IN_PROGRESS", f"{code} is being taken this term.", code))
        elif code in facts["blocked"]:
            for reason in facts["blocked"][code].get("blocked_because", ["not eligible this term"]):
                errors.append(_err(_classify_blocked(reason), f"{code}: {reason}.", code))
        elif code not in pool:
            errors.append(_err("NOT_ELIGIBLE", f"{code} is not part of this student's program requirements.", code))
        elif code in facts["conditional"]:
            from .. import config
            msg = f"{code} is conditional: it needs {', '.join(map(str, facts['conditional'][code]['only_if_passing_current_courses']))}."
            if config.ALLOW_CONDITIONAL_REGISTRATION:
                warnings.append(msg + " The registration is kept only if you pass it.")
            else:
                errors.append(_err("CONDITIONAL", msg, code))
        # co-requisites must be registered together (or already passed)
        for co in pool.get(code, {}).get("must_take_together_with", []):
            if co not in selections and co not in facts["passed"]:
                errors.append(_err("COREQUISITE", f"{code} must be taken together with {co}.", code))

    # --- credit load -----------------------------------------------------------------------------
    limit = facts["limit"]
    valid_codes = [c for c in selections if c in pool and c in info]
    hours = sum(int(info[c]["credit_hours"]) for c in valid_codes)
    n_courses = sum(1 for c in valid_codes if int(info[c]["credit_hours"]) > 0)
    n_university = sum(1 for c in valid_codes if info[c]["course_type"] == "UNIVERSITY")
    n_program = sum(1 for c in valid_codes if info[c]["course_type"] == "PROGRAM")
    result["credit_limit"] = {k: limit.get(k) for k in ("min_hours", "max_hours", "max_courses", "min_program_courses", "max_university_courses")}
    result["total_hours"], result["course_count"] = hours, n_courses

    if hours > limit["max_hours"]:
        waiver = None
        for exc in facts.get("approved_exceptions", []):
            course = (exc.get("params") or {}).get("override_course")
            if exc["exception_type"] == "CREDIT_LOAD_OVERRIDE" and course in selections and course in info \
                    and hours - int(info[course]["credit_hours"]) <= limit["max_hours"]:
                waiver = exc
                break
        if waiver:
            result["waived_exceptions"].append(waiver["id"])
            warnings.append(f"{hours} hours exceeds the {limit['max_hours']}-hour maximum; allowed by approved exception "
                            f"{waiver['request_no']} (one course only, Art. 15-ج).")
        else:
            errors.append(_err("MAX_HOURS", f"{hours} hours exceeds your {limit['max_hours']}-hour maximum (Table 5, Art. 15)."))
    if limit.get("max_courses") is not None and n_courses > limit["max_courses"]:
        errors.append(_err("MAX_COURSES", f"{n_courses} courses exceeds your {limit['max_courses']}-course maximum."))
    if limit.get("max_university_courses") is not None and n_university > limit["max_university_courses"]:
        errors.append(_err("MAX_UNIVERSITY", f"At most {limit['max_university_courses']} university-requirement courses are allowed in this term."))

    # Art. 15 minimum load is never reduced automatically for a student near graduation.
    # A one-course underload is possible only with an exact-plan, APPROVED Art. 15-ج request.
    if hours < limit["min_hours"]:
        selected_codes = sorted(selections)
        underload = next((exc for exc in facts.get("approved_exceptions", [])
                          if exc.get("exception_type") == "CREDIT_LOAD_OVERRIDE"
                          and (exc.get("params") or {}).get("load_direction") == "BELOW_MINIMUM"
                          and sorted(exc.get("course_codes") or []) == selected_codes
                          and int((exc.get("params") or {}).get("plan_hours", -1)) == hours
                          and int((exc.get("params") or {}).get("minimum_hours", -1)) == int(limit["min_hours"])), None)
        if underload:
            result["waived_exceptions"].append(underload["id"])
            warnings.append(f"{hours} hours is below the {limit['min_hours']}-hour minimum; allowed by approved one-course "
                            f"underload exception {underload['request_no']} (Art. 15-ج).")
        else:
            errors.append(_err("MIN_HOURS", f"{hours} hours is below the minimum load of {limit['min_hours']} hours (Art. 15). "
                               "Being near graduation does not waive the minimum automatically; an approved Art. 15-ج exception is required."))
    if limit.get("min_program_courses") is not None and n_program < limit["min_program_courses"]:
        errors.append(_err("MIN_PROGRAM_COURSES", f"At least {limit['min_program_courses']} program courses are required in this term; "
                           f"the selected registration has {n_program}."))

    # --- time conflicts --------------------------------------------------------------------------
    for i in range(len(chosen_sections)):
        for j in range(i + 1, len(chosen_sections)):
            a, b = chosen_sections[i], chosen_sections[j]
            for ma in a["meeting_times"]:
                for mb in b["meeting_times"]:
                    if schedule._overlap(ma, mb):
                        errors.append(_err("TIME_CONFLICT",
                                           f"{a['course_code']} ({a['section_code']}) overlaps {b['course_code']} ({b['section_code']}) "
                                           f"on {ma['day']} {ma['start']}-{ma['end']}.", a["course_code"]))

    result["courses"] = [{
        "code": c, "name": (info.get(c) or {}).get("name_en", ""), "credit_hours": int((info.get(c) or {}).get("credit_hours", 0)),
        "section_id": sid, "section_code": (sections.get(sid) or {}).get("section_code"),
        "meeting_times": (sections.get(sid) or {}).get("meeting_times", []),
        "conditional": c in facts["conditional"],
    } for c, sid in sorted(selections.items())]
    result["valid"] = not errors
    return result


# ---------------------------------------------------------------------------------------------
# reads
# ---------------------------------------------------------------------------------------------
def _courses_from_reg(reg: dict, sections: dict) -> list[dict]:
    return [{
        "code": it["course_code"], "name": it.get("course_name", ""), "credit_hours": int(it["credit_hours"]),
        "section_id": int(it["section_id"]), "section_code": it.get("section_code"),
        "meeting_times": (sections.get(int(it["section_id"])) or {}).get("meeting_times", []),
        "conditional": bool(it["conditional"]),
    } for it in reg["items"]]


def get_registration(student_id: int, term: str, store=None) -> dict | None:
    """The student's ACTIVE registration for the term, or None."""
    store = store or PgStore()
    with store.transaction() as tx:
        reg = tx.get_registration(student_id, term)
        if reg is None or reg["status"] != "ACTIVE":
            return None
        secs = tx.get_sections([it["section_id"] for it in reg["items"]])
        courses = _courses_from_reg(reg, secs)
    return {"term": term, "status": reg["status"], "revision": reg["revision"], "courses": courses,
            "total_hours": sum(c["credit_hours"] for c in courses)}


def get_registration_options(student_id: int, term: str) -> dict:
    """Everything the registration page needs: eligible courses with their sections, blocked courses with reasons."""
    elig = planning.get_eligible_courses(student_id, term, include_blocked=True)
    if "error" in elig:
        return elig
    by_course: dict[str, list[dict]] = {}
    for s in schedule._section_rows(term):
        by_course.setdefault(s["course_code"], []).append(s)
    courses = []
    for kind, rows in (("eligible", elig["eligible"]), ("conditional", elig["conditional"])):
        for c in rows:
            courses.append({**c, "conditional": kind == "conditional", "sections": by_course.get(c["code"], [])})
    return {"term": elig["term"], "term_label": elig["term_label"], "credit_limit": elig["credit_limit"],
            "courses": courses, "blocked": elig.get("blocked", []), "notes": elig.get("notes", [])}


def validate_registration(student_id: int, term: str, selections: dict[str, int], store=None, facts_loader=None) -> dict:
    """Read-only preview of the rule check (what the Save button will enforce)."""
    store = store or PgStore()
    selections = {str(c).upper(): int(s) for c, s in (selections or {}).items()}
    with store.transaction() as tx:
        existing = tx.get_registration(student_id, term)
        held = {int(it["section_id"]) for it in existing["items"]} if existing and existing["status"] == "ACTIVE" else set()
        secs = tx.get_sections(list(held | set(selections.values())))
        facts = (facts_loader or _load_facts)(student_id, term, tx, secs, held)
        return check_registration(facts, selections)


# ---------------------------------------------------------------------------------------------
# writes (create / update / remove) - one transaction each
# ---------------------------------------------------------------------------------------------
def _fail(code: str, message: str, **extra) -> dict:
    return {"ok": False, "errors": [_err(code, message)], "warnings": [], **extra}


def _commit(student_id: int, term: str, selections: dict[str, int] | None, mode: str, store=None, facts_loader=None) -> dict:
    store = store or PgStore()
    selections = {str(c).upper(): int(s) for c, s in (selections or {}).items()}
    try:
        with store.transaction() as tx:
            existing = tx.get_registration(student_id, term, for_update=True)  # row lock for this student+term
            active = existing is not None and existing["status"] == "ACTIVE"
            if mode == "create" and active:
                return _fail("ONE_REGISTRATION_PER_TERM",
                             f"You already have a registration for {term}. Edit it or remove it instead of creating another.")
            if mode in ("update", "remove") and not active:
                return _fail("NO_REGISTRATION", f"You have no registration for {term}.")
            old_ids = {int(it["section_id"]) for it in existing["items"]} if active else set()

            if mode == "remove":
                secs = tx.get_sections(list(old_ids), for_update=True)
                for sid in sorted(old_ids):
                    if sid in secs:
                        tx.adjust_seats(sid, -1)
                tx.clear_registration(existing["id"])
                tx.log(student_id, "REGISTRATION_REMOVED", {"term": term, "section_ids": sorted(old_ids)})
                return {"ok": True, "action": "removed", "term": term, "errors": [], "warnings": []}

            new_ids = set(selections.values())
            secs = tx.get_sections(list(old_ids | new_ids), for_update=True)  # locks in ascending id order
            facts = (facts_loader or _load_facts)(student_id, term, tx, secs, old_ids)
            check = check_registration(facts, selections)
            if not check["valid"]:
                return {"ok": False, **check}
            for sid in sorted(old_ids - new_ids):
                tx.adjust_seats(sid, -1)
            for sid in sorted(new_ids - old_ids):
                tx.adjust_seats(sid, +1)
            waived = list(check["waived_exceptions"])
            items = [{"course_code": c["code"], "section_id": c["section_id"], "credit_hours": c["credit_hours"],
                      "conditional": c["conditional"], "exception_id": waived[0] if waived else None}
                     for c in check["courses"]]
            reg_id = tx.save_registration(student_id, term, existing, items)
            for exc_id in waived:
                tx.mark_exception_used(exc_id)
            tx.log(student_id, "REGISTRATION_CREATED" if mode == "create" else "REGISTRATION_UPDATED",
                   {"term": term, "registration_id": reg_id, "section_ids": sorted(new_ids), "total_hours": check["total_hours"],
                    "waived_exceptions": waived})
            return {"ok": True, "action": "created" if mode == "create" else "updated", "term": term, **check}
    except Exception as exc:  # unique violation from a concurrent insert, or a seat CHECK violation
        text = str(exc)
        if "registrations_student_id_term_key" in text:
            return _fail("ONE_REGISTRATION_PER_TERM", f"A registration for {term} already exists.")
        if "course_sections_check" in text or "enrolled_count" in text:
            return _fail("SECTION_FULL", "A section filled up while you were saving. Please review your choices.")
        raise


def create_registration(student_id: int, term: str, selections: dict[str, int], store=None, facts_loader=None) -> dict:
    return _commit(student_id, term, selections, "create", store, facts_loader)


def update_registration(student_id: int, term: str, selections: dict[str, int], store=None, facts_loader=None) -> dict:
    return _commit(student_id, term, selections, "update", store, facts_loader)


def remove_registration(student_id: int, term: str, store=None) -> dict:
    return _commit(student_id, term, None, "remove", store)
