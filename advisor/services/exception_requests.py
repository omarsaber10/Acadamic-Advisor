"""Exception & Approval service (the tools behind the Exception & Approval Agent).

Workflow (guide section 4.6):
  1. the Academic Rules agent searches the bylaws for an exception path (done in the graph with search_bylaws);
  2. `check_exception_rules` decides, from the bylaw-derived table below plus the student's data, whether a path
     exists and whether this student qualifies - the system NEVER grants an exception itself;
  3. `create_draft` stores a DRAFT the student can read (what will be sent, to whom, which article);
  4. only after the student confirms does `submit_request` move it to PENDING for the human authority;
  5. `get_status` tracks it; `decide_request` is the human reviewer's action and is NOT an agent tool.
An APPROVED request never bypasses the final registration validation (see registration.check_registration).

Only paths that exist in the supplied bylaws are listed as allowed.  Two common requests are listed with
allowed = False on purpose (prerequisite waiver, seat-capacity override): the bylaws give no path, so the agent
must refuse to draft or submit them.
"""
from __future__ import annotations

from .. import approval, db, terms
from . import audit, common, planning, student
from .store import PgStore

WITHDRAWAL_MIN_HOURS = {"MAIN": 14, "SUMMER": 5}          # Art. 20-ب
OTHER_UNIVERSITY_MIN_EARNED = 72                          # Art. 18-ش
OTHER_UNIVERSITY_REASONS = {
    "NO_INSTRUCTOR": "no faculty member is available to teach the course",
    "SENIOR_NEEDS_GRADUATION": "senior-level student who needs the course to graduate and no instructor is available",
    "BELOW_MINIMUM_ENROLLMENT": "fewer than the minimum 10 students are enrolled in the course",
}

EXCEPTION_TYPES: dict[str, dict] = {
    "CREDIT_LOAD_OVERRIDE": {
        "title": "Adjust the minimum or maximum credit load by ONE course", "allowed": True, "bylaw_ref": "Art. 15-ج (مادة 15 بند ج)",
        "approver": "College Council (after academic-advisor review)",
        "documents": ["Written justification", "Academic advisor's signed load form"],
        "policy_query": "يجوز لمجلس الكلية الترخيص بتجاوز الحد الأدنى والحد الأقصى لعدد الساعات المسجلة بمقرر واحد فقط",
    },
    "LATE_REGISTRATION": {
        "title": "Late registration", "allowed": True, "bylaw_ref": "Art. 16 item 4 and Table 6",
        "approver": "Academic advisor (up to one week late, fee applies) or College Council (second week, compelling reasons)",
        "documents": ["Written justification (compelling reasons for the second week)"],
        "policy_query": "التسجيل المتأخر موافقة مجلس الكلية أسباب قهرية المرشد الأكاديمي",
    },
    "COURSE_OPENING_BELOW_MINIMUM": {
        "title": "Open a course with fewer than the minimum number of students", "allowed": True,
        "bylaw_ref": "Art. 16 item 3 and Art. 17-د", "approver": "Programs board, then College Council",
        "documents": ["Written justification", "Graduation-requirement evidence from the degree audit"],
        "policy_query": "الحد الأدنى لعدد الطلاب لفتح مقرر دراسي استثناء لإتمام متطلبات التخرج",
    },
    "OTHER_UNIVERSITY_COURSE": {
        "title": "Study one course at another recognised university", "allowed": True, "bylaw_ref": "Art. 18 item ش",
        "approver": "Academic advisor + head of department + dean (and the host faculty's approval)",
        "documents": ["Approval of the host faculty for the course", "Course description from the host university"],
        "policy_query": "دراسة مقرر في جامعة أخرى معترف بها لا يزيد عن 15% من إجمالي الساعات المعتمدة",
    },
    "COURSE_WITHDRAWAL": {
        "title": "Withdraw from a course (grade W)", "allowed": True, "bylaw_ref": "Art. 20",
        "approver": "Academic advisor + Vice-dean for education and student affairs",
        "documents": ["Withdrawal form signed by the academic advisor"],
        "policy_query": "الانسحاب من المقررات الدراسية بدون رسوب حتى نهاية الأسبوع العاشر",
    },
    "PREREQUISITE_WAIVER": {
        "title": "Register a course without passing its prerequisite", "allowed": False, "bylaw_ref": "Art. 11-و (مادة 11 بند و)",
        "approver": None, "documents": [],
        "policy_query": "في حالة وجود متطلب سابق للمقرر لا يجوز دراسة المقرر إلا بعد دراسة المتطلب السابق والنجاح فيه",
        "not_allowed_reason": "Art. 11-و: a course with a prerequisite may only be studied after the prerequisite is passed, and the course "
                              "and its prerequisite may not be taken at the same time. The bylaws contain no waiver.",
        "alternatives": ["Register the prerequisite course first.", "Choose another eligible course for this term.",
                         "Ask your academic advisor to reorder your plan - allowed only if no prerequisite is violated (Art. 28 item 4)."],
    },
    "SEAT_CAPACITY_OVERRIDE": {
        "title": "Add a student to a full section", "allowed": False, "bylaw_ref": "no article provides this",
        "approver": None, "documents": [], "policy_query": "الحد الأدنى لعدد الطلاب لفتح مقرر دراسي سعة الشعبة",
        "not_allowed_reason": "The supplied bylaws do not authorise exceeding a section's capacity, so this system cannot draft or submit it.",
        "alternatives": ["Pick another section of the same course.", "Pick a different eligible course.",
                         "Ask your advisor about the course-opening exception if the course is needed for graduation and not offered."],
    },
}


def list_types() -> list[dict]:
    return [{"type": k, "title": v["title"], "allowed_by_bylaw": v["allowed"], "bylaw_ref": v["bylaw_ref"], "approver": v["approver"]}
            for k, v in EXCEPTION_TYPES.items()]


def _check(name: str, passed: bool, detail: str) -> dict:
    return {"name": name, "passed": bool(passed), "detail": detail}


# ---------------------------------------------------------------------------------------------
# facts
# ---------------------------------------------------------------------------------------------
def _load_facts(student_id: int, term: str) -> dict:
    prof = student.get_profile_row(student_id)
    facts = {"profile": prof, "term": term, "current_term": terms.current_term(), "registration_terms": None}
    if prof is None or prof["status"] != "ACTIVE":
        return facts
    from . import registration
    facts["registration_terms"] = registration.registration_terms()
    elig = planning.get_eligible_courses(student_id, term, include_blocked=True)
    facts["elig"] = elig if "error" not in elig else None
    facts["info"] = common.courses_by_code()
    facts["passed"] = common.passed_codes(student_id)
    facts["in_progress_hours"] = {r["course_code"]: int(r["credit_hours"]) for r in db.fetch_all(
        """SELECT e.course_code, c.credit_hours FROM enrollments e JOIN courses c ON c.code = e.course_code
           WHERE e.student_id = %(sid)s AND e.status = 'IN_PROGRESS'""", {"sid": student_id})}
    return facts


# ---------------------------------------------------------------------------------------------
# per-type checks
# ---------------------------------------------------------------------------------------------
def _check_credit_load(facts, codes, params, term):
    checks, reasons, missing = [], [], []
    if not codes:
        return checks, reasons, ["course_codes"], {}
    elig = facts.get("elig")
    if not elig:
        return checks, ["Eligibility could not be loaded for this term."], missing, {}
    pool = {c["code"]: c for c in elig["eligible"] + elig["conditional"]}
    info = facts["info"]
    bad = [c for c in codes if c not in pool]
    checks.append(_check("every selected course is eligible", not bad,
                         "all eligible" if not bad else f"not eligible: {', '.join(bad)} (a load exception cannot fix this)"))
    if bad:
        reasons.append("Some selected courses are not eligible this term; a load exception cannot bypass prerequisites, offerings, or program requirements.")
        return checks, reasons, missing, {}

    limit = elig["credit_limit"]
    hours = sum(int(info[c]["credit_hours"]) for c in codes)
    if hours > limit["max_hours"]:
        checks.append(_check("the plan exceeds the maximum", True,
                             f"{hours} hours vs maximum {limit['max_hours']}"))
        fixers = [c for c in codes if hours - int(info[c]["credit_hours"]) <= limit["max_hours"]]
        checks.append(_check("only ONE course exceeds the maximum (Art. 15-ج)", bool(fixers),
                             f"removing one course would fit the limit" if fixers else "more than one course would have to be removed"))
        if not fixers:
            reasons.append("Art. 15-ج allows exceeding the maximum by one course only.")
            return checks, reasons, missing, {}
        override = params.get("override_course")
        if override not in fixers:
            override = sorted(fixers, key=lambda c: (int(info[c]["credit_hours"]), c))[-1]
        return checks, reasons, missing, {"load_direction": "ABOVE_MAXIMUM", "override_course": override,
                                           "plan_hours": hours, "maximum_hours": limit["max_hours"]}

    if hours < limit["min_hours"]:
        gap = int(limit["min_hours"]) - hours
        eligible_course_hours = [int(info[c]["credit_hours"]) for c in pool if int(info[c]["credit_hours"]) > 0]
        max_one_course = max(eligible_course_hours, default=0)
        checks.append(_check("the plan is below the minimum", True,
                             f"{hours} hours vs minimum {limit['min_hours']}"))
        checks.append(_check("the shortfall is no more than one course (Art. 15-ج)",
                             max_one_course > 0 and gap <= max_one_course,
                             f"short by {gap} hour(s); largest eligible course is {max_one_course} hour(s)"))
        if max_one_course <= 0 or gap > max_one_course:
            reasons.append("Art. 15-ج permits an exception by one course only; this plan is more than one course below the minimum.")
            return checks, reasons, missing, {}
        return checks, reasons, missing, {"load_direction": "BELOW_MINIMUM", "plan_hours": hours,
                                           "minimum_hours": limit["min_hours"], "underload_gap_hours": gap}

    checks.append(_check("a load exception is needed", False, "the plan already meets the minimum and maximum"))
    reasons.append("The plan is within the normal load range, so no credit-load exception is needed.")
    return checks, reasons, missing, {}


def _check_late_registration(facts, codes, params, term):
    allowed_terms = facts.get("registration_terms") or []
    ok = term in allowed_terms
    return [_check("term is a registration term", ok, f"{term} (open terms: {', '.join(allowed_terms)})")], \
        ([] if ok else [f"{term} is not a term that is currently open for registration."]), [], {}


def _check_course_opening(facts, codes, params, term):
    if len(codes) != 1:
        return [], [], ["course_codes"], {}
    code = codes[0]
    elig = facts.get("elig")
    if not elig:
        return [], ["Eligibility could not be loaded for this term."], [], {}
    entry = next((c for c in elig["eligible"] + elig["conditional"] + elig.get("blocked", []) if c["code"] == code), None)
    checks = [_check("course is a remaining requirement of your program", entry is not None,
                     "yes" if entry else f"{code} is not an open requirement for you (passed, in progress, or not in your program)")]
    if entry is None:
        return checks, [f"{code} is not an open requirement of your program."], [], {}
    reasons_blocked = entry.get("blocked_because", [])
    not_offered = any("not in the list of courses opened" in r for r in reasons_blocked) or any("normally offered" in r for r in reasons_blocked)
    other = [r for r in reasons_blocked if "not in the list of courses opened" not in r and "normally offered" not in r]
    checks.append(_check("course is not being offered this term", not_offered,
                         "not offered" if not_offered else "it is already offered - register a section instead"))
    checks.append(_check("no other blocker (e.g. missing prerequisite)", not other, "none" if not other else "; ".join(other)))
    reasons = []
    if not not_offered:
        reasons.append("The course is already offered, so there is nothing to open.")
    if other:
        reasons.append("Opening the course would not help while another requirement is unmet.")
    return checks, reasons, [], {"course": code}


def _check_other_university(facts, codes, params, term):
    prof = facts["profile"]
    missing = []
    if len(codes) != 1:
        missing.append("course_codes")
    if params.get("reason") not in OTHER_UNIVERSITY_REASONS:
        missing.append("reason")
    ok_hours = prof["earned_hours"] >= OTHER_UNIVERSITY_MIN_EARNED
    checks = [_check(f"at least {OTHER_UNIVERSITY_MIN_EARNED} credit hours passed at this university", ok_hours,
                     f"{prof['earned_hours']} earned hours"),
              _check("one course only per term (Art. 18-ش)", len(codes) <= 1, f"{len(codes)} course(s) named"),
              _check("15% cap on outside hours", True, "cannot be verified automatically - the reviewer checks the cumulative total")]
    reasons = [] if ok_hours else [f"You need at least {OTHER_UNIVERSITY_MIN_EARNED} passed hours (you have {prof['earned_hours']})."]
    if len(codes) > 1:
        reasons.append("Only one outside course per term is allowed.")
    return checks, reasons, missing, {}


def _check_withdrawal(facts, codes, params, term):
    if not codes:
        return [], [], ["course_codes"], {}
    current = facts["current_term"]
    checks = [_check("withdrawal concerns the current term", term == current, f"{term} vs current term {current}")]
    reasons = [] if term == current else [f"Withdrawal applies to the current term ({current}) only."]
    in_hours = facts["in_progress_hours"]
    not_taking = [c for c in codes if c not in in_hours]
    checks.append(_check("you are taking every named course now", not not_taking,
                         "yes" if not not_taking else f"not in progress: {', '.join(not_taking)}"))
    if not_taking:
        reasons.append("You can only withdraw from a course you are currently taking.")
        return checks, reasons, [], {}
    ttype = terms.term_type(current)
    minimum = WITHDRAWAL_MIN_HOURS.get(ttype, 14)
    left = sum(h for c, h in in_hours.items() if c not in codes)
    checks.append(_check(f"remaining hours stay at least {minimum} (Art. 20-ب)", left >= minimum,
                         f"{left} hours would remain"))
    if left < minimum:
        reasons.append(f"Withdrawing would leave {left} hours, below the {minimum}-hour minimum.")
    checks.append(_check("deadline (end of week 10 / week 5 in summer) and attendance limit", True,
                         "cannot be verified automatically - no term calendar or attendance data; the reviewer checks"))
    return checks, reasons, [], {}


CHECKERS = {"CREDIT_LOAD_OVERRIDE": _check_credit_load, "LATE_REGISTRATION": _check_late_registration,
            "COURSE_OPENING_BELOW_MINIMUM": _check_course_opening, "OTHER_UNIVERSITY_COURSE": _check_other_university,
            "COURSE_WITHDRAWAL": _check_withdrawal}


def check_exception_rules(student_id: int, exception_type: str, term: str | None = None, course_codes: list[str] | None = None,
                          params: dict | None = None, justification: str | None = None, facts: dict | None = None) -> dict:
    """Decide whether the bylaws give this student an exception path.  Never grants anything."""
    spec = EXCEPTION_TYPES.get(exception_type)
    if spec is None:
        return {"exception_type": exception_type, "allowed_by_bylaw": False, "eligible": False, "checks": [], "missing": [],
                "reasons": [f"Unknown request type '{exception_type}'."], "alternatives": [], "supported": list_types()}
    base = {"exception_type": exception_type, "title": spec["title"], "bylaw_ref": spec["bylaw_ref"], "approver": spec["approver"],
            "required_documents": spec["documents"], "allowed_by_bylaw": spec["allowed"], "checks": [], "missing": [],
            "reasons": [], "alternatives": [], "params": {}}
    if not spec["allowed"]:
        return {**base, "eligible": False, "reasons": [spec["not_allowed_reason"]], "alternatives": spec["alternatives"]}
    term_code = terms.resolve_term(term)
    facts = facts or _load_facts(student_id, term_code)
    prof = facts.get("profile")
    if prof is None:
        return {**base, "eligible": False, "reasons": [f"No student with id {student_id}."]}
    if prof["status"] != "ACTIVE":
        return {**base, "eligible": False, "reasons": [f"Student status is {prof['status']}; requests cannot be drafted."]}
    codes = [common.normalize_code(c) for c in (course_codes or []) if c]
    checks, reasons, missing, extra = CHECKERS[exception_type](facts, codes, dict(params or {}), term_code)
    if not (justification or "").strip():
        missing = list(missing) + ["justification"]
    eligible = not reasons and not any(not c["passed"] for c in checks) and not [m for m in missing if m != "justification"] and bool(checks or exception_type == "LATE_REGISTRATION")
    return {**base, "term": term_code, "course_codes": codes, "checks": checks, "reasons": reasons, "missing": missing,
            "params": {**(params or {}), **extra}, "eligible": eligible,
            "ready_to_draft": eligible and "justification" not in missing}


# ---------------------------------------------------------------------------------------------
# draft -> submit -> status -> decision
# ---------------------------------------------------------------------------------------------
def _information_sent(facts_or_prof: dict) -> dict:
    p = facts_or_prof
    return {"student_number": p["student_number"], "name": p["full_name"], "program": p["program_code"],
            "cumulative_gpa": p["cgpa"], "earned_hours": p["earned_hours"]}


def _view(row: dict) -> dict:
    spec = EXCEPTION_TYPES.get(row["exception_type"], {})
    return {"request_no": row["request_no"], "status": row["status"], "type": row["exception_type"], "title": spec.get("title", row["exception_type"]),
            "term": row["term"], "course_codes": list(row["course_codes"] or []), "justification": row["justification"],
            "params": row.get("params") or {}, "bylaw_ref": spec.get("bylaw_ref"), "approver": row.get("approver_role"),
            "policy_refs": row.get("policy_refs") or [], "submitted_at": str(row["submitted_at"]) if row.get("submitted_at") else None,
            "decided_by": row.get("decided_by"), "decision_note": row.get("decision_note"),
            "decided_at": str(row["decided_at"]) if row.get("decided_at") else None}


def create_draft(student_id: int, exception_type: str, term: str | None, course_codes: list[str] | None, params: dict | None,
                 justification: str | None, policy_refs: list | None = None, store=None, facts: dict | None = None) -> dict:
    if facts is None and EXCEPTION_TYPES.get(exception_type, {}).get("allowed"):
        facts = _load_facts(student_id, terms.resolve_term(term))
    check = check_exception_rules(student_id, exception_type, term, course_codes, params, justification, facts)
    if not check.get("ready_to_draft"):
        return {"ok": False, "check": check}
    store = store or PgStore()
    with store.transaction() as tx:
        row = tx.insert_exception({
            "student_id": student_id, "term": check["term"], "exception_type": exception_type, "course_codes": check["course_codes"],
            "justification": justification.strip(), "params": check["params"], "policy_refs": policy_refs or [],
            "approver_role": check["approver"]})
        full = tx.get_exception(row["request_no"])
        tx.log(student_id, "EXCEPTION_DRAFTED", {"request_no": row["request_no"], "type": exception_type})
    return {"ok": True, "check": check, "draft": _view(full), "information_sent": _information_sent(facts["profile"])}


def submit_request(student_id: int, request_no: str, approval_id: str | None, store=None, facts: dict | None = None) -> dict:
    """DRAFT -> PENDING.  Needs the one-time approval the human-review step issues after the student confirms."""
    approval.consume(approval_id, student_id, "EXCEPTION_SUBMIT", {"request_no": request_no})
    store = store or PgStore()
    with store.transaction() as tx:
        row = tx.get_exception(request_no, for_update=True)
        if row is None or int(row["student_id"]) != int(student_id):
            return {"ok": False, "error": "Request not found for this student."}
        if row["status"] != "DRAFT":
            return {"ok": False, "error": f"Only a DRAFT can be submitted (this one is {row['status']}).", "request": _view(row)}
        check = check_exception_rules(student_id, row["exception_type"], row["term"], list(row["course_codes"]), dict(row["params"] or {}),
                                      row["justification"], facts)
        if not check["eligible"]:
            return {"ok": False, "error": "The request no longer meets the bylaw checks.", "check": check}
        tx.set_exception_status(request_no, "PENDING", submitted_at="now")
        tx.log(student_id, "EXCEPTION_SUBMITTED", {"request_no": request_no})
        return {"ok": True, "request": _view(tx.get_exception(request_no))}


def cancel_request(student_id: int, request_no: str, store=None) -> dict:
    store = store or PgStore()
    with store.transaction() as tx:
        row = tx.get_exception(request_no, for_update=True)
        if row is None or int(row["student_id"]) != int(student_id):
            return {"ok": False, "error": "Request not found for this student."}
        if row["status"] not in ("DRAFT", "PENDING"):
            return {"ok": False, "error": f"A {row['status']} request cannot be cancelled."}
        tx.set_exception_status(request_no, "CANCELLED")
        tx.log(student_id, "EXCEPTION_CANCELLED", {"request_no": request_no})
        return {"ok": True, "request": _view(tx.get_exception(request_no))}


def get_status(student_id: int, request_no: str | None = None, store=None) -> dict:
    store = store or PgStore()
    with store.transaction() as tx:
        if request_no:
            row = tx.get_exception(request_no)
            if row is None or int(row["student_id"]) != int(student_id):
                return {"requests": [], "error": f"No request {request_no} for this student."}
            return {"requests": [_view(row)]}
        return {"requests": [_view(r) for r in tx.list_exceptions(student_id)]}


def decide_request(request_no: str, decision: str, approver: str, note: str | None = None, store=None) -> dict:
    """The HUMAN authority's action (advisor / council). Deliberately absent from every agent tool list."""
    decision = (decision or "").upper()
    if decision not in ("APPROVED", "REJECTED"):
        raise ValueError("decision must be APPROVED or REJECTED")
    store = store or PgStore()
    with store.transaction() as tx:
        if not tx.is_admin(approver or ""):
            raise PermissionError("Only a registered advisor/admin account can decide a request.")
        row = tx.get_exception(request_no, for_update=True)
        if row is None:
            return {"ok": False, "error": "Request not found."}
        if row["status"] != "PENDING":
            return {"ok": False, "error": f"Only PENDING requests can be decided (this one is {row['status']})."}
        tx.set_exception_status(request_no, decision, decided_by=approver, decision_note=note, decided_at="now")
        tx.log(row["student_id"], f"EXCEPTION_{decision}", {"request_no": request_no, "by": approver})
        return {"ok": True, "request": _view(tx.get_exception(request_no))}


def pending_requests(store=None) -> list[dict]:
    """For the advisor desk page: all PENDING requests with the student's identity."""
    rows = db.fetch_all(
        """SELECT r.request_no, r.exception_type, r.term, r.course_codes, r.justification, r.params, r.approver_role,
                  r.submitted_at, s.student_number, s.full_name
           FROM exception_requests r JOIN students s ON s.id = r.student_id
           WHERE r.status = 'PENDING' ORDER BY r.submitted_at""")
    return [{**r, "title": EXCEPTION_TYPES.get(r["exception_type"], {}).get("title", r["exception_type"])} for r in rows]
