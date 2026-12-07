"""Tools 8 and 9: degree audit and remaining-semester estimate."""
from __future__ import annotations

import math

from .. import terms
from . import common, student


def group_progress(student_id: int, prof: dict, count_in_progress: bool = False) -> list[dict]:
    """Progress per requirement group. With count_in_progress=True, courses that are IN_PROGRESS
    are treated as if they will be passed (used when planning the next term)."""
    passed = common.passed_codes(student_id)
    in_prog = common.in_progress_codes(student_id) - passed
    out = []
    for g in common.program_groups(prof["program_id"]):
        done = [c for c in g["courses"] if c in passed]
        ongoing = [c for c in g["courses"] if c in in_prog]
        counted = len(done) + (len(ongoing) if count_in_progress else 0)
        completed = min(counted, g["required"])
        missing = [c for c in g["courses"] if c not in passed and not (count_in_progress and c in in_prog)]
        out.append(
            {
                "id": g["id"],
                "name": g["name"],
                "block": g["block"],
                "type": "choose_n" if g["is_choice"] else "all_required",
                "required_courses": g["required"],
                "completed_courses": completed,
                "remaining_slots": g["required"] - completed,
                "passed": done,
                "in_progress": ongoing,
                "missing": missing,
                "courses": g["courses"],
            }
        )
    return out


def _hours(info: dict, code: str) -> int:
    return int(info.get(code, {}).get("credit_hours", 0))


def group_unmet_hours(g: dict, info: dict) -> float:
    """Credit hours still needed to finish one requirement group (choose-N groups: slots x average hours)."""
    if g["type"] == "all_required":
        return float(sum(_hours(info, c) for c in g["missing"]))
    if g["remaining_slots"] > 0 and g["missing"]:
        return g["remaining_slots"] * (sum(_hours(info, c) for c in g["missing"]) / len(g["missing"]))
    return 0.0


def unmet_hours(groups: list[dict], info: dict) -> float:
    return sum(group_unmet_hours(g, info) for g in groups)


def hours_summary(student_id: int, prof: dict) -> dict:
    """Requirement-based hour counts (what actually blocks graduation).

    remaining              hours of requirement-group courses not yet passed (in-progress ones included)
    remaining_after_current  same, assuming the courses in progress now are passed
    by_total               program total minus earned hours (the naive figure)
    surplus                earned hours that do not count toward any group (extra electives, extra
                           field-training periods, ...)"""
    info = common.courses_by_code()
    now = unmet_hours(group_progress(student_id, prof, count_in_progress=False), info)
    after = unmet_hours(group_progress(student_id, prof, count_in_progress=True), info)
    by_total = max(prof["total_hours_required"] - prof["earned_hours"], 0)
    counted = prof["total_hours_required"] - now
    return {
        "remaining": round(now),
        "remaining_after_current": round(after),
        "by_total": by_total,
        "surplus": max(round(prof["earned_hours"] - counted), 0),
    }


def get_degree_audit(student_id: int) -> dict:
    prof = student.get_profile_row(student_id)
    if prof is None:
        return {"error": f"No student with id {student_id}."}
    info = common.courses_by_code()
    groups = group_progress(student_id, prof)
    passed = common.passed_codes(student_id)

    def brief(code: str) -> dict:
        return {"code": code, "name": info.get(code, {}).get("name_en"), "hours": _hours(info, code)}

    audit_groups = []
    in_any_group: set[str] = set()
    for g in groups:
        in_any_group.update(g["courses"])
        slots = g["remaining_slots"]
        audit_groups.append(
            {
                "group": g["name"],
                "block": g["block"],
                "rule": "all courses" if g["type"] == "all_required" else f"choose {g['required_courses']}",
                "required_courses": g["required_courses"],
                "completed_courses": g["completed_courses"],
                "complete": slots == 0,
                "passed": [brief(c) for c in g["passed"]],
                "in_progress": [brief(c) for c in g["in_progress"]],
                "still_needed": (
                    [brief(c) for c in g["missing"] if c not in g["in_progress"]]
                    if slots > 0 else []
                ),
                "slots_left": slots,
            }
        )

    extra = [brief(c) for c in sorted(passed - in_any_group) if _hours(info, c) > 0]
    hs = hours_summary(student_id, prof)
    gpa_ok = prof["cgpa"] is None or prof["cgpa"] >= prof["min_graduation_gpa"]
    project = [
        {"code": c, "name": v["name_en"], "needs_earned_hours": v["min_completed_hours"]}
        for c, v in info.items()
        if v["min_completed_hours"] > 0 and c in {x for g in groups for x in g["courses"]} and c not in passed
    ]

    result = {
        "program": prof["program_name"],
        "total_hours_required": prof["total_hours_required"],
        "earned_hours": prof["earned_hours"],
        "in_progress_hours": prof["in_progress_hours"],
        "remaining_hours": hs["remaining"],
        "remaining_hours_after_current_term": hs["remaining_after_current"],
        "surplus_earned_hours": hs["surplus"],
        "remaining_hours_by_total_minus_earned": hs["by_total"],
        "cumulative_gpa": prof["cgpa"],
        "min_graduation_gpa": prof["min_graduation_gpa"],
        "gpa_meets_graduation_minimum": gpa_ok,
        "groups": audit_groups,
        "complete_groups": sum(1 for g in audit_groups if g["complete"]),
        "total_groups": len(audit_groups),
        "passed_courses_outside_requirement_groups": extra,
        "late_stage_courses_with_min_hours": project,
    }
    notes = []
    if hs["surplus"] > 0 and hs["remaining"] > hs["by_total"]:
        notes.append(
            f"The student has {hs['surplus']} earned hours beyond what the requirement groups need (extra "
            "electives or training periods). remaining_hours counts only unmet requirements, so it is higher "
            f"than 'program total minus earned hours' ({hs['by_total']}). Whether surplus hours may replace "
            "other requirements should be confirmed with the bylaws or the advising office."
        )
    if prof["status"] != "ACTIVE":
        notes.append(f"Student status is {prof['status']}.")
    result["notes"] = notes
    return result


# ---------------------------------------------------------------------------------------------
# Tool 9 - how many semesters are left?
# ---------------------------------------------------------------------------------------------
def _longest_chain(student_id: int, prof: dict, groups: list[dict]) -> tuple[int, list[str]]:
    """Longest chain of still-missing mandatory courses that must be taken one after another."""
    pm = common.prereq_map(prof["program_id"])
    mandatory_missing = {
        c
        for g in groups
        if g["type"] == "all_required"
        for c in g["missing"]
        if c not in g["in_progress"]
    }
    memo: dict[str, tuple[int, list[str]]] = {}

    def depth(c: str, seen: frozenset) -> tuple[int, list[str]]:
        if c in memo:
            return memo[c]
        best = (1, [c])
        for p in pm.get(c, []):
            if p["kind"] == "PRE" and p["code"] in mandatory_missing and p["code"] not in seen:
                d, path = depth(p["code"], seen | {c})
                if d + 1 > best[0]:
                    best = (d + 1, path + [c])
        memo[c] = best
        return best

    best = (0, [])
    for c in mandatory_missing:
        r = depth(c, frozenset())
        if r[0] > best[0]:
            best = r
    return best


def estimate_remaining_semesters(student_id: int, hours_per_semester: int | None = None) -> dict:
    prof = student.get_profile_row(student_id)
    if prof is None:
        return {"error": f"No student with id {student_id}."}
    if prof["status"] == "GRADUATED":
        return {"message": "This student has already graduated."}

    hs = hours_summary(student_id, prof)
    remaining_now = hs["remaining"]
    remaining = hs["remaining_after_current"]
    main = student.get_credit_limit(student_id, "MAIN")
    summer = student.get_credit_limit(student_id, "SUMMER")
    if "error" in main:
        return main

    realistic = hours_per_semester or round((main["min_hours"] + main["max_hours"]) / 2)
    optimistic = hours_per_semester or main["max_hours"]

    groups = group_progress(student_id, prof, count_in_progress=True)
    chain_len, chain = _longest_chain(student_id, prof, groups)

    def by_hours(load: int) -> int:
        return math.ceil(remaining / load) if remaining and load else 0

    semesters_realistic = max(by_hours(realistic), chain_len)
    semesters_optimistic = max(by_hours(optimistic), chain_len)

    # simulate real terms so we can name a graduation term, optionally using summers
    def simulate(load: int, use_summer: bool) -> dict:
        left = remaining
        code = terms.current_term()
        n_main = n_total = 0
        last = code
        guard = 0
        while left > 0 and guard < 30:
            guard += 1
            code = terms.next_term_code(code, include_summer=use_summer)
            n_total += 1
            if terms.term_type(code) == "SUMMER":
                left -= summer.get("max_hours", 0) or 0
            else:
                left -= load
                n_main += 1
            last = code
        return {"main_semesters": max(n_main, chain_len),
                "terms_including_summers": n_total, "last_term": last,
                "last_term_label": terms.term_label(last)}

    result = {
        "earned_hours": prof["earned_hours"],
        "in_progress_hours": prof["in_progress_hours"],
        "remaining_hours": remaining_now,
        "remaining_hours_after_current_term": remaining,
        "assumption": "Courses currently in progress are assumed to be passed.",
        "load_used": {"realistic_hours_per_semester": realistic, "max_hours_per_semester": optimistic,
                      "basis": main["gpa_basis"]},
        "estimated_semesters_realistic": semesters_realistic,
        "estimated_semesters_fastest": semesters_optimistic,
        "longest_prerequisite_chain": {"length": chain_len, "courses": chain},
        "finish_by_realistic": simulate(realistic, use_summer=False),
        "finish_by_fastest_with_summers": simulate(optimistic, use_summer=True),
        "caveats": [
            "Rough estimate: assumes the student passes everything and the needed courses are offered "
            "(fall/spring alternation can add a semester).",
            "Estimates ignore the graduation-project timing and any retakes.",
        ],
    }
    if prof["status"] != "ACTIVE":
        result["caveats"].append(f"Student status is {prof['status']}: registration may not be allowed.")
    return result
