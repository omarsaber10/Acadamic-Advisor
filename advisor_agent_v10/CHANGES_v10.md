# v10 - review against the proposal and the bylaws, and what changed

Reviewed: `Academic_Advisor_Agentic_AI_Guide_AR.pdf` (proposal), `لائحة_2021_قسم_الهندسة_الكهربية.pdf` (bylaws),
`v5depi` (current project: Streamlit + FastAPI + Next.js) and `academic_advisor_fixed_v5_configured` (previous,
Streamlit only). The two versions share the same agents/services; `v5depi` adds the API, the Next.js frontend and
the v8 seat-alert tables.

## 1. Proposal vs project

| Proposal item | v5 | v10 |
|---|---|---|
| Supervisor / Orchestrator (route, state, confirmation) | ✅ | ✅ + ROADMAP, MONITOR, GENERAL routes |
| Student Profile agent | ✅ | ✅ |
| Academic Rules agent (bylaw RAG, prerequisites, credit limit) | ✅ | ✅ |
| Course Planning: degree_audit, optimize_plan, simulate_delay | ✅ next term only | ✅ + multi-term roadmap |
| Schedule & Conflict: get_sections, detect_conflicts, suggest_alternatives | ✅ | ✅ + bounded replanning for the recommended draft |
| Registration agent (validate → confirm → write) | ⚠️ page/API, not in chat | unchanged by design: writes stay on the Registration page/API after explicit save |
| Approval & Exception agent (human in the loop) | ✅ | ✅ + requests page and advisor desk in the web frontend |
| **4.4 Personalized Graduation Roadmap** | ❌ (fell through to the canned reply) | ✅ `services/roadmap.py`: main plan with summers + alternative without summer courses, target check («3 ترمات»), critical courses, no course before its prerequisite |
| 4.5 Workload (blocked days) | ⚠️ blocked weekdays only | ⚠️ unchanged (no time-of-day windows, no "light vs fast" pair) |
| **4.7 Proactive Monitoring** | ⚠️ tables + endpoints only: no revalidation, no expiry, no e-mail, no re-arm, one alert per section | ✅ see `MONITORING_N8N.md`: chat + page watches, `revalidate_plan` (eligibility, clash with current registration, credit limit), expiry, re-arm, e-mail + Telegram, delivery log, heartbeat, n8n workflows, verification script |
| Scheduler / webhook (guide §2 note, §6.2) | ❌ | ✅ n8n Schedule Trigger every minute + webhook pinged by the API when seats are freed |
| DB: Notifications table, watch periods | ❌ | ✅ `notifications`, `monitoring_runs`, `seat_alert_requests.expires_at` (migration v9) |
| DB: StudentPreferences | ❌ | ❌ preferences are parsed per message only |
| API: plans/simulate, plans/validate | ⚠️ | ✅ `registrations/{term}/validate`, `/recommend`, `/repair`, `students/me/roadmap` |
| API: exceptions POST/GET | ❌ | ✅ GET/cancel (creation stays in chat so the draft → confirm flow is preserved) |
| §9 Evaluation metrics report (validity rate, recall, baseline vs agentic) | ❌ | ❌ still missing: tests exist (143) but there is no metrics report or baseline comparison |

## 2. Bylaws check

Table 5 load bands (main 14-21/14-18/14, summer 5-9/5-8/5, course counts, program-course minimums, max university
courses) match Art. 15 in the code. Field training is summer-only (Art. 36) and summer registration is optional
(Art. 14-د); the roadmap now respects both. Not modelled: registration windows / late registration (Art. 16) and the
10-student minimum for opening a course (Art. 16); watches use a 30-day expiry instead of the official calendar.

## 3. Architecture improvements made

1. **General Advisor agent** (the "LLM doesn't answer" problem). Unmatched questions now go to an LLM agent that
   can call 19 **read-only** tools (profile, transcript, prerequisites, course details, sections, bylaws, roadmap,
   alerts). The student id is injected from the session, so the model cannot read another student. It cannot
   register, submit or approve anything. If the model is down it falls back to the old capabilities message.
2. **LLM fallback** (`ADVISOR_LLM_FALLBACK_*`): a second free model is used automatically on quota/timeout errors.
3. **Roadmap and Monitoring agents** added to the graph with deterministic answers (bilingual templates).
4. **Planner bug fixed**: retakes were listed after program courses, breaking the documented "retakes first" rule
   (two existing tests were failing).
5. **Conflict-free draft builder**: re-plans when the timetable is infeasible and falls back to keeping the highest
   ranked courses that fit, instead of giving up (it failed for 2 of 17 active students before).
6. `setup_db.py` now applies v8 + v9 (v8 was missing, so seat alerts crashed outside Docker); `schema.sql` drops the
   v8/v9 tables so a reset never leaves orphan rows.

## 4. Why the FastAPI frontend did not work, and the fix

| Cause | Effect | Fix |
|---|---|---|
| `api/main.py` never loaded `.env` (Streamlit's `app.py` does) | login → `503 API_JWT_SECRET is not configured` outside Docker | `load_dotenv` before importing `advisor.config` |
| Frontend read `section.id`; API returns `section_id` | section radio buttons broken, save sent an empty registration | new typed client `lib/api.ts` |
| Unhandled API errors had no CORS headers | browser showed only "Failed to fetch" | JSON error middleware inside CORS |
| `setup_db.py` skipped migration v8 | `/seat-alerts` 500 on page load | migrations added |
| Sidebar buttons only changed a highlight; no requests page; no validation/edit/delete; admin could not log in | most features missing | rebuilt as views mirroring the Streamlit pages: Home, Chat (agent trace, confirm/cancel), Registration (live validation, recommended draft, repair conflicts, edit, delete, blocked list), Roadmap, Exception requests, Alerts (e-mail/Telegram, delivery log), Advisor desk + n8n monitoring for `advisor_admin` |
| `NEXT_PUBLIC_API_BASE_URL` set at runtime in Compose | ignored (Next bakes it at build time) | passed as a build arg |

Verified in headless Chrome: student login → roadmap answer in chat → recommended draft → validation → saved
registration → alerts → roadmap → requests; admin login → monitoring panel. No page errors.

## 5. Verification run

- `python -m unittest discover -s tests` → **143 tests OK** (126 existing + 17 new: `test_new_agents.py`, `test_monitoring.py`).
- `npx next build` → type-check and build OK.
- n8n 1.123 + local SMTP catcher: `scripts/verify_monitoring.py e2e` → all 5 steps PASS; SMTP-down case logged FAILED and retried.

## 6. Still to do (suggested order)

1. Evaluation report for §9 (plan validity rate, conflict recall, recovery rate, unauthorized-write rate = 0) with a
   baseline vs agentic comparison; the scripted fake LLM in `tests/test_new_agents.py` is a good harness.
2. Workload agent: time-of-day windows («بعد الظهر») and two alternatives (lighter vs faster).
3. Registration calendar per term (Art. 16) to drive watch expiry and close registration automatically.
4. Persist `StudentPreferences` and LangGraph checkpoints in PostgreSQL (MemorySaver is lost on restart).
