"""Term helpers.  The schema has no 'current term' flag and no row for next semester, so both
are derived here:  current = the term that has IN_PROGRESS enrollments (else the latest term);
next = the following term in the FALL -> SPRING -> SUMMER -> FALL cycle (computed, so it works
even when the terms table has no row for it yet)."""
from __future__ import annotations

from . import db

_SEASON_ORDER = ["FALL", "SPRING", "SUMMER"]


def split_term(code: str) -> tuple[int, str]:
    year, season = code.split("-")
    return int(year), season.upper()


def next_term_code(code: str, include_summer: bool = False) -> str:
    """'2026-FALL' -> '2026-SPRING' -> '2026-SUMMER' -> '2027-FALL'. The code is the ACADEMIC year (2026 = Fall 2026 + Spring 2027 + Summer 2027)."""
    year, season = split_term(code)
    if season == "FALL":
        return f"{year}-SPRING"
    if season == "SPRING":
        return f"{year}-SUMMER" if include_summer else f"{year + 1}-FALL"
    return f"{year + 1}-FALL"


def term_label(code: str) -> str:
    """'2026-SPRING' -> 'Spring 2027' (calendar year). Fall belongs to the academic year's first calendar year."""
    year, season = split_term(code)
    return f"Fall {year}" if season == "FALL" else f"{season.title()} {year + 1}"


def term_season(code: str) -> str:
    return split_term(code)[1]


def term_type(code: str) -> str:
    """Map a term code to the 'MAIN' / 'SUMMER' wording used by gpa_credit_limits."""
    return "SUMMER" if term_season(code) == "SUMMER" else "MAIN"


def current_term() -> str:
    row = db.fetch_one(
        """SELECT e.term FROM enrollments e JOIN terms t ON t.code = e.term
           WHERE e.status = 'IN_PROGRESS' ORDER BY t.seq DESC LIMIT 1"""
    )
    if row:
        return row["term"]
    row = db.fetch_one("SELECT code FROM terms ORDER BY seq DESC LIMIT 1")
    return row["code"] if row else ""


def next_term(include_summer: bool = False) -> str:
    return next_term_code(current_term(), include_summer)


def resolve_term(term: str | None, include_summer: bool = False) -> str:
    """None / 'next' -> next term; 'current' -> current term; otherwise the code as given."""
    if term is None or term.lower() == "next":
        return next_term(include_summer)
    if term.lower() == "current":
        return current_term()
    return term.upper()
