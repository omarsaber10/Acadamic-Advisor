"""Read-only LangChain tool wrappers used by the specialist agents and the General Advisor agent.

The authenticated student ID is always injected from LangGraph config; the LLM cannot choose another
student. No tool in this notebook writes course registrations.
"""
from __future__ import annotations

import json
from typing import Optional

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool

from .rag.index import search_bylaws as _search_bylaws
from .services import audit, catalog, monitoring, planning, roadmap, rules, schedule, student


def _sid(config: RunnableConfig) -> int:
    try:
        return int(config["configurable"]["student_id"])
    except (KeyError, TypeError, ValueError):
        raise RuntimeError("No student is logged in for this session.")


def _run(fn) -> str:
    """Execute a service and return readable JSON; errors are surfaced, not hidden."""
    try:
        result = fn()
    except Exception as exc:  # noqa: BLE001
        result = {"error": f"{type(exc).__name__}: {exc}"}
    return json.dumps(result, ensure_ascii=False, default=str)


# --- Student Profile Agent tools ---------------------------------------------------------------
@tool
def get_student_profile(config: RunnableConfig) -> str:
    """Get the logged-in student's identity, program, level, GPAs, earned/remaining hours, and term."""
    return _run(lambda: student.get_student_profile(_sid(config)))


@tool
def get_transcript(config: RunnableConfig, term: Optional[str] = None, status: Optional[str] = None) -> str:
    """Get the student's course history grouped by term; optional term/status filters."""
    return _run(lambda: student.get_transcript(_sid(config), term, status))


@tool
def get_academic_status(config: RunnableConfig) -> str:
    """Get academic warning, eligibility for advice, degree-audit summary, and academic standing."""
    return _run(lambda: student.get_academic_status(_sid(config)))


# --- Academic Rules Agent tools ----------------------------------------------------------------
@tool
def search_bylaws(query: str, top_k: int = 4) -> str:
    """Search the 2021 Faculty of Engineering bylaws text and return article-linked passages."""
    return _run(lambda: _search_bylaws(query, top_k))


@tool
def get_credit_limit(config: RunnableConfig, term_type: str = "MAIN") -> str:
    """Return the student's minimum/maximum hours and course-load limits for MAIN or SUMMER."""
    return _run(lambda: student.get_credit_limit(_sid(config), term_type))


@tool
def check_prerequisites(course: str, config: RunnableConfig, term: Optional[str] = None) -> str:
    """Check passed/in-progress prerequisites, earned-hour requirements, and whether the course is offered."""
    return _run(lambda: rules.check_prerequisites(_sid(config), course, term))


@tool
def get_eligible_courses(config: RunnableConfig, term: Optional[str] = None, include_blocked: bool = False) -> str:
    """List eligible, conditional, and optionally blocked courses with reasons from deterministic checks."""
    return _run(lambda: planning.get_eligible_courses(_sid(config), term, include_blocked))


@tool
def search_courses(query: str, config: RunnableConfig, limit: int = 8) -> str:
    """Find a course by English/Arabic title or code; useful to resolve a course name first."""
    return _run(lambda: catalog.search_courses(_sid(config), query, limit))


@tool
def get_course_details(course: str, config: RunnableConfig) -> str:
    """Get course details, program-specific prerequisites, and downstream courses unlocked."""
    return _run(lambda: catalog.get_course_details(_sid(config), course))


# --- Course Planning Agent tools ----------------------------------------------------------------
@tool
def recommend_courses(config: RunnableConfig, term: Optional[str] = None, max_hours: Optional[int] = None) -> str:
    """Recommend a ranked term plan while respecting academic prerequisites and credit-load rules."""
    return _run(lambda: planning.recommend_courses(_sid(config), term, max_hours))


@tool
def get_degree_audit(config: RunnableConfig) -> str:
    """Compare completed courses with all degree requirement groups and report what remains."""
    return _run(lambda: audit.get_degree_audit(_sid(config)))


@tool
def estimate_remaining_semesters(config: RunnableConfig, hours_per_semester: Optional[int] = None) -> str:
    """Estimate remaining semesters, with the caveat that official future offerings may be unavailable."""
    return _run(lambda: audit.estimate_remaining_semesters(_sid(config), hours_per_semester))


@tool
def simulate_delay(course: str, config: RunnableConfig, term: Optional[str] = None) -> str:
    """Compare baseline and what-if plans when the student delays one course; never changes enrollment."""
    return _run(lambda: planning.simulate_delay(_sid(config), course, term))


# --- Schedule & Conflict Agent tools ------------------------------------------------------------
@tool
def get_sections(term: Optional[str] = None, course_code: Optional[str] = None, include_full: bool = True) -> str:
    """List sections, meeting times, capacities, seats, and status for a term."""
    return _run(lambda: schedule.get_sections(term, course_code, include_full))


@tool
def detect_conflicts(term: Optional[str] = None, section_ids: Optional[list[int]] = None,
                      course_codes: Optional[list[str]] = None,
                      unavailable_days: Optional[list[str]] = None) -> str:
    """Find overlapping section meetings and violations of student-unavailable days."""
    return _run(lambda: schedule.detect_conflicts(term, section_ids, course_codes, unavailable_days))


@tool
def suggest_alternatives(course_code: str, config: RunnableConfig, term: Optional[str] = None,
                         unavailable_days: Optional[list[str]] = None) -> str:
    """Suggest open alternative sections and eligible alternative courses, with constraints caveats."""
    return _run(lambda: schedule.suggest_alternatives(_sid(config), course_code, term, unavailable_days))


@tool
def optimize_schedule(config: RunnableConfig, term: Optional[str] = None,
                       course_codes: Optional[list[str]] = None,
                       unavailable_days: Optional[list[str]] = None) -> str:
    """Assign non-overlapping, open sections to a plan. Read-only; it never registers the courses."""
    return _run(lambda: schedule.build_schedule(_sid(config), term, course_codes, unavailable_days))


# --- Graduation roadmap + monitoring (read-only) -------------------------------------------------
@tool
def graduation_roadmap(config: RunnableConfig, include_summers: bool = True, target_terms: Optional[int] = None) -> str:
    """Multi-term graduation roadmap: remaining courses per future term under prerequisites and credit limits."""
    return _run(lambda: roadmap.build_roadmap(_sid(config), include_summers, target_terms))


@tool
def list_seat_alerts(config: RunnableConfig) -> str:
    """List the student's seat-availability watches (course, term, channel, status, last notification)."""
    return _run(lambda: {"watches": monitoring.list_watches(_sid(config))})


ALL_TOOLS = [
    get_student_profile, get_transcript, get_academic_status,
    search_bylaws, get_credit_limit, check_prerequisites, get_eligible_courses,
    search_courses, get_course_details,
    recommend_courses, get_degree_audit, estimate_remaining_semesters, simulate_delay,
    get_sections, detect_conflicts, suggest_alternatives, optimize_schedule,
    graduation_roadmap, list_seat_alerts,
]
