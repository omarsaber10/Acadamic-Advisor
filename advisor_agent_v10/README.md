# Academic Advisor - v10 (Agentic AI, FastAPI + Next.js + n8n)

**What is new in v10** (details in `CHANGES_v10.md`):
- The chat now answers questions that no specialist agent covers (General Advisor agent: LLM + read-only tools).
- Graduation Roadmap (guide 4.4) and Proactive Monitoring (guide 4.7) agents, with e-mail + Telegram via n8n.
- The Next.js frontend works end to end and has every Streamlit feature (plus roadmap, alerts and the advisor desk).
- Four test students have real inboxes for monitoring (see `MONITORING_N8N.md`). LLM choice: `LLM_RECOMMENDATION.md`.

### Quick start (local, no Docker)

```powershell
python -m pip install -r requirements.txt
Copy-Item .env.example .env      # then edit .env: DATABASE_URL, GOOGLE_API_KEY, API_JWT_SECRET, API_INTERNAL_KEY
python setup_db.py               # demo database: schema + data + migrations v6-v9 + bylaws index
uvicorn api.main:app --reload --port 8000          # API  -> http://localhost:8000/docs
cd frontend; npm install; npm run dev              # Web  -> http://localhost:3000
```

Logins: students use their student number as both username and password (e.g. `20243002`); the advisor desk uses
`advisor_admin` / `advisor123`. The Streamlit UI (`run_app.bat`) still works and uses the same agents.

### Quick start (Docker)

`docker compose up -d --build` starts PostgreSQL, the API (8000), Streamlit (8501), Next.js (3000) and n8n (5678).
Then follow `MONITORING_N8N.md` to import and activate the monitoring workflow, and verify it with
`python scripts/verify_monitoring.py e2e`.

### Tests

```powershell
cd tests
python -m unittest discover -s .     # 143 tests; DB-backed ones are skipped if PostgreSQL is not reachable
```

---

## Earlier notes (v5)

Install the dependencies, then create a private `.env` file from the example. In Windows PowerShell:

```powershell
python -m pip install -r requirements.txt
Copy-Item .env.example .env   # first setup only; skip if .env already exists
notepad .env
```

Replace the placeholder `GOOGLE_API_KEY` with your own key (or configure another supported provider). Make sure the local PostgreSQL service is running, then validate/save the PostgreSQL password and create the **demo database only**:

```powershell
python scripts\configure_database.py
python setup_db.py
```

Start the student UI with `run_app.bat` (recommended), or run `python -m streamlit run app.py` from this folder.

## FastAPI backend

The project now includes an API layer for a future React/Next.js frontend and n8n:

```powershell
docker-compose up --build db api web
```

The API is available at `http://localhost:8000/docs` and the transitional Arabic Streamlit UI at `http://localhost:8501`.
The API uses JWT login and keeps the existing deterministic registration and advisor services as the source of truth.
Set `API_JWT_SECRET` and `API_INTERNAL_KEY` in the private `.env`; never put either value in frontend code or an n8n workflow.

The new Arabic `Next.js` frontend is available at `http://localhost:3000`. It matches the dashboard mockup and is intentionally
kept as a separate local frontend. It starts in a safe demo mode until a student logs in through the FastAPI API; this allows
the visual layout and interactions to be reviewed without exposing database data.

Start it with:

```powershell
docker-compose up -d --build frontend
```

For an existing database, apply `migration_v8_seat_alerts.sql` and `migration_v9_monitoring_email.sql` once. Fresh Docker
databases load them automatically. The n8n contract changed in v10: see `MONITORING_N8N.md` (the old v8 paths still work).

Keep `.env` private and do not commit or forward this configured archive. The Docker build context and Git ignore `.env`; Docker Compose reads it as a runtime environment file.

On Windows, double-click `run_app.bat` to start the app. It selects Python 3.11, installs the declared requirements if needed, clears any Windows-level `DATABASE_URL` override, and verifies the credentials in `.env`. If the credentials are missing or rejected, it securely prompts for the local PostgreSQL `postgres` password and saves a URL-encoded `DATABASE_URL` only after a successful test connection. Existing `.env` settings are preserved. Start the app with this launcher rather than running `app.py` directly.

`setup_db.py` DROPS and recreates the prototype tables: use it on a demo database only. It is intentionally not run automatically by the launcher, so existing database records are not overwritten.

## What is in the app
| Page | What it does |
|---|---|
| Login | Students sign in with their student number and password; the account determines the student context. |
| Advisor chat | ONE chat containing Student Profile, Academic Rules, Course Planning, Schedule & Conflict and Exception & Approval agents. The Supervisor routes each message. Normal answers use deterministic, readable response templates; the LLM is used only for ambiguous academic routing. |
| Registration | Not an agent. Drop-downs: term -> requirement group -> course -> section -> *Add*; one-click recommended conflict-free draft; live bylaw validation; *Save*. |
| My requests | The student's exception requests and statuses; cancel a draft/pending request. |
| Advisor desk (demo) | Available to authenticated `admin` users; approve / reject PENDING requests. Agents can never do this. |

Monitoring is implemented through `seat_alert_requests`: the student creates a persistent request through the API, and n8n
notifies only the matching student when availability increases. Telegram requires a one-time account-linking flow before
the first alert; students do not type a Chat ID into every request.

## Registration rules (database + service)
* `registrations` has `UNIQUE (student_id, term)`: a student can never have two registrations for a term. The page offers
  *Edit* or *Remove* once one exists; removing sets status REMOVED and re-registering reuses the same row (revision counter).
* Every save re-validates inside ONE transaction after locking the registration row and the section rows (ascending id):
  ACTIVE status; term open (next main term + following summer); not passed / not in progress; prerequisites (Art. 11-و),
  earned-hours requirement, season/offering list, co-requisites; GPA-band minimum/maximum hours, maximum courses, minimum
  program-course count and maximum university-course count (two in a main term, one in summer); one section per course,
  right term, OPEN, free seat; no time overlap. Summer minimum program-course counts follow Table 5 (two for GPA >= 2.00,
  one for GPA < 2.00). Being close to graduation never reduces the minimum hours automatically.
* Seat counters (`course_sections.enrolled_count`) change in the same transaction; the table's CHECK is the last guard.
* Registrations live in `registrations` / `registration_items`, NOT in `enrollments` (IN_PROGRESS enrollments define the
  "current term" for the whole advisor). Converting them to enrollments at term start is the registrar's job.
* A prerequisite that is still IN PROGRESS gives a *conditional* registration (flagged). Turn off with
  `ALLOW_CONDITIONAL_REGISTRATION=false`.

## Exception & Approval agent (guide section 4.6)
1. Academic Rules searches the bylaws (`search_bylaws`) for the request type.
2. `check_exception_rules` decides from a bylaw-derived table. Allowed paths: credit-load override by ONE course (Art. 15-ج),
   late registration (Art. 16 / Table 6), opening a course below the minimum enrolment (Art. 16-17), one course at another
   university (Art. 18-ش), withdrawal (Art. 20). **Prerequisite waiver and full-section override are refused**: the bylaws
   contain no path, so nothing is drafted or stored.
3. A DRAFT is stored and shown (type, article, approver, courses, your own justification, the student data that will be sent).
4. Only the reply CONFIRM in the very next turn (or the Confirm button) submits it; any other message discards the pending
   confirmation. The write needs a one-time, payload-bound approval (`advisor/approval.py`) that only the human-review node issues.
5. Status is tracked; the human decides on the Advisor desk. An approved Art. 15(c) one-course credit-load exception can
   waive the minimum or maximum hours rule for the exact approved course plan; seat capacity, prerequisites, course counts,
   minimum program-course counts and timetable conflicts remain enforced.
Justifications are never generated: the agent asks the student for the reason and stores their words.

## Tests
```bash
cd tests
python -m unittest test_registration_logic test_exception_logic test_agent_workflows test_parsing test_exception_rendering test_rag
python -m unittest discover -s .
```
The first command runs the deterministic, database-independent checks. Full discovery also runs database-backed schedule, service, tool-wiring and registration tests when the configured PostgreSQL demo database is reachable; otherwise those tests are reported as skipped rather than failing because PostgreSQL is not installed. `test_registration_db.py` exercises the real PostgreSQL constraints and seat counters.

## Honest limits
* No registration calendar, term-week or attendance data exists, so deadlines (late registration week, withdrawal week 10,
  15% outside-credit cap) are listed as "the reviewer verifies", not enforced.
* Section times/capacities are the synthetic demo fixtures.
* Approval grants are in process memory (a production system needs durable, signed approvals, password reset/MFA, rate limiting and a security review).

### Windows PostgreSQL connection setup

Use `run_app.bat`, `start_all.bat`, or `start all.bat` to launch the app. The database setup script validates the PostgreSQL login by connecting directly through psycopg to the built-in `postgres` maintenance database, then saves a URL for the `advisor` database. This check does not require the `advisor` database to exist yet. If validation fails, the script now prints the actual safe PostgreSQL/Python error rather than replacing it with a generic message.
# Acadamic-Advisor
