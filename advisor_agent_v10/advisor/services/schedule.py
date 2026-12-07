"""Read-only section lookup, timetable conflict detection, and bounded schedule repair."""
from __future__ import annotations

from datetime import time
from itertools import combinations

from .. import db, terms
from . import common, planning, student

DAY_ORDER = ["MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY", "SATURDAY", "SUNDAY"]
DAY_ALIASES = {
    "MON": "MONDAY", "MONDAY": "MONDAY", "TUESDAY": "TUESDAY", "TUE": "TUESDAY",
    "WED": "WEDNESDAY", "WEDNESDAY": "WEDNESDAY", "THU": "THURSDAY", "THURSDAY": "THURSDAY",
    "FRI": "FRIDAY", "FRIDAY": "FRIDAY", "SAT": "SATURDAY", "SATURDAY": "SATURDAY",
    "SUN": "SUNDAY", "SUNDAY": "SUNDAY",
    "الاثنين": "MONDAY", "الإثنين": "MONDAY", "الثلاثاء": "TUESDAY", "الأربعاء": "WEDNESDAY",
    "الاربعاء": "WEDNESDAY", "الخميس": "THURSDAY", "الجمعة": "FRIDAY", "السبت": "SATURDAY", "الأحد": "SUNDAY",
    "الاحد": "SUNDAY",
}


def normalize_days(days: list[str] | None) -> set[str]:
    result = set()
    for day in days or []:
        value = str(day).strip().upper()
        normalized = DAY_ALIASES.get(value) or DAY_ALIASES.get(str(day).strip())
        if normalized:
            result.add(normalized)
    return result


def _minutes(value) -> int:
    if isinstance(value, time):
        return value.hour * 60 + value.minute
    raw = str(value).strip()
    bits = raw.split(":")
    return int(bits[0]) * 60 + int(bits[1])


def _section_rows(term_code: str) -> list[dict]:
    rows = db.fetch_all(
        """SELECT s.id AS section_id, s.term, s.course_code, c.name_en AS course_name,
                  s.section_code, s.capacity, s.enrolled_count,
                  (s.capacity - s.enrolled_count) AS seats_available, s.status, s.instructor,
                  mt.day_of_week, mt.start_time, mt.end_time, mt.meeting_type
           FROM course_sections s
           JOIN courses c ON c.code = s.course_code
           LEFT JOIN section_meeting_times mt ON mt.section_id = s.id
           WHERE s.term = %(term)s
           ORDER BY s.course_code, s.section_code, mt.day_of_week, mt.start_time""",
        {"term": term_code},
    )
    grouped: dict[int, dict] = {}
    for row in rows:
        section_id = row["section_id"]
        if section_id not in grouped:
            grouped[section_id] = {
                "section_id": section_id, "term": row["term"], "course_code": row["course_code"],
                "course_name": row["course_name"], "section_code": row["section_code"],
                "capacity": int(row["capacity"]), "enrolled_count": int(row["enrolled_count"]),
                "seats_available": int(row["seats_available"]), "status": row["status"],
                "instructor": row["instructor"], "meeting_times": [],
            }
        if row.get("day_of_week") is not None:
            grouped[section_id]["meeting_times"].append({
                "day": row["day_of_week"], "start": str(row["start_time"])[:5],
                "end": str(row["end_time"])[:5], "meeting_type": row["meeting_type"],
            })
    return list(grouped.values())


def get_sections(term: str | None = None, course_code: str | None = None, include_full: bool = True) -> dict:
    """Return real rows stored in course_sections and section_meeting_times for a term."""
    term_code = terms.resolve_term(term)
    sections = _section_rows(term_code)
    if course_code:
        code = "".join(str(course_code).upper().split()).replace("-", "")
        sections = [s for s in sections if s["course_code"] == code]
    if not include_full:
        sections = [s for s in sections if s["status"] == "OPEN" and s["seats_available"] > 0]
    return {
        "term": term_code,
        "count": len(sections),
        "sections": sections,
        "schedule_data_is_synthetic": True,
        "notice": "The current seed timetable is illustrative demo data, not an official university timetable.",
    }


def _overlap(a: dict, b: dict) -> bool:
    return (a["day"] == b["day"] and _minutes(a["start"]) < _minutes(b["end"])
            and _minutes(a["end"]) > _minutes(b["start"]))


def detect_conflicts(term: str | None = None, section_ids: list[int] | None = None,
                     course_codes: list[str] | None = None,
                     unavailable_days: list[str] | None = None) -> dict:
    """Compare selected section meeting times. Course codes select the first available section per course."""
    term_code = terms.resolve_term(term)
    all_sections = _section_rows(term_code)
    by_id = {int(s["section_id"]): s for s in all_sections}
    selected = []
    unavailable_courses = []
    if section_ids:
        selected = [by_id[int(i)] for i in section_ids if int(i) in by_id]
    elif course_codes:
        requested = list(dict.fromkeys("".join(str(c).upper().split()).replace("-", "") for c in course_codes if c))
        for code in requested:
            matches = [s for s in all_sections if s["course_code"] == code and s["status"] == "OPEN" and s["seats_available"] > 0]
            if matches:
                selected.append(matches[0])
            else:
                unavailable_courses.append(code)
    conflicts = []
    for a, b in combinations(selected, 2):
        for ma in a["meeting_times"]:
            for mb in b["meeting_times"]:
                if _overlap(ma, mb):
                    conflicts.append({
                        "course_a": a["course_code"], "section_a": a["section_code"],
                        "course_b": b["course_code"], "section_b": b["section_code"],
                        "day": ma["day"], "overlap_start": max(ma["start"], mb["start"]),
                        "overlap_end": min(ma["end"], mb["end"]),
                    })
    unavailable = normalize_days(unavailable_days)
    preference_conflicts = []
    for section in selected:
        for meeting in section["meeting_times"]:
            if meeting["day"] in unavailable:
                preference_conflicts.append({"course_code": section["course_code"], "section_code": section["section_code"],
                                             "day": meeting["day"], "reason": "student marked this day unavailable"})
    return {
        "term": term_code,
        "selected_sections": [{"course_code": s["course_code"], "section_code": s["section_code"],
                                "section_id": s["section_id"]} for s in selected],
        "conflict_count": len(conflicts), "conflicts": conflicts,
        "preference_conflicts": preference_conflicts,
        "courses_without_available_sections": unavailable_courses,
        "is_conflict_free": not conflicts and not preference_conflicts and not unavailable_courses,
        "schedule_data_is_synthetic": True,
    }


def _compatible(section: dict, chosen: list[dict], unavailable: set[str]) -> bool:
    if section["status"] != "OPEN" or section["seats_available"] <= 0 or not section["meeting_times"]:
        return False
    if any(m["day"] in unavailable for m in section["meeting_times"]):
        return False
    for other in chosen:
        if any(_overlap(a, b) for a in section["meeting_times"] for b in other["meeting_times"]):
            return False
    return True


def build_schedule(student_id: int, term: str | None = None, course_codes: list[str] | None = None,
                   unavailable_days: list[str] | None = None) -> dict:
    """Choose a conflict-free, seat-available section for every planned course; never writes registration."""
    profile = student.get_profile_row(student_id)
    if profile is None:
        return {"error": f"No student with id {student_id}.", "success": False}
    if profile["status"] != "ACTIVE":
        return {"error": f"Student status is {profile['status']}; schedule advice is disabled.", "success": False}
    term_code = terms.resolve_term(term)
    codes = list(dict.fromkeys("".join(str(c).upper().split()).replace("-", "") for c in (course_codes or []) if c))
    plan = None
    if not codes:
        plan = planning.recommend_courses(student_id, term_code)
        if "error" in plan:
            return {"error": plan["error"], "success": False}
        codes = [c["code"] for c in plan["recommended"]]
    if not codes:
        return {"error": "No course codes were supplied and no courses were recommended.", "success": False,
                "term": term_code, "schedule_data_is_synthetic": True}

    all_sections = _section_rows(term_code)
    unavailable = normalize_days(unavailable_days)
    section_options: dict[str, list[dict]] = {}
    course_names: dict[str, str] = {}
    for code in codes:
        all_for_course = [s for s in all_sections if s["course_code"] == code]
        if all_for_course:
            course_names[code] = all_for_course[0]["course_name"]
        section_options[code] = [s for s in all_for_course if s["status"] == "OPEN" and
                                 s["seats_available"] > 0 and s["meeting_times"] and
                                 all(m["day"] not in unavailable for m in s["meeting_times"])]

    no_options = [code for code in codes if not section_options.get(code)]
    course_rank = {code: i for i, code in enumerate(codes)}
    ordered = sorted(codes, key=lambda code: (len(section_options.get(code, [])), course_rank[code]))
    chosen_by_code: dict[str, dict] = {}
    visit_count = 0
    max_visits = 50000

    def solve(index: int) -> bool:
        nonlocal visit_count
        visit_count += 1
        if visit_count > max_visits:
            return False
        if index == len(ordered):
            return True
        code = ordered[index]
        options = sorted(section_options.get(code, []), key=lambda s: (-s["seats_available"], s["section_code"]))
        for section in options:
            if _compatible(section, list(chosen_by_code.values()), unavailable):
                chosen_by_code[code] = section
                if solve(index + 1):
                    return True
                chosen_by_code.pop(code, None)
        return False

    success = solve(0)
    if success:
        assigned = [chosen_by_code[c] for c in codes]
        info = common.courses_by_code()
        total_hours = sum(int(info[c]["credit_hours"]) for c in codes if c in info)
        return {
            "success": True, "term": term_code, "course_codes": codes,
            "assigned_sections": [{"course_code": s["course_code"], "course_name": s["course_name"],
                                   "section_id": s["section_id"], "section_code": s["section_code"],
                                   "seats_available": s["seats_available"], "meeting_times": s["meeting_times"]}
                                  for s in assigned],
            "total_credit_hours": total_hours,
            "excluded_days": sorted(unavailable), "conflicts": [], "repair_course_code": None,
            "nodes_explored": visit_count, "schedule_data_is_synthetic": True,
            "notice": "The timetable and seat counts are synthetic demo data and must not be treated as official.",
        }

    # Choose one low-priority course to exclude on one bounded replanning attempt.
    if no_options:
        repair_code = no_options[-1]
    else:
        repair_code = codes[-1] if codes else None
    reasons = []
    if no_options:
        reasons.append("No open seat-available section fits the requested term/day constraints for: " + ", ".join(no_options))
    else:
        reasons.append("No combination of available sections produced a conflict-free timetable for all selected courses.")
    if unavailable:
        reasons.append("Unavailable days enforced: " + ", ".join(sorted(unavailable)))
    return {
        "success": False, "term": term_code, "course_codes": codes,
        "assigned_sections": [], "conflicts": [], "no_available_sections": no_options,
        "repair_course_code": repair_code, "reasons": reasons,
        "nodes_explored": visit_count, "schedule_data_is_synthetic": True,
        "notice": "No registration was written; this is a schedule recommendation only.",
    }


def suggest_alternatives(student_id: int, course_code: str, term: str | None = None,
                         unavailable_days: list[str] | None = None) -> dict:
    """Show alternate sections first; then eligible alternative courses from the planner."""
    profile = student.get_profile_row(student_id)
    if profile is None:
        return {"error": f"No student with id {student_id}."}
    if profile["status"] != "ACTIVE":
        return {"error": f"Student status is {profile['status']}; course-planning advice is disabled."}
    term_code = terms.resolve_term(term)
    code = "".join((course_code or "").upper().split()).replace("-", "")
    sections = get_sections(term_code, code, include_full=True)["sections"]
    unavailable = normalize_days(unavailable_days)
    section_alternatives = []
    for section in sections:
        available = section["status"] == "OPEN" and section["seats_available"] > 0 and bool(section["meeting_times"])
        respects_days = all(m["day"] not in unavailable for m in section["meeting_times"])
        if available and respects_days:
            section_alternatives.append(section)
    plan = planning.recommend_courses(student_id, term_code)
    course_alternatives = []
    if "error" not in plan:
        course_alternatives = [
            {k: item.get(k) for k in ("code", "name", "credit_hours", "course_type", "why", "left_out_because")}
            for item in plan.get("alternatives_not_chosen", []) if item.get("code") != code
        ]
    return {
        "course_code": code, "term": term_code,
        "available_sections": section_alternatives,
        "full_closed_or_day_blocked_sections": [s for s in sections if s not in section_alternatives],
        "eligible_course_alternatives": course_alternatives,
        "note": "Any replacement course must be rechecked against prerequisites, degree requirements, and credit limits.",
        "schedule_data_is_synthetic": True,
    }


def recommend_conflict_free(student_id: int, term: str | None = None, max_replans: int = 3) -> dict:
    """Recommended plan -> open, non-overlapping sections. If the timetable is infeasible, exclude the course the
    solver blames and re-plan (bounded, like the agent's replanning loop). Read-only: returns a DRAFT."""
    from . import planning  # local import: planning imports this module's siblings

    excluded: list[str] = []
    attempts = []
    for _ in range(max(1, max_replans + 1)):
        plan = planning.recommend_courses(student_id, term, exclude_codes=excluded)
        if "error" in plan:
            return {"success": False, "error": plan["error"], "attempts": attempts}
        codes = [c["code"] for c in plan.get("recommended", [])]
        if not codes:
            return {"success": False, "error": "No recommended courses for this term.", "attempts": attempts}
        built = build_schedule(student_id, plan["term"], codes)
        attempts.append({"courses": codes, "success": bool(built.get("success")),
                         "excluded_after": built.get("repair_course_code")})
        if built.get("success"):
            return {"success": True, "plan": plan, "schedule": built, "excluded_for_timetable": excluded,
                    "sections": {x["course_code"]: int(x["section_id"]) for x in built["assigned_sections"]},
                    "attempts": attempts}
        repair = built.get("repair_course_code")
        if not repair or repair in excluded:
            break
        excluded.append(repair)
    return _greedy_conflict_free(student_id, term, attempts)


def _greedy_conflict_free(student_id: int, term: str | None, attempts: list) -> dict:
    """Fallback: walk the ranked recommendation (then its alternatives) and keep each course only if a
    conflict-free assignment still exists, until the recommended load is reached."""
    from . import planning, registration

    plan = planning.recommend_courses(student_id, term)
    if "error" in plan:
        return {"success": False, "error": plan["error"], "attempts": attempts}
    target_hours = int(plan.get("total_credit_hours") or 0)
    ranked = [c for c in plan.get("recommended", [])] + [c for c in plan.get("alternatives_not_chosen", [])]
    chosen: list[str] = []
    hours = 0
    built = None
    for c in ranked:
        if hours >= target_hours:
            break
        trial = build_schedule(student_id, plan["term"], chosen + [c["code"]])
        if not trial.get("success"):
            continue
        sections = {x["course_code"]: int(x["section_id"]) for x in trial["assigned_sections"]}
        check = registration.validate_registration(student_id, plan["term"], sections)
        if any(e.get("code") in ("MAX_HOURS", "MAX_COURSES", "MAX_UNIVERSITY", "COREQUISITE") for e in check.get("errors", [])):
            continue
        chosen.append(c["code"])
        hours += int(c.get("credit_hours") or 0)
        built = trial
    attempts.append({"courses": chosen, "success": bool(built), "strategy": "greedy"})
    if not built:
        return {"success": False, "error": "No conflict-free combination of open sections was found.", "attempts": attempts}
    return {"success": True, "plan": plan, "schedule": built,
            "excluded_for_timetable": [c["code"] for c in plan.get("recommended", []) if c["code"] not in chosen],
            "sections": {x["course_code"]: int(x["section_id"]) for x in built["assigned_sections"]},
            "attempts": attempts}
