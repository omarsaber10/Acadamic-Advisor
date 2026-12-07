"""Tools 6 and 7: eligible courses and ranked recommendations for a term."""
from __future__ import annotations

from itertools import combinations

from .. import config, db, terms
from . import audit, catalog, common, student


# ---------------------------------------------------------------------------------------------
# Eligibility engine
# ---------------------------------------------------------------------------------------------
def _evaluate(student_id: int, prof: dict, term_code: str) -> dict:
    """Classify every course of the student's program that is not passed yet:
    eligible    - all prerequisites passed, season ok
    conditional - becomes eligible only if courses currently IN_PROGRESS are passed
    blocked     - cannot be taken (missing prerequisite, wrong season, too few earned hours, ...)"""
    season = terms.term_season(term_code)
    is_current = term_code == terms.current_term()
    assume_pass = not is_current  # planning a later term: in-progress courses are expected to be passed

    passed = common.passed_codes(student_id)
    in_prog = common.in_progress_codes(student_id) - passed
    failed = common.failed_codes(student_id, passed)
    info = common.courses_by_code()
    pm = common.prereq_map(prof["program_id"])
    groups = common.program_groups(prof["program_id"])
    group_names: dict[str, list[str]] = {}
    for g in groups:
        for c in g["courses"]:
            group_names.setdefault(c, []).append(g["name"])

    offered = {
        r["course_code"]
        for r in db.fetch_all("SELECT course_code FROM course_offerings WHERE term = %(t)s", {"t": term_code})
    }
    earned = prof["earned_hours"]
    earned_if_pass = earned + (prof["in_progress_hours"] if assume_pass else 0)

    eligible, conditional, blocked = [], [], []
    already_passed = already_registered = 0
    for code in sorted(group_names):
        c = info.get(code)
        if c is None or not c["is_active"]:
            continue
        if code in passed:
            already_passed += 1
            continue
        if code in in_prog:
            already_registered += 1
            continue

        reasons: list[str] = []
        depends_on: list[str] = []
        take_together: list[str] = []

        # field training is a summer activity (Art. 36)
        if c["course_type"] == "TRAINING" and season != "SUMMER":
            reasons.append("field training is done in the summer term (Art. 36)")
        # season / offering
        if offered:
            if code not in offered:
                reasons.append(f"not in the list of courses opened for {term_code}")
        elif season in ("FALL", "SPRING") and c["offered_in"] not in ("ANY", season):
            reasons.append(f"normally offered in {c['offered_in'].lower()}, not {season.lower()}")

        # prerequisites
        for p in pm.get(code, []):
            pc = p["code"]
            if pc in passed:
                continue
            if p["kind"] == "CO":
                take_together.append(pc)
            elif pc in in_prog and assume_pass:
                depends_on.append(pc)
            else:
                reasons.append(f"prerequisite {pc} not passed" + (" (in progress now)" if pc in in_prog else ""))

        # earned-hours requirement (e.g. graduation project)
        need = c["min_completed_hours"]
        if need and earned < need:
            if earned_if_pass >= need and assume_pass:
                depends_on.append(f"{need} earned hours (needs the current term to be passed)")
            else:
                reasons.append(f"needs {need} earned hours (student has {earned})")

        entry = {
            "code": code,
            "name": c["name_en"],
            "credit_hours": c["credit_hours"],
            "course_type": c["course_type"],
            "plan_semester": c["plan_semester"],
            "is_retake": code in failed,
            "requirement_groups": group_names[code],
        }
        if c["prereq_note"]:
            entry["note"] = c["prereq_note"]
        if take_together:
            entry["must_take_together_with"] = take_together
        if reasons:
            entry["blocked_because"] = reasons
            blocked.append(entry)
        elif depends_on:
            entry["only_if_passing_current_courses"] = depends_on
            conditional.append(entry)
        else:
            eligible.append(entry)

    return {
        "term": term_code,
        "eligible": eligible,
        "conditional": conditional,
        "blocked": blocked,
        "already_passed_count": already_passed,
        "already_registered_count": already_registered,
        "assumed_in_progress_pass": assume_pass,
        "offerings_known": bool(offered),
    }


def get_eligible_courses(student_id: int, term: str | None = None, include_blocked: bool = False) -> dict:
    prof = student.get_profile_row(student_id)
    if prof is None:
        return {"error": f"No student with id {student_id}."}
    if prof["status"] != "ACTIVE":
        return {"error": f"Student status is {prof['status']}; registration advice is not available.",
                "status": prof["status"]}
    term_code = terms.resolve_term(term)
    ev = _evaluate(student_id, prof, term_code)
    limit = student.get_credit_limit(student_id, terms.term_type(term_code))

    notes = []
    if not ev["offerings_known"]:
        notes.append(f"No course-offering list exists for {term_code}; availability is inferred from the "
                     "course code (odd last digit = fall, even = spring).")
    if ev["conditional"]:
        notes.append("'conditional' courses need a currently in-progress course to be passed first.")
    notes.append("Courses marked with a note have a prerequisite described in words that cannot be checked automatically.")

    out = {
        "term": term_code,
        "term_label": terms.term_label(term_code),
        "credit_limit": limit,
        "eligible": ev["eligible"],
        "conditional": ev["conditional"],
        "counts": {
            "eligible": len(ev["eligible"]),
            "conditional": len(ev["conditional"]),
            "blocked": len(ev["blocked"]),
            "already_passed": ev["already_passed_count"],
            "already_registered": ev["already_registered_count"],
        },
        "notes": notes,
    }
    if include_blocked:
        out["blocked"] = ev["blocked"]
    return out


# ---------------------------------------------------------------------------------------------
# User-selected plan validation (read-only; used before conflict repair)
# ---------------------------------------------------------------------------------------------
def validate_course_selection(student_id: int, course_codes: list[str], term: str | None = None) -> dict:
    """Validate a student-proposed course set against eligibility and credit-load rules."""
    prof = student.get_profile_row(student_id)
    if prof is None:
        return {"valid": False, "error": f"No student with id {student_id}."}
    if prof["status"] != "ACTIVE":
        return {"valid": False, "error": f"Student status is {prof['status']}; course advice is disabled."}
    term_code = terms.resolve_term(term)
    normalized = list(dict.fromkeys(common.normalize_code(c) for c in course_codes if c))
    if not normalized:
        return {"valid": False, "error": "Select at least one course."}

    eligibility = get_eligible_courses(student_id, term_code, include_blocked=True)
    if "error" in eligibility:
        return {"valid": False, "error": eligibility["error"]}
    pool = {c["code"]: c for c in eligibility["eligible"] + eligibility["conditional"]}
    blocked = {c["code"]: c for c in eligibility.get("blocked", [])}
    passed = common.passed_codes(student_id)
    info = common.courses_by_code()
    errors = []
    chosen = []
    for code in normalized:
        if code not in info:
            errors.append({"code": code, "reason": "Unknown course code."})
        elif code in passed:
            errors.append({"code": code, "reason": "Already passed; it is not eligible as a new course."})
        elif code in blocked:
            errors.append({"code": code, "reason": blocked[code].get("blocked_because", ["Not eligible this term."])})
        elif code not in pool:
            errors.append({"code": code, "reason": "Not eligible for this student/program/term."})
        else:
            chosen.append({**pool[code], "conditional": code in {c["code"] for c in eligibility["conditional"]}})

    load = eligibility["credit_limit"]
    hours = sum(int(info[c]["credit_hours"]) for c in normalized if c in info and c in pool)
    n_credits = sum(1 for c in normalized if c in info and c in pool and int(info[c]["credit_hours"]) > 0)
    n_university = sum(1 for c in normalized if c in info and c in pool and info[c]["course_type"] == "UNIVERSITY")
    n_program = sum(1 for c in normalized if c in info and c in pool and info[c]["course_type"] == "PROGRAM")
    if hours > load["max_hours"]:
        errors.append({"reason": f"Selected plan exceeds the {load['max_hours']}-hour maximum ({hours} hours)."})
    if load.get("max_courses") is not None and n_credits > load["max_courses"]:
        errors.append({"reason": f"Selected plan exceeds the {load['max_courses']}-course maximum ({n_credits} courses)."})
    if load.get("max_university_courses") is not None and n_university > load["max_university_courses"]:
        errors.append({"reason": f"Selected plan exceeds the {load['max_university_courses']}-university-course limit."})
    warnings = []
    if hours < load["min_hours"]:
        errors.append({"reason": f"Selected plan is below the required minimum load of {load['min_hours']} hours; an approved Art. 15-ج one-course exception is required."})
    if load.get("min_program_courses") is not None and n_program < load["min_program_courses"]:
        errors.append({"reason": f"Selected plan has {n_program} program courses; at least {load['min_program_courses']} are required."})

    return {
        "valid": not errors,
        "term": term_code,
        "selected_courses": [{"code": c["code"], "name": c["name"], "credit_hours": c["credit_hours"],
                              "course_type": c["course_type"], "conditional": c["conditional"]} for c in chosen],
        "selected_course_codes": normalized,
        "total_credit_hours": hours,
        "credit_limit": {k: load.get(k) for k in ("min_hours", "max_hours", "max_courses", "min_program_courses", "max_university_courses")},
        "errors": errors,
        "warnings": warnings,
        "no_database_writes": True,
    }


# ---------------------------------------------------------------------------------------------
# Recommendation
# ---------------------------------------------------------------------------------------------
def recommend_courses(student_id: int, term: str | None = None, max_hours: int | None = None, exclude_codes: set[str] | list[str] | None = None) -> dict:
    prof = student.get_profile_row(student_id)
    if prof is None:
        return {"error": f"No student with id {student_id}."}
    if prof["status"] != "ACTIVE":
        return {"error": f"Student status is {prof['status']}; registration advice is not available.",
                "status": prof["status"]}

    term_code = terms.resolve_term(term)
    ttype = terms.term_type(term_code)
    ev = _evaluate(student_id, prof, term_code)
    limit = student.get_credit_limit(student_id, ttype)
    if "error" in limit:
        return limit

    assume_pass = ev["assumed_in_progress_pass"]
    groups = audit.group_progress(student_id, prof, count_in_progress=assume_pass)
    slots = {g["id"]: g["remaining_slots"] for g in groups}
    group_by_name = {g["name"]: g for g in groups}

    pm = common.prereq_map(prof["program_id"])
    passed = common.passed_codes(student_id)
    unlock_count: dict[str, int] = {}
    for course, ps in pm.items():
        if course in passed:
            continue
        for p in ps:
            unlock_count[p["code"]] = unlock_count.get(p["code"], 0) + 1

    def needing_groups(entry: dict) -> list[dict]:
        return [group_by_name[n] for n in entry["requirement_groups"] if slots[group_by_name[n]["id"]] > 0]

    candidates = []
    not_needed = []
    for entry, is_conditional in [(e, False) for e in ev["eligible"]] + [(e, True) for e in ev["conditional"]]:
        gs = needing_groups(entry)
        if not gs:
            not_needed.append(entry["code"])
            continue
        score, why = 0.0, []
        if entry["is_retake"]:
            score += 100
            why.append("retake of a failed course (clears the F, grade capped at B+)")
        mandatory = [g for g in gs if g["type"] == "all_required"]
        if mandatory:
            score += 40
            why.append(f"required: {mandatory[0]['name']}")
        else:
            score += 15
            why.append(f"counts toward a choose-{gs[0]['required_courses']} group: {gs[0]['name']}")
        if entry["plan_semester"]:
            score += max(0, 10 - entry["plan_semester"])
            why.append(f"planned for semester {entry['plan_semester']}")
        u = unlock_count.get(entry["code"], 0)
        if u:
            score += 3 * min(u, 5)
            why.append(f"unlocks {u} later course{'s' if u > 1 else ''}")
        if is_conditional:
            score -= 10
            why.append("only if the current in-progress courses are passed")
        candidates.append({**entry, "_score": score, "_why": why, "_conditional": is_conditional})

    # Exclusions are used only for what-if simulation and one bounded schedule-replanning pass.
    # The full eligibility/requirements/credit-limit calculation above still runs for every request.
    requested_exclusions = {common.normalize_code(c) for c in (exclude_codes or []) if c}
    explicitly_excluded = [c["code"] for c in candidates if c["code"] in requested_exclusions]
    candidates = [c for c in candidates if c["code"] not in requested_exclusions]
    candidates.sort(key=lambda e: (-e["_score"], e["code"]))

    # ---- pack the schedule under the bylaw limits --------------------------------------------
    info = common.courses_by_code()
    max_h = min(limit["max_hours"], max_hours) if max_hours else limit["max_hours"]
    # Graduation proximity never silently lowers the statutory minimum load. If fewer useful
    # courses remain, keep that fact visible in warnings; the student needs formal approval.
    min_h = int(limit["min_hours"])
    max_c = limit["max_courses"]
    max_univ = limit["max_university_courses"]
    rank = {c["code"]: i for i, c in enumerate(candidates)}
    init_slots = dict(slots)

    def hours_of(sel):
        return sum(c["credit_hours"] for c in sel)

    def valid(sel) -> bool:
        if hours_of(sel) > max_h:
            return False
        if max_c and sum(1 for c in sel if c["credit_hours"] > 0) > max_c:
            return False
        if max_univ is not None and sum(1 for c in sel if c["course_type"] == "UNIVERSITY") > max_univ:
            return False
        if sum(1 for c in sel if c["course_type"] == "TRAINING") > config.MAX_TRAINING_COURSES_PER_SUMMER:
            return False
        left = dict(init_slots)
        for c in sorted(sel, key=lambda x: rank[x["code"]]):
            hit = [group_by_name[n]["id"] for n in c["requirement_groups"] if left[group_by_name[n]["id"]] > 0]
            if not hit:
                return False
            for gid in hit:
                left[gid] -= 1
        return True

    chosen: list[dict] = []
    skipped: list[tuple[dict, str]] = []
    required_program = min(int(limit.get("min_program_courses") or 0),
                           sum(1 for c in candidates if c["course_type"] == "PROGRAM"))
    # Seed the plan with as many required program courses as can fit; then fill the remaining load.
    for cand in (c for c in candidates if c["course_type"] == "PROGRAM"):
        if sum(1 for c in chosen if c["course_type"] == "PROGRAM") >= required_program:
            break
        if valid(chosen + [cand]):
            chosen.append(cand)
        else:
            skipped.append((cand, "could not fit the minimum program-course count within the other load/requirement limits"))
    for cand in candidates:
        if cand in chosen:
            continue
        if valid(chosen + [cand]):
            chosen.append(cand)
            continue
        if hours_of(chosen) + cand["credit_hours"] > max_h:
            why = f"would exceed the {max_h}-hour limit"
        elif max_c and cand["credit_hours"] > 0 and sum(1 for c in chosen if c["credit_hours"] > 0) >= max_c:
            why = f"would exceed the {max_c}-course limit"
        elif cand["course_type"] == "UNIVERSITY" and max_univ is not None and \
                sum(1 for c in chosen if c["course_type"] == "UNIVERSITY") >= max_univ:
            why = f"max {max_univ} university courses per term"
        elif cand["course_type"] == "TRAINING":
            why = f"at most {config.MAX_TRAINING_COURSES_PER_SUMMER} field-training course per summer"
        else:
            why = "its requirement group is already filled by other picks"
        skipped.append((cand, why))

    # repair: the greedy pass can land just under the minimum load (e.g. 13 of 14 hours);
    # try dropping at most one pick and adding one or two other candidates to reach it.
    if hours_of(chosen) < min_h:
        others = [c for c in candidates if c not in chosen]
        best, best_val = None, None
        for r_out in (0, 1):
            for out in combinations(chosen, r_out):
                base = [c for c in chosen if c not in out]
                for r_in in (1, 2):
                    for ins in combinations(others, r_in):
                        sel = base + list(ins)
                        if hours_of(sel) >= min_h and valid(sel):
                            val = (sum(c["_score"] for c in sel), -hours_of(sel))
                            if best is None or val > best_val:
                                best, best_val = sel, val
        if best is not None:
            reasons = {c["code"]: w for c, w in skipped}
            chosen = sorted(best, key=lambda c: rank[c["code"]])
            skipped = [(c, reasons.get(c["code"], "left out to reach the minimum load"))
                       for c in candidates if c not in chosen]

    # The program-course seeding pass above can place program courses ahead of a retake.
    # Present the final plan in ranking order (retakes first) as documented in ranking_rule.
    chosen = sorted(chosen, key=lambda c: rank[c["code"]])
    hours = hours_of(chosen)
    n_program = sum(1 for c in chosen if c["course_type"] == "PROGRAM")
    left_slots = dict(init_slots)
    for c in chosen:
        for n in c["requirement_groups"]:
            gid = group_by_name[n]["id"]
            if left_slots[gid] > 0:
                left_slots[gid] -= 1
    open_groups = [g["name"] for g in groups if left_slots[g["id"]] > 0]

    warnings = []
    if hours < min_h:
        warnings.append(f"Only {hours} credit hours of useful eligible courses were found; the statutory minimum load is "
                        f"{min_h}. Graduation proximity does not waive this rule automatically; an approved Art. 15-ج "
                        "one-course underload exception is required where applicable.")
    pool_program = sum(1 for c in candidates if c["course_type"] == "PROGRAM")
    need_prog = min(limit["min_program_courses"] or 0, pool_program)
    if n_program < need_prog:
        warnings.append(f"The load rule asks for at least {limit['min_program_courses']} program courses; "
                        f"only {n_program} fit.")
    if not open_groups:
        warnings.append("If the student passes these courses, every requirement group is complete "
                        "(this would be the final term).")
    if any(c["_conditional"] for c in chosen):
        warnings.append("Courses marked conditional depend on passing the current in-progress courses.")
    if any(c["course_type"] == "TRAINING" for c in chosen):
        warnings.append("Field training carries 0 credit hours (pass/fail) and counts toward graduation (Art. 36).")
    warnings.extend(limit.get("notes", []))

    def shape(c: dict) -> dict:
        d = {k: c[k] for k in ("code", "name", "credit_hours", "course_type")}
        d["why"] = c["_why"]
        d["conditional"] = c["_conditional"]
        if c.get("note"):
            d["note"] = c["note"]
        if c.get("must_take_together_with"):
            d["must_take_together_with"] = c["must_take_together_with"]
        return d

    return {
        "term": term_code,
        "term_label": terms.term_label(term_code),
        "credit_limit": {k: limit[k] for k in ("min_hours", "max_hours", "max_courses", "min_program_courses",
                                               "max_university_courses", "gpa_used", "gpa_basis")},
        "recommended": [shape(c) for c in chosen],
        "explicitly_excluded_courses": explicitly_excluded,
        "total_credit_hours": hours,
        "alternatives_not_chosen": [{**shape(c), "left_out_because": why} for c, why in skipped[:6]],
        "eligible_but_not_needed_for_graduation": not_needed,
        "requirement_groups_still_open_after_this_term": open_groups,
        "warnings": warnings,
        "ranking_rule": "retakes first, then required courses, then choose-N (elective) groups; ties broken by "
                        "earlier plan semester and by how many later courses a course unlocks.",
    }


# ---------------------------------------------------------------------------------------------
# What-if simulation for the Course Planning Agent
# ---------------------------------------------------------------------------------------------
def simulate_delay(student_id: int, course: str, term: str | None = None) -> dict:
    """Compare a baseline recommendation with a plan that excludes one course.

    This is a scenario only: it does not alter enrollment records or claim an exact graduation date.
    """
    prof = student.get_profile_row(student_id)
    if prof is None:
        return {"error": f"No student with id {student_id}."}
    query = (course or "").strip()
    target = common.normalize_code(query)
    info = common.courses_by_code()
    if target not in info:
        found = catalog.search_courses(student_id, query, limit=8).get("courses", [])
        candidates = [c for c in found if c.get("in_my_program")]
        if len(candidates) == 1:
            target = candidates[0]["code"]
        elif len(found) == 1:
            target = found[0]["code"]
        elif found:
            return {"error": "Course name is ambiguous; provide the course code.",
                    "matches": [{"code": c["code"], "name": c["name_en"]} for c in found]}
        else:
            return {"error": f"No course matched '{query}'."}

    term_code = terms.resolve_term(term)
    baseline = recommend_courses(student_id, term_code)
    scenario = recommend_courses(student_id, term_code, exclude_codes={target})
    if "error" in baseline:
        return baseline
    if "error" in scenario:
        return scenario

    baseline_codes = [c["code"] for c in baseline["recommended"]]
    scenario_codes = [c["code"] for c in scenario["recommended"]]
    dependents: set[str] = set()
    frontier = {target}
    prereqs = common.prereq_map(prof["program_id"])
    while frontier:
        next_frontier = {
            course_code for course_code, required in prereqs.items()
            if course_code not in dependents and any(p["code"] in frontier and p["kind"] == "PRE" for p in required)
        }
        next_frontier -= {target}
        if not next_frontier:
            break
        dependents |= next_frontier
        frontier = next_frontier

    dependent_status = []
    for dependent in sorted(dependents):
        if dependent not in info:
            continue
        dependent_status.append({
            "code": dependent,
            "name": info[dependent]["name_en"],
            "depends_on_target": True,
            "offered_in": info[dependent]["offered_in"],
        })
    target_in_plan = target in baseline_codes
    return {
        "term": term_code,
        "target_course": {"code": target, "name": info[target]["name_en"]},
        "target_was_in_baseline_plan": target_in_plan,
        "baseline_plan": {"courses": baseline_codes, "credit_hours": baseline["total_credit_hours"]},
        "scenario_plan": {"courses": scenario_codes, "credit_hours": scenario["total_credit_hours"]},
        "removed_from_plan": sorted(set(baseline_codes) - set(scenario_codes)),
        "added_to_plan": sorted(set(scenario_codes) - set(baseline_codes)),
        "downstream_prerequisite_courses": dependent_status,
        "potential_delay": bool(dependent_status) and target_in_plan,
        "delay_estimate": None,
        "uncertainty": "An exact semester/graduation delay is not estimated: authoritative future-term course offerings are not available in this prototype.",
        "scenario_only": True,
        "no_database_writes": True,
    }
