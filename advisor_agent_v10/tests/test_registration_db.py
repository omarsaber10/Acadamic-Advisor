"""Registration against a REAL PostgreSQL (needs psycopg + the demo database from setup_db.py).
Checks the database-level guarantees: one registration per student per term, seat counters, edit and remove."""
import unittest

import pgshim  # noqa: F401

try:
    import psycopg  # noqa: F401
    from advisor import db
    db.fetch_one("SELECT 1 AS ok")
    READY = db.fetch_one("SELECT to_regclass('public.registrations') AS t")["t"] is not None
except Exception:  # no driver / no database / migration not applied
    READY = False


@unittest.skipUnless(READY, "needs psycopg, the demo database and migration_v6 (python setup_db.py)")
class RegistrationDb(unittest.TestCase):
    STUDENT = "20223003"

    def setUp(self):
        from advisor import terms
        from advisor.services import planning, registration, schedule
        self.R = registration
        self.sid = db.fetch_one("SELECT id FROM students WHERE student_number = %(n)s", {"n": self.STUDENT})["id"]
        self.term = registration.registration_terms()[0]
        if registration.get_registration(self.sid, self.term):
            registration.remove_registration(self.sid, self.term)
        plan = planning.recommend_courses(self.sid, self.term)
        codes = [c["code"] for c in plan["recommended"]]
        built = schedule.build_schedule(self.sid, self.term, codes)
        self.assertTrue(built["success"], built)
        self.selection = {s["course_code"]: s["section_id"] for s in built["assigned_sections"]}

    def tearDown(self):
        if self.R.get_registration(self.sid, self.term):
            self.R.remove_registration(self.sid, self.term)

    def seats(self, section_id):
        return db.fetch_one("SELECT enrolled_count FROM course_sections WHERE id = %(i)s", {"i": section_id})["enrolled_count"]

    def test_create_second_edit_remove(self):
        before = {s: self.seats(s) for s in self.selection.values()}
        res = self.R.create_registration(self.sid, self.term, self.selection)
        self.assertTrue(res["ok"], res)
        self.assertTrue(all(self.seats(s) == before[s] + 1 for s in before))
        again = self.R.create_registration(self.sid, self.term, self.selection)
        self.assertFalse(again["ok"])
        self.assertEqual(again["errors"][0]["code"], "ONE_REGISTRATION_PER_TERM")
        self.assertEqual(db.fetch_one("SELECT count(*) AS n FROM registrations WHERE student_id = %(s)s AND term = %(t)s",
                                      {"s": self.sid, "t": self.term})["n"], 1)
        same = self.R.update_registration(self.sid, self.term, self.selection)
        self.assertTrue(same["ok"], same)
        self.assertTrue(all(self.seats(s) == before[s] + 1 for s in before))      # not double counted
        self.assertTrue(self.R.remove_registration(self.sid, self.term)["ok"])
        self.assertTrue(all(self.seats(s) == before[s] for s in before))
        self.assertIsNone(self.R.get_registration(self.sid, self.term))

    def test_database_itself_refuses_a_second_row(self):
        self.assertTrue(self.R.create_registration(self.sid, self.term, self.selection)["ok"])
        with self.assertRaises(Exception) as ctx:
            with db.transaction() as cur:
                cur.execute("INSERT INTO registrations (student_id, term) VALUES (%(s)s, %(t)s)", {"s": self.sid, "t": self.term})
        self.assertIn("registrations_student_id_term_key", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
