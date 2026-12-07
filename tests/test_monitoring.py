"""Proactive monitoring (guide 4.7) against the PostgreSQL demo database.

Covers the guide's acceptance test (Full -> Available -> Full -> Available) plus every revalidation rule.
Each test restores the sections it touches and deletes the watches it creates.
"""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pgshim  # noqa: E402

TERM = "2026-SPRING"
COURSE = "CCE452"
STUDENT = "20243002"  # aa1714520@gmail.com in the v9 seed


@unittest.skipUnless(pgshim.DATABASE_READY, "needs the configured PostgreSQL demo database")
class Monitoring(unittest.TestCase):
    def setUp(self):
        from advisor import db
        from advisor.services import monitoring
        self.db, self.m = db, monitoring
        self.sid = pgshim.sid(STUDENT)
        self.saved = db.fetch_all("SELECT id, enrolled_count, status FROM course_sections WHERE course_code=%(c)s AND term=%(t)s",
                                  {"c": COURSE, "t": TERM})
        self.set_seats(full=True)
        out = monitoring.create_watch(self.sid, COURSE, TERM, "EMAIL")
        self.assertTrue(out["ok"], out)
        self.watch_id = out["watch"]["id"]

    def tearDown(self):
        with self.db.transaction() as cur:
            for r in self.saved:
                cur.execute("UPDATE course_sections SET enrolled_count=%(e)s, status=%(s)s WHERE id=%(id)s",
                            {"e": r["enrolled_count"], "s": r["status"], "id": r["id"]})
            cur.execute("DELETE FROM notifications WHERE student_id=%(s)s", {"s": self.sid})
            cur.execute("DELETE FROM seat_alert_requests WHERE student_id=%(s)s", {"s": self.sid})

    # helpers ---------------------------------------------------------------------------------
    def set_seats(self, full: bool, free: int = 1):
        with self.db.transaction() as cur:
            cur.execute("UPDATE course_sections SET enrolled_count = capacity WHERE course_code=%(c)s AND term=%(t)s",
                        {"c": COURSE, "t": TERM})
            if not full:
                cur.execute("""UPDATE course_sections SET enrolled_count = capacity - %(n)s WHERE id =
                               (SELECT id FROM course_sections WHERE course_code=%(c)s AND term=%(t)s ORDER BY section_code LIMIT 1)""",
                            {"c": COURSE, "t": TERM, "n": free})

    def mine(self, due):
        return [n for n in due["notifications"] if n["request_id"] == self.watch_id]

    def deliver(self, n):
        self.assertTrue(self.m.mark_sent(n["request_id"], n["seats_available"], "EMAIL", n["email"], n["subject"]))

    # tests -----------------------------------------------------------------------------------
    def test_full_section_is_not_notified(self):
        self.assertEqual(self.mine(self.m.due_notifications(record_run=False)), [])

    def test_guide_acceptance_full_available_full_available(self):
        self.set_seats(full=False)
        due = self.mine(self.m.due_notifications(record_run=False))
        self.assertEqual(len(due), 1)
        n = due[0]
        self.assertEqual(n["email"], "aa1714520@gmail.com")
        self.assertTrue(n["send_email"])
        self.assertIn(COURSE, n["subject"])
        self.assertIn("لم يتم تسجيلك تلقائيًا", n["html"])
        self.deliver(n)
        # same opening -> silent (no spam on every poll)
        self.assertEqual(self.mine(self.m.due_notifications(record_run=False)), [])
        # full again -> re-armed; open again -> notified again
        self.set_seats(full=True)
        self.assertEqual(self.mine(self.m.due_notifications(record_run=False)), [])
        self.set_seats(full=False)
        self.assertEqual(len(self.mine(self.m.due_notifications(record_run=False))), 1)
        log = self.m.notifications_for(self.sid)
        self.assertEqual(len(log), 1)
        self.assertEqual(log[0]["status"], "SENT")

    def test_more_seats_than_reported_notifies_again(self):
        self.set_seats(full=False, free=1)
        self.deliver(self.mine(self.m.due_notifications(record_run=False))[0])
        self.set_seats(full=False, free=3)
        self.assertEqual(len(self.mine(self.m.due_notifications(record_run=False))), 1)

    def test_timetable_clash_with_current_registration_blocks_alert(self):
        from advisor.services import schedule
        self.set_seats(full=False)
        first = sorted([s for s in schedule._section_rows(TERM) if s["course_code"] == COURSE], key=lambda s: s["section_code"])[0]
        fake_reg = {"term": TERM, "total_hours": 3, "courses": [
            {"code": "XXX999", "credit_hours": 3, "meeting_times": first["meeting_times"]}]}
        with mock.patch("advisor.services.registration.get_registration", return_value=fake_reg):
            due = self.m.due_notifications(record_run=False)
        self.assertEqual(self.mine(due), [])
        skipped = [s for s in due["skipped"] if s["request_id"] == self.watch_id][0]
        self.assertEqual(skipped["reason"], "revalidation failed")
        self.assertIn("no_timetable_conflict", str(skipped["details"]))

    def test_credit_limit_blocks_alert(self):
        self.set_seats(full=False)
        fake_reg = {"term": TERM, "total_hours": 21, "courses": []}
        with mock.patch("advisor.services.registration.get_registration", return_value=fake_reg):
            due = self.m.due_notifications(record_run=False)
        self.assertEqual(self.mine(due), [])
        self.assertIn("credit_limit", str(due["skipped"]))

    def test_expired_watch_stops(self):
        with self.db.transaction() as cur:
            cur.execute("UPDATE seat_alert_requests SET expires_at = now() - interval '1 minute' WHERE id=%(id)s",
                        {"id": self.watch_id})
        self.set_seats(full=False)
        due = self.m.due_notifications(record_run=False)
        self.assertIn(self.watch_id, due["expired"])
        self.assertEqual(self.mine(due), [])
        self.assertEqual(self.m.list_watches(self.sid)[0]["status"], "EXPIRED")

    def test_cancelled_watch_stops(self):
        self.assertTrue(self.m.cancel_watch(self.sid, self.watch_id))
        self.set_seats(full=False)
        self.assertEqual(self.mine(self.m.due_notifications(record_run=False)), [])

    def test_failed_delivery_is_logged_and_retried(self):
        self.set_seats(full=False)
        n = self.mine(self.m.due_notifications(record_run=False))[0]
        self.m.mark_sent(n["request_id"], n["seats_available"], "EMAIL", n["email"], n["subject"], ok=False, error="SMTP 535")
        self.assertEqual(self.m.notifications_for(self.sid)[0]["status"], "FAILED")
        self.assertEqual(len(self.mine(self.m.due_notifications(record_run=False))), 1, "a failed send must be retried")

    def test_heartbeat_makes_status_healthy(self):
        self.m.due_notifications(record_run=True, source="unit-test")
        st = self.m.status()
        self.assertTrue(st["scheduler_healthy"])
        self.assertLessEqual(st["seconds_since_last_poll"], 5)

    def test_ineligible_student_cannot_create_watch(self):
        other = pgshim.sid("20233003")  # SUSPENDED in the seed
        self.assertFalse(self.m.create_watch(other, COURSE, TERM, "EMAIL")["ok"])


if __name__ == "__main__":
    unittest.main()
