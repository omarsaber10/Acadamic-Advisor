# Proactive Monitoring with n8n (guide section 4.7)

> «شعبة AI مليانة. لو اتفتح مكان مناسب مع جدولي الحالي بلغني عشان أقرر أسجل.»

## 1. How it works

```
Student (chat or Alerts page)                 FastAPI + PostgreSQL                         n8n
──────────────────────────────                ─────────────────────                        ───
"بلغني لو اتفتح مكان في CCE452"  ──► Monitoring agent: check_prerequisites,
                                      check_seats, create watch (expires
                                      at the end of the registration period)
                                                    │
         registration removed / seats freed ──► API pings n8n webhook ───────────►  Webhook trigger ─┐
                                                                                   Every 1 minute ───┤
                                                    ◄── GET /internal/monitoring/due ◄───────────────┘
                                      expire old watches, re-arm full ones,
                                      revalidate_plan for every open section:
                                        • student ACTIVE  • prerequisites
                                        • not already registered
                                        • no clash with current registration
                                        • credit limit not exceeded
                                      return ready-made subject/HTML/Telegram text
                                                    │
                                                    └──────────────────────────────►  Send email (SMTP/Gmail)
                                                                                      Send Telegram (optional)
                                      notifications log, watch marked  ◄── POST /internal/monitoring/{id}/delivered
                                      (SENT or FAILED + error)
```

Nothing is ever registered automatically. A failed send is logged as `FAILED` and retried on the next poll.
After a notification, the same opening is not e-mailed again; when every section fills up again the watch is
re-armed, so the next opening produces a new alert (the guide's Full → Available → Full → Available test).

## 2. Setup with Docker (recommended)

1. `.env`: set `API_JWT_SECRET`, `API_INTERNAL_KEY` (a long random string), and for testing `ADVISOR_DEMO_MODE=true`.
2. `docker compose up -d --build` (the compose file now contains an `n8n` service on port 5678).
   If you already had a database volume, apply the new migration once:
   `docker compose exec -T db psql -U postgres -d advisor < migration_v9_monitoring_email.sql`
3. Open http://localhost:5678 and create the n8n owner account.
4. **Credentials → Add → SMTP** (name it `Advisor SMTP`). For Gmail:
   - Turn on 2-Step Verification on the Gmail account, then create an **App password** (Google Account → Security → App passwords).
   - Host `smtp.gmail.com`, Port `465`, SSL/TLS on, User = the Gmail address, Password = the 16-character app password.
5. **Workflows → Import from file** → `n8n/advisor_seat_monitoring.workflow.json`.
6. Open the **Config** node and set:
   - `apiUrl` = `http://api:8000` (Docker) or `http://host.docker.internal:8000` / `http://localhost:8000` (local API)
   - `internalKey` = the same value as `API_INTERNAL_KEY` in `.env`
   - `fromEmail` = `Academic Advisor <your.gmail@gmail.com>` (must be the SMTP account)
7. Open the **Send email** node and select the `Advisor SMTP` credential. (Telegram is optional: if you do not use it, leave
   the Telegram nodes; they only run for students who linked Telegram.)
8. Click **Active** (top right). n8n now polls every minute and also listens on `/webhook/advisor-seat-event`.

Without Docker: run n8n with `npx n8n` (Node 20-22 for n8n 1.x, Node 24 for n8n 2.x), use `apiUrl=http://localhost:8000`,
and put `N8N_SEAT_EVENT_WEBHOOK_URL=http://localhost:5678/webhook/advisor-seat-event` in `.env`.

## 3. How to check that it works (three levels)

**Level 1 - is n8n alive?** Every poll writes a heartbeat.
- Log in as `advisor_admin` / `advisor123` → **مراقبة n8n**: green = polled within the last 3 minutes, plus the last 20 deliveries.
- Or: `python scripts/verify_monitoring.py check`

**Level 2 - full automatic test** (needs `ADVISOR_DEMO_MODE=true`, the workflow active, SMTP configured):

```
python scripts/verify_monitoring.py e2e --webhook http://localhost:5678/webhook/advisor-seat-event
```

It uses student `20243002` (e-mail **aa1714520@gmail.com**) and course `CCE452`:

| step | what the script does | expected result |
|---|---|---|
| 1 | fills every CCE452 section, sends «بلغني لو اتفتح مكان في CCE452» to the chat | Monitoring agent creates an EMAIL watch |
| 2 | waits 70 s | no e-mail (course is full) |
| 3 | frees 1 seat, pings the webhook | n8n sends ONE e-mail and reports `SENT` |
| 4 | waits 70 s | no duplicate for the same opening |
| 5 | fills the course again, waits, frees 1 seat | a SECOND e-mail (watch re-armed) |
| 6 | restores the seat counts, cancels the test watch | database back as before |

Every step prints `PASS`/`FAIL`. Use `--student 20253001` (omar789shoman@gmail.com), `--student 20223003`
(eng.omar.saber.ali@gmail.com) to test other inboxes; `20214002` (yousefey55@gmail.com) is an ICE student, so use
`--course ICE472` for that one.

**Level 3 - the inbox**: two e-mails titled «مقعد متاح في CCE452 | Seat available in CCE452». Check Spam the first time.

This exact procedure was run during development against n8n 1.123 with a local SMTP catcher: all five steps passed, and
stopping the SMTP server produced a `FAILED` row (`ECONNREFUSED`) that was retried successfully on the next poll.

## 4. Test inboxes in the dataset

| Student | Name | Program | E-mail |
|---|---|---|---|
| 20243002 | ياسين هشام عبد الرحمن | CCE | aa1714520@gmail.com |
| 20253001 | ملك رضا السعيد | CCE | omar789shoman@gmail.com |
| 20214002 | هاجر عماد إسماعيل | ICE | yousefey55@gmail.com |
| 20223003 | مصطفى عادل فتحي | CCE | eng.omar.saber.ali@gmail.com |

The four students were chosen at random among ACTIVE students. All other students keep generated addresses on the
reserved `example.edu` domain, so a misconfigured workflow can never e-mail a real stranger. Passwords = student number.

## 5. Troubleshooting

| Symptom | Fix |
|---|---|
| Admin page red, "No poll recently" | Workflow not Active, or `apiUrl` wrong (inside Docker use `http://api:8000`, not localhost). |
| n8n execution error 401 on *Get due alerts* | `internalKey` in the Config node ≠ `API_INTERNAL_KEY`. |
| Deliveries logged `FAILED` with `535` | Gmail rejected the login: use an App password, not the normal password. |
| Nothing due although seats are free | The watch failed revalidation: see `last_revalidation` in `GET /api/v1/seat-alerts` (clash, credit limit, prerequisites). |
| `verify_monitoring.py` says demo mode is off | Set `ADVISOR_DEMO_MODE=true` and restart the API. Turn it off again afterwards. |

## 6. API used by n8n (header `X-Internal-Key`)

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/v1/internal/monitoring/due?source=n8n` | expire/re-arm/revalidate, return ready-to-send alerts, record heartbeat |
| POST | `/api/v1/internal/monitoring/{id}/delivered` | `{channel, seats_available, recipient, subject, ok, error}` |
| GET | `/api/v1/internal/monitoring/status` | heartbeat age, watches by status, last 20 deliveries |
| POST | `/api/v1/telegram/complete-link` | used by `n8n/advisor_telegram_link.workflow.json` |
| POST | `/api/v1/internal/demo/sections/{term}/{course}` | demo only: `{"action":"fill"|"free"|"set"}` |
