# Academic Advisor

<div align="center">

**Arabic-first, multi-agent academic advising for university students**

[![CI](https://github.com/omarsaber10/Acadamic-Advisor/actions/workflows/ci.yml/badge.svg)](https://github.com/omarsaber10/Acadamic-Advisor/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/API-FastAPI-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![Next.js](https://img.shields.io/badge/Web-Next.js%2014-000000?logo=next.js&logoColor=white)](https://nextjs.org/)
[![PostgreSQL](https://img.shields.io/badge/Database-PostgreSQL%2016-4169E1?logo=postgresql&logoColor=white)](https://www.postgresql.org/)
[![Docker Compose](https://img.shields.io/badge/Runtime-Docker%20Compose-2496ED?logo=docker&logoColor=white)](https://docs.docker.com/compose/)

A practical prototype that combines deterministic academic rules, a LangGraph-style agent supervisor, Arabic RAG over university bylaws, a student-facing Next.js dashboard, and proactive seat monitoring through n8n.

</div>

![Academic Advisor Arabic UI](academic_advisor_arabic_ui_mockup.png)

## Why this project?

Students should not have to translate academic regulations into a sequence of database queries before they can register for courses. Academic Advisor turns that workflow into a single Arabic-first experience: students can ask questions, build a valid schedule, submit exception requests, and subscribe to seat-availability alerts while the system keeps the university rules as the source of truth.

> **Project status:** v10 prototype/demo. The repository includes synthetic students, courses, sections, and bylaws fixtures for local evaluation. It is not production-ready without the security and operational work listed under [Honest limitations](#honest-limitations).

## Highlights

- **Multi-agent advising:** a supervisor routes conversations across Student Profile, Academic Rules, Course Planning, Schedule & Conflict, Exception & Approval, Roadmap, Monitoring, and a general advisor fallback.
- **Rules-first registration:** prerequisites, co-requisites, term availability, earned hours, GPA-based load limits, course counts, seat capacity, and timetable conflicts are validated in a database transaction.
- **Arabic RAG:** searches the included `data/bylaws.txt` corpus and exposes article-aware context to the academic-rules flow.
- **Exception workflow with human approval:** unsupported requests are refused, supported requests are drafted, and only an advisor/admin can approve or reject them.
- **Proactive monitoring:** students can watch a course and receive email or Telegram notifications when seats become available; n8n handles the delivery workflow.
- **Two interfaces:** a complete Next.js frontend plus the original Streamlit interface for quick local exploration.
- **API-first integration:** FastAPI exposes authenticated student, advisor-desk, registration, exception, notification, and n8n-internal endpoints with interactive OpenAPI docs.
- **Test coverage:** deterministic agent, parsing, registration, exception, RAG, monitoring, and service tests are included.

## Architecture

```mermaid
flowchart LR
    Student[Student] --> Web[Next.js Arabic Web UI]
    Advisor[Advisor] --> Web
    Web --> API[FastAPI REST API]
    API --> Graph[Agent Supervisor + Specialist Agents]
    Graph --> Rules[Deterministic Academic Services]
    Graph --> RAG[Bylaws RAG Index]
    API --> DB[(PostgreSQL 16)]
    API --> Hook[n8n Webhook]
    n8n[n8n Monitoring Workflows] --> Hook
    n8n --> Email[Email]
    n8n --> Telegram[Telegram]
    API -. legacy UI .-> Streamlit[Streamlit UI]
```

## Repository layout

```text
.
├── advisor/                 # Agent graph, tools, auth, RAG, and domain services
├── api/                     # FastAPI application and REST routes
├── frontend/                # Next.js 14 Arabic-first frontend
├── data/                    # Bylaws source corpus and generated local index
├── n8n/                     # Importable monitoring workflow definitions
├── scripts/                 # Database, password, index, and monitoring utilities
├── tests/                   # Unit and integration-style tests
├── schema.sql               # PostgreSQL schema
├── seed_*.sql               # Synthetic demo catalog and student data
├── docker-compose.yml       # PostgreSQL, API, Streamlit, Next.js, and n8n
└── *.md                    # Docker, monitoring, LLM, audit, and release notes
```

## Quick start with Docker (recommended)

### 1. Clone and configure

```bash
git clone https://github.com/omarsaber10/Acadamic-Advisor.git
cd Acadamic-Advisor
cp .env.example .env
```

Open `.env` and set at least:

- `API_JWT_SECRET` — a long random secret used to sign access tokens.
- `API_INTERNAL_KEY` — a separate secret for n8n-only internal endpoints.
- An LLM provider/API key if you want model-assisted routing. Set `ADVISOR_LLM_PROVIDER=none` to run with deterministic answers only.

Never commit `.env`, API keys, JWT secrets, or production credentials.

### 2. Start the stack

```bash
docker compose up -d --build
```

Services:

| Service | URL | Purpose |
|---|---:|---|
| Next.js frontend | <http://localhost:3000> | Student and advisor dashboard |
| FastAPI + Swagger | <http://localhost:8000/docs> | REST API and interactive docs |
| Streamlit | <http://localhost:8501> | Legacy/alternative UI |
| n8n | <http://localhost:5678> | Monitoring workflow automation |
| PostgreSQL | `localhost:5433` | Demo database |

The database is initialized automatically on the first run from the schema, seed data, and migrations. To reset the demo database, stop the stack and remove the `advisor_postgres_data` volume; this deletes local demo data.

### 3. Demo accounts

| Role | Username | Password |
|---|---|---|
| Student | `20243002` | `20243002` |
| Advisor desk | `advisor_admin` | `advisor123` |

These are demo credentials only. Change or remove them before any shared or internet-accessible deployment.

### 4. Enable seat monitoring (optional)

Open n8n, create the owner account, import `n8n/advisor_seat_monitoring.workflow.json`, configure the SMTP credential, and activate the workflow. For Telegram linking, also import `n8n/advisor_telegram_link.workflow.json`. The complete contract, webhook paths, and verification commands are documented in [`MONITORING_N8N.md`](MONITORING_N8N.md).

## Local development without Docker

```powershell
python -m pip install -r requirements.txt
Copy-Item .env.example .env
# Edit .env with a local PostgreSQL URL and secrets
python setup_db.py
uvicorn api.main:app --reload --port 8000
```

In a second terminal:

```powershell
cd frontend
npm ci
npm run dev
```

On Windows, `run_app.bat` can launch the Streamlit application after PostgreSQL credentials are configured. See [`DOCKER.md`](DOCKER.md) for container details and [`LLM_RECOMMENDATION.md`](LLM_RECOMMENDATION.md) for provider choices.

## Testing

Run the dependency-light deterministic tests:

```bash
python -m unittest discover -s tests
```

Database-backed tests run when PostgreSQL is reachable and are skipped otherwise. To verify the monitoring demo end to end after enabling n8n:

```bash
python scripts/verify_monitoring.py e2e
```

The GitHub Actions workflow runs the Python test suite and builds the Next.js frontend on every push and pull request.

## Safety and data model notes

- Agent actions do not approve exceptions. Approval is restricted to the authenticated advisor desk.
- Registration writes re-validate constraints inside a transaction and update seat counters atomically.
- n8n internal routes require `X-Internal-Key`; never expose that key in frontend code or workflow exports.
- The included catalog, students, sections, and bylaws fixtures are synthetic/demo data.
- `setup_db.py` recreates prototype tables. Use it only against a disposable demo database.

## Honest limitations

This is an educational prototype, not a turnkey university SIS. It currently has no authoritative registration calendar, attendance data, password reset/MFA, rate limiting, durable signed approvals, production-grade secrets management, or security review. Deadlines and policies that require institutional data are surfaced for reviewer verification rather than guessed by the agent.

## Documentation

- [`DOCKER.md`](DOCKER.md) — container setup and operational notes
- [`MONITORING_N8N.md`](MONITORING_N8N.md) — n8n import, email, Telegram, and verification flow
- [`LLM_RECOMMENDATION.md`](LLM_RECOMMENDATION.md) — model/provider configuration
- [`REGISTRATION_DEMO.md`](REGISTRATION_DEMO.md) — registration walkthrough
- [`AUDIT_AND_CHANGELOG.md`](AUDIT_AND_CHANGELOG.md) — audit notes and change history
- [`CHANGES_v10.md`](CHANGES_v10.md) — v10 feature summary

## Contributing

Issues and pull requests are welcome. Please read [`CONTRIBUTING.md`](CONTRIBUTING.md) before making changes and avoid including real student data, credentials, or institutional bylaws that you are not authorized to publish.

## License

No license file is currently included. Until a license is added, all rights are reserved by the repository owner.
