"""Personalized Graduation Roadmap (guide section 4.4).

Distributes every remaining degree requirement over future terms while respecting:
  * prerequisites (a course is never placed before the term after its prerequisites),
  * co-requisites (may share a term),
  * course season (offered_in FALL/SPRING/ANY) and field training in summer only (Art. 36),
  * minimum earned hours (e.g. graduation project),
  * the student's credit-load band (Table 5): max hours / max courses / max university courses,
  * choose-N requirement groups (only as many electives as the group still needs).

Courses on the longest remaining prerequisite chain are scheduled first because they decide the
earliest possible graduation term ("critical" courses). The result is an ESTIMATE: future-term
offerings and grades are unknown, so every roadmap says so. Read-only: nothing is written.
"""
from __future__ import annotations

from .. import terms
from . import audit, common, student

MAX_TERMS = 24  # simulation horizon in terms (summers included)


def _chain_depths(remaining: set[str], pm: dict[str, list[dict]]) -> dict[str, int]:
    """depth[c] = length of the longest chain of remaining courses that START at c (c + its dependents)."""
    dependents: dict[str, list[str]] = {}
    for course, prereqs in pm.items():
        if course not in remaining:
            continue
        for p in prereqs:
            if p["kind"] == "PRE" and p["code"] in remaining:
                dependents.setdefault(p["code"], []).append(course)
    memo: dict[str, int] = {}

    def depth(c: str, stack: frozenset) -> int:
        if c in memo:
            return memo[c]
        best = 1
        for d in dependents.get(c, []):
            if d not in stack:
                best = max(best, 1 + depth(d, stack | {c}))
        memo[c] = best
        return best

    return {c: depth(c, frozenset()) for c in remaining}


def _season_ok(course: dict, season: str) -> bool:
    if course["course_type"] == "TRAINING":
        return season == "SUMMER"
    offered = (course.get("offered_in") or "ANY").upper()
    if season == "SUMMER":
        # Summer offerings are not published in advance; only allow courses explicitly marked ANY.
        return offered == "ANY"
    return offered in ("ANY", season)


def build_roadmap(student_id: int, include_summers: bool = True, target_terms: int | None = None,
                  max_hours_per_term: int | None = None) -> dict:
    prof = student.get_profile_row(student_id)
    if prof is None:
        return {"error": f"No student with id {student_id}."}
    if prof["status"] == "GRADUATED":
        return {"error": "This student has already graduated."}

    info = common.courses_by_code()
    pm = common.prereq_map(prof["program_id"])
    groups = audit.group_progress(student_id, prof, count_in_progress=True)
    passed = common.passed_codes(student_id) | (common.in_progress_codes(student_id))

    # slots still needed per group and the candidate courses of each group
    slots = {g["id"]: int(g["remaining_slots"]) for g in groups}
    course_groups: dict[str, list[int]] = {}
    for g in groups:
        if slots[g["id"]] <= 0:
            continue
        for c in g["missing"]:
            if c in info and info[c]["is_active"]:
                course_groups.setdefault(c, []).append(g["id"])
    mandatory = {c for g in groups if g["type"] == "all_required" for c in g["missing"]}
    remaining = set(course_groups)
    depth = _chain_depths(remaining, pm)

    main_limit = student.get_credit_limit(student_id, "MAIN")
    summer_limit = student.get_credit_limit(student_id, "SUMMER")
    if "error" in main_limit:
        return main_limit

    earned = float(prof["earned_hours"] or 0) + float(prof["in_progress_hours"] or 0)
    term = terms.current_term()
    plan_terms: list[dict] = []

    def groups_open() -> bool:
        return any(v > 0 for v in slots.values())

    guard = 0
    while groups_open() and guard < MAX_TERMS:
        guard += 1
        # Field training is mandatory and summer-only (Art. 36), so summers are always stepped through;
        # with include_summers=False a summer term is used for field training only.
        term = terms.next_term_code(term, include_summer=True)
        season = terms.term_season(term)
        training_only = season == "SUMMER" and not include_summers
        limit = summer_limit if season == "SUMMER" else main_limit
        max_h = int(limit["max_hours"])
        if max_hours_per_term:
            max_h = min(max_h, int(max_hours_per_term))
        max_c = limit.get("max_courses")
        max_univ = limit.get("max_university_courses")

        candidates = []
        for c in sorted(remaining):
            if not any(slots[g] > 0 for g in course_groups.get(c, [])):
                continue
            course = info[c]
            if not _season_ok(course, season):
                continue
            if training_only and course["course_type"] != "TRAINING":
                continue
            pre = [p["code"] for p in pm.get(c, []) if p["kind"] == "PRE"]
            if any(p not in passed for p in pre):
                continue
            need = course.get("min_completed_hours") or 0
            if need and earned < need:
                continue
            score = (
                0 if c in mandatory else 1,          # required before electives
                -depth.get(c, 1),                     # longest remaining chain first (critical path)
                course.get("plan_semester") or 99,    # earlier plan semester first
                c,
            )
            candidates.append((score, c))
        candidates.sort()

        chosen: list[str] = []
        hours = 0
        for _, c in candidates:
            course = info[c]
            h = int(course["credit_hours"])
            if hours + h > max_h:
                continue
            if max_c and h > 0 and sum(1 for x in chosen if info[x]["credit_hours"] > 0) >= max_c:
                continue
            if course["course_type"] == "UNIVERSITY" and max_univ is not None and \
                    sum(1 for x in chosen if info[x]["course_type"] == "UNIVERSITY") >= max_univ:
                continue
            if course["course_type"] == "TRAINING" and any(info[x]["course_type"] == "TRAINING" for x in chosen):
                continue
            open_groups = [g for g in course_groups[c] if slots[g] > 0]
            if not open_groups:
                continue
            for g in open_groups:
                slots[g] -= 1
            chosen.append(c)
            hours += h

        if not chosen:
            if season == "SUMMER":
                continue  # nothing summer-eligible; move on to the next main term
            plan_terms.append({"term": term, "term_label": terms.term_label(term), "courses": [], "credit_hours": 0,
                               "note": "No remaining course is eligible in this term (prerequisite/season limits)."})
            continue
        for c in chosen:
            remaining.discard(c)
            passed.add(c)
            earned += info[c]["credit_hours"]
        plan_terms.append({
            "term": term, "term_label": terms.term_label(term), "credit_hours": hours,
            "max_hours_allowed": max_h,
            # Summer registration is optional (Art. 14-d), so only main terms are checked against the minimum.
            "below_minimum_load": season != "SUMMER" and hours < int(limit["min_hours"]) and groups_open(),
            "summer_field_training_only": training_only,
            "courses": [{"code": c, "name": info[c]["name_en"], "credit_hours": info[c]["credit_hours"],
                         "course_type": info[c]["course_type"],
                         "critical": depth.get(c, 1) >= 2 and c in mandatory,
                         "prerequisites": [p["code"] for p in pm.get(c, []) if p["kind"] == "PRE"]}
                        for c in chosen],
        })

    unfinished = groups_open()
    used_terms = [t for t in plan_terms if t["courses"]]
    longest = max(depth.values()) if depth else 0
    result = {
        "student_number": prof["student_number"],
        "earned_hours": prof["earned_hours"],
        "in_progress_hours": prof["in_progress_hours"],
        "remaining_hours_after_current_term": audit.hours_summary(student_id, prof)["remaining_after_current"],
        "include_summers": include_summers,
        "credit_limits": {"main_max": main_limit["max_hours"], "summer_max": summer_limit.get("max_hours"),
                          "gpa_basis": main_limit["gpa_basis"]},
        "terms": plan_terms,
        "terms_needed": len(used_terms),
        "main_terms_needed": sum(1 for t in used_terms if terms.term_season(t["term"]) != "SUMMER"),
        "graduation_term": used_terms[-1]["term"] if used_terms and not unfinished else None,
        "graduation_term_label": used_terms[-1]["term_label"] if used_terms and not unfinished else None,
        "complete": not unfinished,
        "longest_prerequisite_chain": longest,
        "critical_courses": sorted([c for c in depth if depth[c] >= 2 and c in mandatory], key=lambda c: -depth[c]),
        "assumptions": [
            "Every course currently in progress and every planned course is assumed to be passed.",
            "Future offerings are estimated from each course's usual season; official future timetables are not available.",
            "Summer terms only include courses marked as offered in any season, plus field training.",
        ],
        "no_database_writes": True,
    }
    if target_terms:
        result["target_terms"] = int(target_terms)
        result["meets_target"] = (not unfinished) and len(used_terms) <= int(target_terms)
    if unfinished:
        result["warning"] = ("Some requirements could not be placed within the simulation horizon; "
                             "check prerequisites/season data with the academic advisor.")
    if prof["status"] != "ACTIVE":
        result.setdefault("warnings", []).append(f"Student status is {prof['status']}; registration may not be allowed.")
    return result


def compare_roadmaps(student_id: int, target_terms: int | None = None) -> dict:
    """Main plan (fastest, with summers) and an alternative (main terms only), as guide 4.4 asks."""
    fast = build_roadmap(student_id, include_summers=True, target_terms=target_terms)
    if "error" in fast:
        return fast
    regular = build_roadmap(student_id, include_summers=False, target_terms=target_terms)
    return {"main_plan": fast, "alternative_plan": regular, "target_terms": target_terms}
