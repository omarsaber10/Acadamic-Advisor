"""Proactive Academic Monitoring Agent (guide section 4.7) - the deterministic half.

The scheduler is NOT here: n8n (or any cron/webhook runner) calls the API every minute.
This module decides WHO must be notified and WHAT to say, so the workflow stays dumb:

    watch (ACTIVE) --seat opens--> revalidate_plan --all checks pass--> due notification
          ^                                                                   |
          |---- section becomes full again (re-armed) <----- mark_sent -------|

Rules implemented
  * A watch stops automatically at expires_at (end of the registration period) -> EXPIRED.
  * A student is notified only when EVERY condition holds: an OPEN section has a free seat, the
    student is still ACTIVE and eligible (prerequisites), not already registered in the course, the
    section does not clash with the student's current registration for that term, and adding the
    course keeps the load within the student's maximum credit hours.
  * After a notification, the watch is silent until the seat situation gets better than what was
    already reported; if every section fills up again the watch is re-armed (guide 4.7 test:
    Full -> Available -> Full -> Available notifies twice, never repeatedly for the same seat).
  * Nothing is ever registered automatically.
"""
from __future__ import annotations

import html
import json

from .. import config, db, terms
from . import registration, rules, schedule, student

CHANNELS = ("EMAIL", "TELEGRAM", "BOTH")
DAY_AR = {"SATURDAY": "السبت", "SUNDAY": "الأحد", "MONDAY": "الاثنين", "TUESDAY": "الثلاثاء",
          "WEDNESDAY": "الأربعاء", "THURSDAY": "الخميس", "FRIDAY": "الجمعة"}


# ---------------------------------------------------------------------------------------------
# watch management (used by the API and by the chat agent)
# ---------------------------------------------------------------------------------------------
def create_watch(student_id: int, course_code: str, term: str | None = None, channel: str = "EMAIL",
                 days_valid: int | None = None) -> dict:
    code = (course_code or "").replace("-", "").replace(" ", "").upper()
    term = (term or terms.next_term()).upper()
    channel = (channel or "EMAIL").upper()
    if channel not in CHANNELS:
        return {"ok": False, "error": f"channel must be one of {', '.join(CHANNELS)}"}
    row = db.fetch_one(
        """SELECT c.code, c.name_en, t.code AS term FROM courses c CROSS JOIN terms t
           WHERE c.code = %(code)s AND t.code = %(term)s AND c.is_active""",
        {"code": code, "term": term},
    )
    if row is None:
        return {"ok": False, "error": "Course or term was not found."}
    contact = db.fetch_one(
        """SELECT s.email, s.status, tga.telegram_chat_id FROM students s
           LEFT JOIN student_telegram_accounts tga ON tga.student_id = s.id AND tga.is_active
           WHERE s.id = %(sid)s""", {"sid": student_id})
    if contact is None:
        return {"ok": False, "error": "Student not found."}
    if contact["status"] != "ACTIVE":
        return {"ok": False, "error": f"Student status is {contact['status']}; monitoring is disabled."}
    if channel in ("EMAIL", "BOTH") and not contact.get("email"):
        return {"ok": False, "error": "No e-mail address is stored for this student."}
    if channel in ("TELEGRAM", "BOTH") and not contact.get("telegram_chat_id"):
        return {"ok": False, "error": "Link your Telegram account before enabling Telegram alerts."}
    days = int(days_valid or config.SEAT_WATCH_DAYS)
    with db.transaction() as cur:
        cur.execute(
            """INSERT INTO seat_alert_requests (student_id, course_code, term, channel, expires_at)
               VALUES (%(sid)s, %(code)s, %(term)s, %(channel)s, now() + make_interval(days => %(days)s))
               ON CONFLICT (student_id, course_code, term)
               DO UPDATE SET channel = EXCLUDED.channel, status = 'ACTIVE', cancelled_at = NULL,
                             expired_at = NULL, expires_at = EXCLUDED.expires_at, last_notified_seats = NULL
               RETURNING id, student_id, course_code, term, channel, status, created_at, expires_at""",
            {"sid": student_id, "code": code, "term": term, "channel": channel, "days": days},
        )
        watch = dict(cur.fetchone())
    seats = current_open_seats(code, term)
    return {"ok": True, "watch": watch, "course_name": row["name_en"], "open_seats_now": seats}


def list_watches(student_id: int) -> list[dict]:
    return db.fetch_all(
        """SELECT r.id, r.course_code, c.name_en AS course_name, r.term, r.channel, r.status, r.created_at,
                  r.expires_at, r.notified_at, r.last_notified_seats, r.last_revalidation
           FROM seat_alert_requests r JOIN courses c ON c.code = r.course_code
           WHERE r.student_id = %(sid)s ORDER BY r.created_at DESC""",
        {"sid": student_id},
    )


def cancel_watch(student_id: int, watch_id: int) -> bool:
    with db.transaction() as cur:
        cur.execute(
            """UPDATE seat_alert_requests SET status = 'CANCELLED', cancelled_at = now()
               WHERE id = %(id)s AND student_id = %(sid)s AND status = 'ACTIVE' RETURNING id""",
            {"id": watch_id, "sid": student_id},
        )
        return cur.fetchone() is not None


def current_open_seats(course_code: str, term: str) -> int:
    row = db.fetch_one(
        """SELECT COALESCE(MAX(capacity - enrolled_count), 0) AS seats FROM course_sections
           WHERE course_code = %(c)s AND term = %(t)s AND status = 'OPEN'""",
        {"c": course_code, "t": term},
    )
    return max(0, int(row["seats"] if row else 0))


# ---------------------------------------------------------------------------------------------
# revalidate_plan (guide 4.7 step 4)
# ---------------------------------------------------------------------------------------------
def revalidate(student_id: int, course_code: str, term: str, section: dict) -> dict:
    checks = []

    def add(name: str, ok: bool, detail: str) -> None:
        checks.append({"name": name, "passed": bool(ok), "detail": detail})

    prof = student.get_profile_row(student_id)
    add("student_active", prof is not None and prof["status"] == "ACTIVE",
        f"status {prof['status'] if prof else 'missing'}")
    pre = rules.check_prerequisites(student_id, course_code, term)
    eligible = bool(pre.get("eligible_now") or pre.get("conditional"))
    add("prerequisites", eligible, "; ".join(pre.get("reasons_not_eligible") or []) or "prerequisites satisfied")

    reg = registration.get_registration(student_id, term)
    held = {c["code"] for c in (reg or {}).get("courses", [])}
    add("not_already_registered", course_code not in held,
        "already registered in this course" if course_code in held else "not registered yet")

    clash = []
    for c in (reg or {}).get("courses", []):
        if c["code"] == course_code:
            continue
        for a in c.get("meeting_times", []):
            for b in section.get("meeting_times", []):
                if a["day"] == b["day"] and schedule._minutes(a["start"]) < schedule._minutes(b["end"]) \
                        and schedule._minutes(b["start"]) < schedule._minutes(a["end"]):
                    clash.append(f"{c['code']} {a['day'].title()} {a['start']}-{a['end']}")
    add("no_timetable_conflict", not clash,
        ("clashes with " + ", ".join(clash)) if clash else "fits the current registration")

    limit = student.get_credit_limit(student_id, terms.term_type(term))
    current_hours = int((reg or {}).get("total_hours") or 0)
    course_hours = int((db.fetch_one("SELECT credit_hours FROM courses WHERE code = %(c)s", {"c": course_code})
                        or {"credit_hours": 0})["credit_hours"])
    max_h = int(limit.get("max_hours") or 0)
    add("credit_limit", "error" in limit or current_hours + course_hours <= max_h,
        f"{current_hours}+{course_hours} of max {max_h} hours")
    return {"ok": all(c["passed"] for c in checks), "checks": checks}


# ---------------------------------------------------------------------------------------------
# what the scheduler calls
# ---------------------------------------------------------------------------------------------
def _expire_and_rearm() -> dict:
    with db.transaction() as cur:
        cur.execute(
            """UPDATE seat_alert_requests SET status = 'EXPIRED', expired_at = now()
               WHERE status = 'ACTIVE' AND expires_at IS NOT NULL AND expires_at <= now() RETURNING id""")
        expired = [r["id"] for r in cur.fetchall()]
        # Re-arm: every section of the course is full/closed again -> the next opening is news again.
        cur.execute(
            """UPDATE seat_alert_requests r SET last_notified_seats = NULL
               WHERE r.status = 'ACTIVE' AND r.last_notified_seats IS NOT NULL
                 AND NOT EXISTS (SELECT 1 FROM course_sections cs
                                 WHERE cs.course_code = r.course_code AND cs.term = r.term
                                   AND cs.status = 'OPEN' AND cs.enrolled_count < cs.capacity)
               RETURNING r.id""")
        rearmed = [r["id"] for r in cur.fetchall()]
    return {"expired": expired, "rearmed": rearmed}


def _fmt_meetings(meetings: list[dict], ar: bool) -> str:
    return "، ".join(f"{DAY_AR.get(m['day'], m['day']) if ar else m['day'].title()} {m['start']}-{m['end']}"
                     for m in meetings) or ("-" if ar else "-")


def render_message(n: dict) -> dict:
    """Bilingual subject/text/HTML that n8n sends as-is."""
    course = f"{n['course_code']} - {n['course_name']}"
    sections_ar = "\n".join(f"• شعبة {s['section_code']}: {s['seats_available']} مقعد متاح - {_fmt_meetings(s['meeting_times'], True)}"
                            for s in n["sections"])
    sections_en = "\n".join(f"• Section {s['section_code']}: {s['seats_available']} seat(s) - {_fmt_meetings(s['meeting_times'], False)}"
                            for s in n["sections"])
    link = config.APP_PUBLIC_URL.rstrip("/")
    subject = f"مقعد متاح في {n['course_code']} | Seat available in {n['course_code']} ({n['term_label']})"
    text = (f"أهلًا {n['full_name']}،\n\nاتفتح مكان في المقرر {course} لفصل {n['term_label']}، "
            f"وتأكدنا إنه مناسب لجدولك الحالي وحد الساعات والمتطلبات السابقة:\n{sections_ar}\n\n"
            f"لم يتم تسجيلك تلقائيًا. لو عايز تسجل ادخل على صفحة التسجيل: {link}\n"
            f"لإيقاف التنبيه ألغِه من صفحة التنبيهات.\n\n---\n"
            f"Hello {n['full_name']},\nA seat opened in {course} for {n['term_label']}. It passed the checks against your "
            f"current timetable, credit limit and prerequisites:\n{sections_en}\n\nYou were NOT registered automatically. "
            f"Register here: {link}\n\nRequest #{n['request_id']}")
    rows = "".join(
        f"<tr><td style='padding:6px 10px;border:1px solid #e3e9f1'>{html.escape(s['section_code'])}</td>"
        f"<td style='padding:6px 10px;border:1px solid #e3e9f1'>{s['seats_available']}</td>"
        f"<td style='padding:6px 10px;border:1px solid #e3e9f1'>{html.escape(_fmt_meetings(s['meeting_times'], True))}</td></tr>"
        for s in n["sections"])
    body_html = (
        "<div dir='rtl' style='font-family:Tahoma,Arial,sans-serif;color:#15233c;max-width:560px'>"
        f"<h2 style='color:#071c45'>🎓 مقعد متاح في {html.escape(course)}</h2>"
        f"<p>أهلًا {html.escape(n['full_name'])}، اتفتح مكان في المقرر لفصل <b>{html.escape(n['term_label'])}</b> "
        "وتأكدنا إنه مناسب لجدولك الحالي وحد الساعات والمتطلبات السابقة.</p>"
        "<table style='border-collapse:collapse'><tr><th style='padding:6px 10px;border:1px solid #e3e9f1'>الشعبة</th>"
        "<th style='padding:6px 10px;border:1px solid #e3e9f1'>المقاعد</th><th style='padding:6px 10px;border:1px solid #e3e9f1'>المواعيد</th></tr>"
        f"{rows}</table>"
        "<p><b>لم يتم تسجيلك تلقائيًا.</b> لو عايز تسجل ادخل على "
        f"<a href='{html.escape(link)}'>صفحة التسجيل</a>.</p>"
        f"<p style='color:#748198;font-size:12px'>Request #{n['request_id']} · Academic Advisor monitoring</p></div>")
    return {"subject": subject, "text": text, "html": body_html,
            "telegram_text": f"🎓 مقعد متاح في {course} ({n['term_label']})\n{sections_ar}\n\nلم يتم تسجيلك تلقائيًا."}


def due_notifications(record_run: bool = True, source: str = "n8n") -> dict:
    """One entry per watch that must be notified now (all conditions verified)."""
    housekeeping = _expire_and_rearm()
    rows = db.fetch_all(
        """SELECT r.id AS request_id, r.student_id, s.student_number, s.full_name, s.email, r.channel,
                  tga.telegram_chat_id, r.course_code, c.name_en AS course_name, r.term, r.last_notified_seats,
                  r.expires_at
           FROM seat_alert_requests r
           JOIN students s ON s.id = r.student_id
           JOIN courses c ON c.code = r.course_code
           LEFT JOIN student_telegram_accounts tga ON tga.student_id = r.student_id AND tga.is_active
           WHERE r.status = 'ACTIVE'
             AND EXISTS (SELECT 1 FROM course_sections cs WHERE cs.course_code = r.course_code AND cs.term = r.term
                           AND cs.status = 'OPEN' AND cs.enrolled_count < cs.capacity)
           ORDER BY r.id""")
    out, skipped = [], []
    for r in rows:
        sections = [s for s in schedule._section_rows(r["term"])
                    if s["course_code"] == r["course_code"] and s["status"] == "OPEN" and int(s["seats_available"]) > 0]
        valid, reasons = [], []
        for sec in sections:
            check = revalidate(r["student_id"], r["course_code"], r["term"], sec)
            if check["ok"]:
                valid.append(sec)
            else:
                reasons.append({"section": sec["section_code"],
                                "failed": [c for c in check["checks"] if not c["passed"]]})
        summary = {"checked_at": "now", "valid_sections": [s["section_code"] for s in valid], "rejected": reasons}
        db_seats = max((int(s["seats_available"]) for s in valid), default=0)
        with db.transaction() as cur:
            cur.execute("UPDATE seat_alert_requests SET last_revalidation = %(v)s WHERE id = %(id)s",
                        {"v": json.dumps(summary, ensure_ascii=False), "id": r["request_id"]})
        if not valid:
            skipped.append({"request_id": r["request_id"], "reason": "revalidation failed", "details": reasons})
            continue
        if r["last_notified_seats"] is not None and db_seats <= int(r["last_notified_seats"]):
            skipped.append({"request_id": r["request_id"], "reason": "already notified for this opening"})
            continue
        n = {
            "request_id": r["request_id"], "student_id": r["student_id"], "student_number": r["student_number"],
            "full_name": r["full_name"], "email": r["email"], "telegram_chat_id": r["telegram_chat_id"],
            "channel": r["channel"],
            "send_email": r["channel"] in ("EMAIL", "BOTH") and bool(r["email"]),
            "send_telegram": r["channel"] in ("TELEGRAM", "BOTH") and bool(r["telegram_chat_id"]),
            "course_code": r["course_code"], "course_name": r["course_name"], "term": r["term"],
            "term_label": terms.term_label(r["term"]), "seats_available": db_seats,
            "sections": [{"section_id": s["section_id"], "section_code": s["section_code"],
                          "seats_available": int(s["seats_available"]), "capacity": s["capacity"],
                          "meeting_times": s["meeting_times"]} for s in valid],
        }
        n.update(render_message(n))
        out.append(n)
    if record_run:
        with db.transaction() as cur:
            cur.execute("INSERT INTO monitoring_runs (source, due_count) VALUES (%(s)s, %(n)s)",
                        {"s": source[:40], "n": len(out)})
    return {"notifications": out, "skipped": skipped, **housekeeping}


def mark_sent(request_id: int, seats_available: int, channel: str = "EMAIL", recipient: str | None = None,
              subject: str | None = None, body: str | None = None, ok: bool = True, error: str | None = None) -> bool:
    channel = channel.upper()
    with db.transaction() as cur:
        cur.execute("SELECT student_id FROM seat_alert_requests WHERE id = %(id)s", {"id": request_id})
        row = cur.fetchone()
        if row is None:
            return False
        cur.execute(
            """INSERT INTO notifications (student_id, seat_alert_id, channel, recipient, subject, body,
                                          seats_available, status, error)
               VALUES (%(sid)s, %(id)s, %(ch)s, %(to)s, %(sub)s, %(body)s, %(seats)s, %(st)s, %(err)s)""",
            {"sid": row["student_id"], "id": request_id, "ch": channel, "to": recipient, "sub": subject,
             "body": body, "seats": seats_available, "st": "SENT" if ok else "FAILED", "err": error})
        if ok:
            cur.execute(
                """UPDATE seat_alert_requests
                   SET last_notified_seats = %(seats)s, last_notified_at = now(), notified_at = now()
                   WHERE id = %(id)s AND status = 'ACTIVE'""",
                {"id": request_id, "seats": seats_available})
    return True


def status() -> dict:
    """Everything needed to prove the n8n workflow is alive and doing its job."""
    last = db.fetch_one("SELECT created_at, source, due_count FROM monitoring_runs ORDER BY id DESC LIMIT 1")
    age = db.fetch_one("SELECT EXTRACT(EPOCH FROM (now() - max(created_at)))::int AS s FROM monitoring_runs")
    counts = db.fetch_all("SELECT status, count(*)::int AS n FROM seat_alert_requests GROUP BY status")
    sent = db.fetch_all(
        """SELECT n.id, n.created_at, n.channel, n.recipient, n.status, n.error, n.subject, s.student_number
           FROM notifications n JOIN students s ON s.id = n.student_id ORDER BY n.id DESC LIMIT 20""")
    runs_last_hour = db.fetch_one("SELECT count(*)::int AS n FROM monitoring_runs WHERE created_at > now() - interval '1 hour'")
    seconds = age["s"] if age else None
    healthy = seconds is not None and seconds <= config.MONITORING_STALE_SECONDS
    return {
        "scheduler_healthy": healthy,
        "last_poll": last, "seconds_since_last_poll": seconds,
        "polls_last_hour": runs_last_hour["n"] if runs_last_hour else 0,
        "stale_after_seconds": config.MONITORING_STALE_SECONDS,
        "watches_by_status": {r["status"]: r["n"] for r in counts},
        "recent_notifications": sent,
        "hint": None if healthy else "No poll recently: is the n8n workflow active and can it reach the API?",
    }


def notifications_for(student_id: int, limit: int = 20) -> list[dict]:
    return db.fetch_all(
        """SELECT id, created_at, channel, recipient, subject, status, error, seat_alert_id
           FROM notifications WHERE student_id = %(sid)s ORDER BY id DESC LIMIT %(n)s""",
        {"sid": student_id, "n": limit})
