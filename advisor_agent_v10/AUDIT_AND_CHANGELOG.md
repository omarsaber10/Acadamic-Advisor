# Requirement audit and implementation change log

## 1. What existed in the supplied notebook before this update

The existing notebook already contained meaningful project logic: PostgreSQL schema v4, the catalog and synthetic student seed records, transcript/profile and credit-limit queries, prerequisite-aware eligibility, course recommendations, a degree audit, estimated remaining semesters, Arabic bylaws retrieval, and a LangGraph-based assistant.

The main architectural limitation was that the graph treated the application as one tool-calling assistant rather than distinct workflow stages. The database also had no `Sections` or `MeetingTimes` data, so the system could recommend courses but could not check actual section overlap, seat capacity, or alternative meeting times. There was no schedule repair loop or a deterministic workflow trace for the four-agent plan in the new guide.

## 2. PDF requirements relevant to the four agents

| Guide requirement | Status in this revision | Implementation |
|---|---|---|
| Student Profile: `get_profile`, transcript, academic status | Implemented | Profile node loads profile, transcript, GPA/status, earned/in-progress/remaining hours and degree-audit context. |
| Academic Rules: policy retrieval, prerequisite checks, credit limit | Implemented | Rules node uses bylaw RAG plus deterministic prerequisite, offering, earned-hour and load checks. |
| Course Planning: `degree_audit`, `optimize_plan`, what-if delay | Implemented for in-scope prototype | Existing degree audit/recommendation retained; selected plans are validated; delay simulation compares baseline and scenario plans and reports uncertainty. |
| Schedule & Conflict: `get_sections`, `detect_conflicts`, `suggest_alternatives` | Implemented | New section/time queries and overlap/seat/day-availability checks. |
| Shared LangGraph state, specialist nodes and conditional paths | Implemented | Supervisor, Profile, Rules, Planning, Schedule and Response graph nodes share request, academic data, preferences, results, errors, retry count and trace. |
| Error recovery / bounded replanning | Implemented | An infeasible timetable can exclude one repair candidate and rerun planning once; retry count is bounded to prevent a loop. |
| Test deliberately missing prerequisite | Implemented as test | Deterministic test verifies the rule result blocks or conditions a course with unmet prerequisite. |
| Test timetable collision and alternative section | Implemented as test | The seeded CCE452/S1 and CCE442/S1 meetings collide; CCE442/S2 is a non-conflicting alternative. |
| Full section is not treated as available | Implemented as test | CCE452/S2 is intentionally seeded at capacity; the schedule solver filters it out. |
| Do not fabricate sections/seats; expose uncertainty | Implemented | Schedule output prominently marks fixture data as synthetic and explains when no feasible assignment exists. What-if delay is not converted into a fabricated exact graduation date. |
| Evaluation/test suite and trace | Partially implemented | Automated service/tool/schedule tests and a fake-LLM graph smoke test are included. Run the notebook test cell to obtain actual DB-backed results. A separate benchmark report for every paper-style metric still needs executed test results and broader test cases. |

## 3. Files and logic changed

### Notebook orchestration

- Replaced the original single-agent graph with distinct Supervisor, Student Profile, Academic Rules, Course Planning, Schedule & Conflict, and Response nodes.
- Added shared workflow state: intent, goal, student context, transcript/status, policy/rule results, requested courses, blocked weekdays, plan/schedule outputs, errors, retry count and trace.
- Added conditional routing: profile/policy/prerequisite questions can finish after rules; planning/schedule/what-if requests go through the planner and schedule checker.
- Added a bounded replanning edge. If no feasible timetable is found, a candidate can be excluded and the plan recomputed once; the system reports any remaining infeasibility instead of retrying indefinitely.
- The model handles ambiguous routing and prose; hard academic and time constraints use deterministic Python/database code.
- Changed demo cells to be opt-in and converted the interactive loop into a function definition so “Run All” does not trigger paid API calls or block waiting for input.
- Made PostgreSQL database creation idempotent at notebook setup and corrected the old test shim's mismatched sandbox port to the notebook's PostgreSQL endpoint.

### Python services

- Added `advisor/services/rules.py`: course-code/name resolution, ambiguity handling, passed/in-progress prerequisite checks, co-requisite reporting, earned-hour thresholds, course-season/offering check, already-passed detection, and reason fields.
- Added `advisor/services/schedule.py`: section lookup, overlap detection, unavailable weekday filtering, seat availability, alternative sections/courses and a backtracking section assignment solver.
- Extended `advisor/services/student.py` with a focused academic status snapshot.
- Extended `advisor/services/planning.py` with selected-course-set validation and what-if delay simulation; existing recommendation/audit logic is retained.
- Reworked `advisor/tools.py` into 17 read-only wrappers that take student identity from graph configuration rather than asking the model to choose a student. No wrapper writes enrollment data.

### Database and seed data

- Upgraded the complete reset schema to v5.
- Added `course_sections` (term, course, section code, capacity/enrolled counts, status, instructor) and `section_meeting_times` (weekday, start/end, type).
- Added nullable `enrollments.section_id` to relate future enrollments to a section. It remains null for existing demo rows, and this version does not perform registration.
- Added demo terms and upcoming-term offering rows so the new timetable services have something to query.
- Added deterministic section fixtures for collision/full-seat tests.
- Left the bylaw text and course catalog rows as supplied; the new table's section times and capacities are **not** bylaw data and are not official university scheduling data.

### Tests

- Updated tool wrapper wiring checks for all 17 wrappers.
- Added schedule tests for deliberate conflicts, successful alternative-section repair, full seats, unavailable weekdays, and unmet prerequisites.
- Added a fake-LLM graph smoke test for profile route/shared state/tracing.
- Existing transcript, GPA, credit-limit, catalog, degree-audit and bylaw retrieval tests remain included.

## 4. Important remaining gaps — intentionally out of current scope

- **Official timetable data is not supplied.** The generated `course_sections`, `section_meeting_times`, `course_offerings`, capacities and seat counts only support deterministic demos/tests. Replace them with university-authoritative sections before advising on real schedules.
- **Course registration remains unimplemented.** There is no write tool/node, no add/drop transaction, no final confirmation checkpoint, no concurrency/seat revalidation at write time, and no claim that a student is registered.
- **Exception requests and approval status are not implemented.** The Rules node does not grant exceptions to prerequisites.
- **Proactive monitoring and notifications are not implemented.** These require persistent watch requests plus a scheduler/event/webhook, as the guide explains.
- Multi-semester roadmap and personalized workload optimization remain for later, as requested.
- A production identity/authorization service, API layer, formal audit log and security review remain needed. The notebook's synthetic student number is a demo selector, not production login/authentication.
- The bylaw seed/schema contain pre-existing assumptions expressly called out in the supplied SQL (for example, GPA basis for load bands and some retake caps). This update does not silently replace those assumptions; confirm them against the official bylaw interpretation.

## 5. Running and validating

Run all notebook setup/data-load/index cells, then run the test cell. The test suite requires the notebook's PostgreSQL database and Python dependencies. The editing container did not have PostgreSQL, Psycopg or LangGraph installed, so only Python source compilation and notebook/payload validation could be performed in this environment; a full database-backed run must be completed in Colab or your configured PostgreSQL environment.

`schema.sql` drops and recreates project tables; do not run it on a populated real database unless you intend to replace that data. If preserving an existing v4 database, review/use `migration_v5_sections.sql` instead and back up first. It adds the new schema and synthetic section fixtures without rebuilding student/course data.

## 6. Database file clarification

The uploads included the notebook, the bylaw text, a course-catalog seed SQL file, and the pasted schema. No standalone PostgreSQL backup/dump (`.dump`, `.backup`, or full database export) was present. The notebook's embedded synthetic database seed was sufficient to update the repeatable demo project. A real exported database is only needed if this work must be reconciled against data not represented in the notebook seed.


## 2026-11-18 — Registration load rules and demo scheduling

- Enforced the Table 5 summer cap of one university-requirement course in the load-limit service and registration validation.
- Corrected summer minimum program-course counts: two for GPA bands at or above 2.00, one below 2.00. Added idempotent `migration_v7_load_rules_demo.sql` for existing PostgreSQL volumes.
- Removed the automatic graduation-proximity reduction of the minimum credit load from planning and registration. A below-minimum plan now requires a one-course Art. 15(c) exception that is reviewed by the human authority and bound to the exact term, selected courses, planned hours, and statutory minimum.
- Kept prerequisite, seat, course-count, minimum-program-course, and timetable-conflict checks active even when a credit-load exception is approved.
- Corrected next-registration-term calculation so the next main term is followed by its summer term.
- Added a Registration-page action that searches for conflict-free, open, seat-available alternatives for the selected courses. It changes only the draft section choices; the student must review and save after all rule checks pass. Added a second one-click smoke-test action that loads a bylaw-compliant recommended course plan and conflict-free sections into an unsaved draft.
- The seeded `CCE452/S1` + `CCE442/S1` clash remains a deliberate negative test. The database also includes the conflict-free `CCE442/S2` alternative.
- Verification in this environment: Python compilation succeeded; 50 pure logic, exception, parsing, workflow and RAG unit tests passed. Docker/PostgreSQL/Gemini runtime integration was not available here, so the database migration, actual Docker startup, and API-key validity still need to be confirmed on the user's machine.

## 2026-12-02 — Chat correctness, answer quality and regression hardening

This addendum supersedes the earlier orchestration note that the LLM writes the final explanation. The LLM is now used only as a routing aid for ambiguous academic requests. All user-facing answers are rendered from verified service results using deterministic English/Arabic templates.

- Replaced raw-JSON fallback replies and free-form final generation with structured templates for academic profile/credit limits, course prerequisites, bylaw excerpts, course plans, timetable results, what-if comparisons, registration status and exception workflows.
- Kept academic calculations and policy decisions in deterministic services. The response layer labels uncertain or synthetic timetable data and does not invent future-term availability or exact graduation-delay estimates.
- Tightened intent classification so greetings and unrelated questions do not turn into course recommendations. Credit-load questions and common GPA/earned-hours variants are routed to the profile service. “Can I register/enroll for COURSE?” is treated as an eligibility question; imperative requests such as “register me for COURSE” still direct students to the Registration page.
- Added conditional graph entry paths: greetings/unrelated messages skip student/profile database reads; policy-only queries skip the profile read; exception-status queries and confirmation/cancellation turns enter their dedicated nodes directly.
- Fixed exception multi-turn state handling. A response to a request for justification is accepted only when it looks like the requested field, unrelated questions are routed normally, and a draft is invalidated in storage when the student moves to another request. Confirmation remains exact and applies only to the immediately preceding draft.
- Replaced raw internal error details in chat/login/database readiness messages with safe user-facing explanations and server-side logging. The chat UI refreshes its confirmation state from the graph after a failed turn.
- Made database-dependent integration tests skip when the configured PostgreSQL demo database is unavailable, and fixed the fake-LangChain import-order issue in the tool-wiring tests.
- Added regression coverage for formatted answers, eligibility-vs-registration routing, profile-question variants, no-random-planning greetings, exception follow-up handling, stale draft cancellation, Arabic response placeholders, course-code-only follow-ups, registration-help phrasing and numeric credit-load questions.
- Sanitized database setup and reviewer error messages so raw driver exceptions are not displayed in the app or launcher.
- Fixed first-run database credential validation: the launcher now tests the PostgreSQL credentials against the `postgres` maintenance database, so it can succeed before the `advisor` database is created by `setup_db.py`.

Verification in this environment: Python compilation succeeded; full test discovery completed successfully with 126 tests, 76 passing and 50 skipped because PostgreSQL / the real LangChain integration dependencies are not installed in this environment. Real database, model API and Streamlit browser verification still need to be completed in the configured project environment.
