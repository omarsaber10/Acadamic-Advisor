"""Prove that the n8n seat-monitoring workflow works end to end (guide section 4.7).

It drives the REAL system - FastAPI + PostgreSQL + your running n8n workflow + your SMTP/Gmail account -
and checks the outcome from the API's delivery log. Python standard library only.

Requirements on the API side (.env):  ADVISOR_DEMO_MODE=true   (enables the demo seat controls)
Requirements on the n8n side:         the "Academic Advisor - Seat monitoring" workflow is ACTIVE

    python scripts/verify_monitoring.py check
        Health only: API up? n8n polled recently? last deliveries.

    python scripts/verify_monitoring.py e2e
        Full scenario with student 20243002 (e-mail aa1714520@gmail.com) and course CCE452:
          1. course made FULL, watch created through the chat ("بلغني لو اتفتح مكان في CCE452")
          2. nothing is sent while the course is full
          3. one seat freed  -> n8n must send exactly ONE e-mail and report it back      (PASS = SENT row)
          4. next poll       -> no duplicate e-mail for the same opening
          5. FULL again then a seat frees again -> a SECOND e-mail (re-armed watch)
          6. seat counts restored, watch cancelled
        Then check the inbox: two "Seat available in CCE452" e-mails should be there.

Options: --api http://localhost:8000  --key <API_INTERNAL_KEY>  --student 20243002 --password 20243002
         --course CCE452  --webhook http://localhost:5678/webhook/advisor-seat-event  --timeout 150
Values default to the environment variables ADVISOR_API_URL / API_INTERNAL_KEY / N8N_SEAT_EVENT_WEBHOOK_URL
and to the .env file next to this project.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load_env() -> dict:
    env = {}
    path = ROOT / ".env"
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip().strip('"').strip("'")
    return env


class Api:
    def __init__(self, base: str, key: str):
        self.base, self.key, self.token = base.rstrip("/"), key, None

    def call(self, method: str, path: str, body=None, internal=False, ok_codes=(200,)):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method)
        req.add_header("Content-Type", "application/json")
        if internal:
            req.add_header("X-Internal-Key", self.key)
        elif self.token:
            req.add_header("Authorization", f"Bearer {self.token}")
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                return r.status, json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            try:
                payload = json.loads(e.read() or b"{}")
            except Exception:  # noqa: BLE001
                payload = {}
            if e.code in ok_codes:
                return e.code, payload
            raise SystemExit(f"FAIL  {method} {path} -> HTTP {e.code}: {payload.get('detail', payload)}")
        except urllib.error.URLError as e:
            raise SystemExit(f"FAIL  cannot reach {self.base}: {e.reason}")


def ok(msg: str) -> None:
    print(f"PASS  {msg}")


def fail(msg: str) -> None:
    print(f"FAIL  {msg}")
    sys.exit(1)


def status(api: Api) -> dict:
    return api.call("GET", "/api/v1/internal/monitoring/status", internal=True)[1]


def sent_rows(api: Api, student_number: str, after_id: int) -> list[dict]:
    return [n for n in status(api)["recent_notifications"]
            if n["student_number"] == student_number and n["id"] > after_id]


def wait_for_delivery(api: Api, student_number: str, after_id: int, timeout: int, webhook: str | None) -> dict | None:
    if webhook:
        try:
            urllib.request.urlopen(urllib.request.Request(webhook, data=b"{}", method="POST",
                                                          headers={"Content-Type": "application/json"}), timeout=10).close()
            print(f"      webhook pinged: {webhook}")
        except Exception as exc:  # noqa: BLE001
            print(f"      webhook not reachable ({exc}); waiting for the scheduled poll instead")
    end = time.time() + timeout
    while time.time() < end:
        rows = sent_rows(api, student_number, after_id)
        if rows:
            return rows[-1]
        time.sleep(5)
    return None


def cmd_check(api: Api) -> None:
    code, health = api.call("GET", "/health")
    ok(f"API is up (LLM available: {health.get('llm_available')}, demo mode: {health.get('demo_mode')})")
    st = status(api)
    if st["scheduler_healthy"]:
        ok(f"n8n polled {st['seconds_since_last_poll']}s ago ({st['polls_last_hour']} polls in the last hour)")
    else:
        fail(f"no recent n8n poll (last: {st['seconds_since_last_poll']}s ago). {st.get('hint')}")
    print("      watches:", st["watches_by_status"])
    for n in st["recent_notifications"][:5]:
        print(f"      #{n['id']} {n['created_at'][:19]} {n['channel']} -> {n['recipient']} {n['status']} {n['error'] or ''}")


def cmd_e2e(api: Api, args) -> None:
    cmd_check(api)
    code, health = api.call("GET", "/health")
    if not health.get("demo_mode"):
        fail("set ADVISOR_DEMO_MODE=true in .env and restart the API to run the end-to-end test")
    _, login = api.call("POST", "/api/v1/auth/login", {"identifier": args.student, "password": args.password})
    api.token = login["access_token"]
    _, me = api.call("GET", "/api/v1/students/me")
    term = me["registration_terms"][0]["code"]
    ok(f"logged in as {args.student} ({me['name']}), e-mail on record: {me.get('email')}, term {term}")

    _, options = api.call("GET", f"/api/v1/registration-options/{term}")
    course = next((c for c in options["courses"] if c["code"] == args.course.upper()), None)
    if course is None or not course["sections"]:
        fail(f"{args.course} is not an eligible course with sections for {args.student} in {term}")
    original = {s["section_code"]: s["enrolled_count"] for s in course["sections"]}
    demo = f"/api/v1/internal/demo/sections/{term}/{args.course.upper()}"
    baseline = max([n["id"] for n in status(api)["recent_notifications"]] or [0])
    watch_id = None
    try:
        api.call("POST", demo, {"action": "fill"}, internal=True)
        ok(f"step 1: every {args.course} section is now FULL")
        _, chat = api.call("POST", "/api/v1/chat", {"message": f"بلغني لو اتفتح مكان في {args.course}", "thread_id": "verify"})
        _, watches = api.call("GET", "/api/v1/seat-alerts")
        watch = next((w for w in watches["requests"] if w["course_code"] == args.course.upper() and w["status"] == "ACTIVE"), None)
        if chat.get("intent") != "MONITOR" or watch is None:
            fail(f"step 1: chat did not create a watch (intent={chat.get('intent')}): {chat.get('answer', '')[:200]}")
        watch_id = watch["id"]
        ok(f"step 1: Monitoring agent created watch #{watch_id} via chat (channel {watch['channel']})")

        print(f"      waiting up to 70s to confirm nothing is sent while the course is full ...")
        time.sleep(70)
        if sent_rows(api, args.student, baseline):
            fail("step 2: a notification was sent while every section was full")
        ok("step 2: no notification while full")

        api.call("POST", demo, {"action": "free", "seats": 1}, internal=True)
        print(f"      one seat freed; waiting up to {args.timeout}s for n8n ...")
        first = wait_for_delivery(api, args.student, baseline, args.timeout, args.webhook)
        if first is None:
            fail("step 3: n8n did not deliver/report within the timeout (is the workflow active? SMTP credential ok?)")
        if first["status"] != "SENT":
            fail(f"step 3: n8n tried but the e-mail FAILED: {first['error']}")
        ok(f"step 3: e-mail SENT to {first['recipient']} at {first['created_at'][:19]} (notification #{first['id']})")

        print("      waiting 70s to make sure the same opening is not e-mailed again ...")
        time.sleep(70)
        if len(sent_rows(api, args.student, first["id"])) > 0:
            fail("step 4: duplicate notification for the same opening")
        ok("step 4: no duplicate for the same opening")

        api.call("POST", demo, {"action": "fill"}, internal=True)
        print("      course FULL again; waiting 70s so the watch is re-armed by the next poll ...")
        time.sleep(70)
        api.call("POST", demo, {"action": "free", "seats": 1}, internal=True)
        second = wait_for_delivery(api, args.student, first["id"], args.timeout, args.webhook)
        if second is None or second["status"] != "SENT":
            fail("step 5: no second notification after Full -> Available again")
        ok(f"step 5: re-armed watch notified again (notification #{second['id']})")
        print("\nALL CHECKS PASSED. Now open the inbox of", first["recipient"], "- you should see 2 e-mails titled",
              f"'Seat available in {args.course.upper()}'.")
    finally:
        api.call("POST", demo, {"action": "set", "enrolled": original}, internal=True, ok_codes=(200, 404))
        if watch_id:
            api.call("DELETE", f"/api/v1/seat-alerts/{watch_id}", ok_codes=(200, 404))
        print("      cleanup: seat counts restored", original, "and the test watch cancelled")


def main() -> None:
    env = {**load_env(), **os.environ}
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("mode", choices=["check", "e2e"])
    ap.add_argument("--api", default=env.get("ADVISOR_API_URL", "http://localhost:8000"))
    ap.add_argument("--key", default=env.get("API_INTERNAL_KEY", ""))
    ap.add_argument("--student", default="20243002")
    ap.add_argument("--password", default=None)
    ap.add_argument("--course", default="CCE452")
    ap.add_argument("--webhook", default=env.get("N8N_SEAT_EVENT_WEBHOOK_URL") or None)
    ap.add_argument("--timeout", type=int, default=150)
    args = ap.parse_args()
    args.password = args.password or args.student
    if not args.key:
        fail("API_INTERNAL_KEY is missing (.env or --key)")
    api = Api(args.api, args.key)
    cmd_check(api) if args.mode == "check" else cmd_e2e(api, args)


if __name__ == "__main__":
    main()
