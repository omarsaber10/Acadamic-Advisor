# Academic Advisor — current project update

This file replaces outdated notebook-era update notes. The maintained setup and operating instructions are in `README.md`; the detailed engineering history and known limitations are in `AUDIT_AND_CHANGELOG.md`.

## Current application

The project is a Streamlit application backed by PostgreSQL. Students sign in using the configured student account, then use the chat and registration pages. The chat coordinates the student-profile, academic-rules, planning, schedule/conflict, and exception workflows. The LLM is used only to help route ambiguous requests; user-facing academic explanations are rendered from structured service results.

## Important safety and data boundaries

- GPA, earned hours, prerequisites, credit limits, eligibility, and schedule-conflict checks are determined by application services and database records, not by free-form model calculations.
- Chat messages do not directly register courses. Registration is handled by the dedicated registration page and its validation flow.
- Exception requests require the configured workflow and explicit student confirmation; a pending or draft request is not an approval.
- Timetable, section, capacity, and seat values in the seed data are demonstration fixtures. They are not official university data and must be replaced or verified before real academic advice is based on them.
- Proactive monitoring requires a scheduler or event/webhook and is not presented as an active feature unless that infrastructure is configured.

## Validation

Run the tests from the project root:

```powershell
python -m unittest discover -s tests -v
```

Database-backed tests require a configured PostgreSQL database and are skipped when it is unavailable. Model-provider and full Streamlit browser integration should be checked in the target environment.
