"""Registration rules: one registration per term, edit/remove, bylaw checks, seats. No database needed."""
import unittest

from fakes import MemoryStore, make_facts_loader, mt, section
from advisor.services import registration as R

TERM = "2026-SPRING"
SID = 1


def course(code, hours=3, ctype="PROGRAM", **extra):
    return {"code": code, "name": code, "credit_hours": hours, "course_type": ctype, **extra}


class RegistrationRules(unittest.TestCase):
    def setUp(self):
        secs = {}
        n = 0
        # 6 courses x 2 sections, all non-overlapping except where a test says otherwise
        days = ["MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "SUNDAY", "SATURDAY"]
        for i, code in enumerate(["A101", "A102", "A103", "A104", "A105", "A106"]):
            for sc in ("S1", "S2"):
                n += 1
                secs[n] = section(n, code, sec=sc, times=[mt(days[i], "09:00" if sc == "S1" else "13:00", "11:00" if sc == "S1" else "15:00")])
        secs[100] = section(100, "A107", sec="S1", cap=2, enrolled=2, times=[mt("FRIDAY", "09:00", "11:00")])       # full
        secs[101] = section(101, "A101", sec="S3", times=[mt("MONDAY", "10:00", "12:00")])                         # clashes with A101-S1? (same course) / A102? no
        self.secs = secs
        self.store = MemoryStore(secs)
        elig = [course(c) for c in ["A101", "A102", "A103", "A104", "A105", "A106", "A107"]]
        self.loader = make_facts_loader(elig, conditional=[course("A108", only_if_passing_current_courses=["A090"])] , blocked=[
            {**course("A109"), "blocked_because": ["prerequisite A090 not passed"]}], remaining=60)
        # sections ids: A101 S1=1 S2=2, A102 S1=3 S2=4, A103 5/6, A104 7/8, A105 9/10, A106 11/12

    def pick(self, codes, sec=0):
        ids = {"A101": (1, 2), "A102": (3, 4), "A103": (5, 6), "A104": (7, 8), "A105": (9, 10), "A106": (11, 12)}
        return {c: ids[c][sec] for c in codes}

    def create(self, sel):
        return R.create_registration(SID, TERM, sel, store=self.store, facts_loader=self.loader)

    def test_valid_registration_saved_and_seats_taken(self):
        res = self.create(self.pick(["A101", "A102", "A103", "A104"]))   # 12 hours
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["total_hours"], 12)
        self.assertEqual(self.store.d["sections"][1]["enrolled_count"], 1)
        got = R.get_registration(SID, TERM, store=self.store)
        self.assertEqual(sorted(c["code"] for c in got["courses"]), ["A101", "A102", "A103", "A104"])

    def test_only_one_registration_per_term(self):
        self.assertTrue(self.create(self.pick(["A101", "A102", "A103", "A104"]))["ok"])
        res = self.create(self.pick(["A101", "A102", "A103", "A105"]))
        self.assertFalse(res["ok"])
        self.assertEqual(res["errors"][0]["code"], "ONE_REGISTRATION_PER_TERM")
        self.assertEqual(len([k for k in self.store.d["registrations"]]), 1)

    def test_edit_replaces_items_and_moves_seats(self):
        self.create(self.pick(["A101", "A102", "A103", "A104"]))
        res = R.update_registration(SID, TERM, self.pick(["A101", "A102", "A103", "A105"]), store=self.store, facts_loader=self.loader)
        self.assertTrue(res["ok"], res)
        self.assertEqual(self.store.d["sections"][7]["enrolled_count"], 0)   # A104 released
        self.assertEqual(self.store.d["sections"][9]["enrolled_count"], 1)   # A105 taken
        self.assertEqual(self.store.d["sections"][1]["enrolled_count"], 1)   # unchanged section not double counted
        self.assertEqual(self.store.d["registrations"][(SID, TERM)]["revision"], 2)

    def test_remove_then_register_again_reuses_the_single_row(self):
        self.create(self.pick(["A101", "A102", "A103", "A104"]))
        self.assertTrue(R.remove_registration(SID, TERM, store=self.store)["ok"])
        self.assertIsNone(R.get_registration(SID, TERM, store=self.store))
        self.assertEqual(self.store.d["sections"][1]["enrolled_count"], 0)
        self.assertTrue(self.create(self.pick(["A101", "A102", "A103", "A105"]))["ok"])
        self.assertEqual(len(self.store.d["registrations"]), 1)

    def test_update_or_remove_without_registration_fails(self):
        self.assertEqual(R.update_registration(SID, TERM, self.pick(["A101"]), store=self.store, facts_loader=self.loader)["errors"][0]["code"], "NO_REGISTRATION")
        self.assertEqual(R.remove_registration(SID, TERM, store=self.store)["errors"][0]["code"], "NO_REGISTRATION")

    def test_max_hours_blocked(self):
        res = self.create(self.pick(["A101", "A102", "A103", "A104", "A105", "A106"]) | {})  # 18 ok
        self.assertTrue(res["ok"], res)
        self.assertTrue(R.remove_registration(SID, TERM, store=self.store)["ok"])
        loader = make_facts_loader([course(c, hours=4) for c in ["A101", "A102", "A103", "A104", "A105"]], remaining=60)
        res = R.create_registration(SID, TERM, self.pick(["A101", "A102", "A103", "A104", "A105"]), store=self.store, facts_loader=loader)  # 20h
        self.assertFalse(res["ok"])
        self.assertIn("MAX_HOURS", [e["code"] for e in res["errors"]])
        self.assertEqual(self.store.d["registrations"][(SID, TERM)]["status"], "REMOVED")  # nothing new written

    def test_min_hours_is_not_automatically_relaxed_near_graduation(self):
        final = make_facts_loader([course(c) for c in ["A101", "A102", "A103", "A104"]], remaining=3)
        res = R.validate_registration(SID, TERM, self.pick(["A101", "A102", "A103"]), store=self.store, facts_loader=final)
        self.assertIn("MIN_HOURS", [e["code"] for e in res["errors"]])

    def test_approved_one_course_underload_exception_is_bound_to_exact_plan(self):
        loader = make_facts_loader([course(c) for c in ["A101", "A102", "A103", "A104"]], remaining=3)
        sel = self.pick(["A101", "A102", "A103"])  # 9 hours vs minimum 12: one 3-hour course short
        self.assertIn("MIN_HOURS", [e["code"] for e in R.validate_registration(SID, TERM, sel, store=self.store, facts_loader=loader)["errors"]])
        self.store.d["exceptions"]["EX-000010"] = {
            "id": 10, "request_no": "EX-000010", "student_id": SID, "term": TERM, "status": "APPROVED",
            "exception_type": "CREDIT_LOAD_OVERRIDE", "course_codes": ["A101", "A102", "A103"],
            "params": {"load_direction": "BELOW_MINIMUM", "plan_hours": 9, "minimum_hours": 12}, "consumed_at": None,
        }
        res = self.create(sel)
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["waived_exceptions"], [10])
        self.assertEqual(self.store.d["exceptions"]["EX-000010"]["consumed_at"], "now")

    def test_minimum_program_course_count_is_a_hard_registration_rule(self):
        mixed = [course("A101", ctype="PROGRAM"), course("A102", ctype="UNIVERSITY"),
                 course("A103", ctype="UNIVERSITY"), course("A104", ctype="UNIVERSITY")]
        limit = {"min_hours": 12, "max_hours": 18, "max_courses": 6,
                 "min_program_courses": 2, "max_university_courses": 2}
        loader = make_facts_loader(mixed, limit=limit, remaining=60)
        res = R.validate_registration(SID, TERM, self.pick(["A101", "A102", "A103", "A104"]),
                                      store=self.store, facts_loader=loader)
        self.assertIn("MIN_PROGRAM_COURSES", [e["code"] for e in res["errors"]])

    def test_summer_registration_rejects_more_than_one_university_course(self):
        summer_term = "2026-SUMMER"
        courses = [course("A101", ctype="PROGRAM"), course("A102", ctype="UNIVERSITY"),
                   course("A103", ctype="UNIVERSITY")]
        summer_sections = {
            201: section(201, "A101", term=summer_term, times=[mt("MONDAY", "09:00", "11:00")]),
            202: section(202, "A102", term=summer_term, times=[mt("TUESDAY", "09:00", "11:00")]),
            203: section(203, "A103", term=summer_term, times=[mt("WEDNESDAY", "09:00", "11:00")]),
        }
        summer_store = MemoryStore(summer_sections)
        summer_limit = {"min_hours": 5, "max_hours": 9, "max_courses": 3,
                        "min_program_courses": 1, "max_university_courses": 1}
        loader = make_facts_loader(courses, limit=summer_limit, remaining=60)
        res = R.create_registration(SID, summer_term, {"A101": 201, "A102": 202, "A103": 203},
                                    store=summer_store, facts_loader=loader)
        self.assertIn("MAX_UNIVERSITY", [e["code"] for e in res["errors"]])

    def test_summer_minimum_program_course_count_is_enforced(self):
        summer_term = "2026-SUMMER"
        courses = [course("A101", ctype="PROGRAM"), course("A102", ctype="UNIVERSITY")]
        summer_sections = {
            201: section(201, "A101", term=summer_term, times=[mt("MONDAY", "09:00", "11:00")]),
            202: section(202, "A102", term=summer_term, times=[mt("TUESDAY", "09:00", "11:00")]),
        }
        summer_store = MemoryStore(summer_sections)
        summer_limit = {"min_hours": 5, "max_hours": 9, "max_courses": 3,
                        "min_program_courses": 2, "max_university_courses": 1}
        loader = make_facts_loader(courses, limit=summer_limit, remaining=60)
        res = R.create_registration(SID, summer_term, {"A101": 201, "A102": 202},
                                    store=summer_store, facts_loader=loader)
        self.assertIn("MIN_PROGRAM_COURSES", [e["code"] for e in res["errors"]])

    def test_full_section_blocked_and_nothing_written(self):
        sel = {**self.pick(["A101", "A102", "A103"]), "A107": 100}
        res = self.create(sel)
        self.assertIn("SECTION_FULL", [e["code"] for e in res["errors"]])
        self.assertEqual(self.store.d["registrations"], {})

    def test_time_conflict_blocked(self):
        # A101-S3 (Mon 10-12) clashes with A101-S1.. use two different courses: put A102 on A101's slot
        self.store.d["sections"][3]["meeting_times"] = [mt("MONDAY", "10:00", "12:00")]
        res = self.create(self.pick(["A101", "A102", "A103", "A104"]))
        self.assertIn("TIME_CONFLICT", [e["code"] for e in res["errors"]])

    def test_prerequisite_missing_blocked(self):
        sel = {**self.pick(["A101", "A102", "A103"]), "A109": 5}
        self.store.d["sections"][5]["course_code"] = "A103"
        res = R.validate_registration(SID, TERM, {**self.pick(["A101", "A102", "A103"]), "A109": 5}, store=self.store, facts_loader=self.loader)
        codes = [e["code"] for e in res["errors"]]
        self.assertIn("PREREQUISITE", codes)

    def test_conditional_course_allowed_with_warning(self):
        self.store.d["sections"][200] = section(200, "A108", times=[mt("FRIDAY", "09:00", "11:00")])
        res = self.create({**self.pick(["A101", "A102", "A103"]), "A108": 200})
        self.assertTrue(res["ok"], res)
        self.assertTrue(any("conditional" in w for w in res["warnings"]))

    def test_wrong_term_or_section_mismatch_blocked(self):
        res = R.create_registration(SID, "2025-FALL", self.pick(["A101"]), store=self.store, facts_loader=self.loader)
        self.assertIn("TERM_NOT_OPEN", [e["code"] for e in res["errors"]])
        res = self.create({**self.pick(["A101", "A102", "A103", "A104"]), "A105": 1})   # section 1 belongs to A101
        self.assertIn("SECTION_MISMATCH", [e["code"] for e in res["errors"]])

    def test_approved_credit_load_exception_lifts_only_the_hours_cap(self):
        heavy = make_facts_loader([course(c, hours=4) for c in ["A101", "A102", "A103", "A104", "A105"]], remaining=60)  # 20h > 18
        sel = self.pick(["A101", "A102", "A103", "A104", "A105"])
        self.assertIn("MAX_HOURS", [e["code"] for e in R.validate_registration(SID, TERM, sel, store=self.store, facts_loader=heavy)["errors"]])
        self.store.d["exceptions"]["EX-000001"] = {"id": 1, "request_no": "EX-000001", "student_id": SID, "term": TERM, "status": "APPROVED",
                                                   "exception_type": "CREDIT_LOAD_OVERRIDE", "params": {"override_course": "A105"}, "consumed_at": None}
        res = R.create_registration(SID, TERM, sel, store=self.store, facts_loader=heavy)
        self.assertTrue(res["ok"], res)
        self.assertEqual(self.store.d["exceptions"]["EX-000001"]["consumed_at"], "now")
        # a full section is still refused even with the approval
        self.assertTrue(R.remove_registration(SID, TERM, store=self.store)["ok"])
        self.store.d["exceptions"]["EX-000002"] = {"id": 2, "request_no": "EX-000002", "student_id": SID, "term": TERM, "status": "APPROVED",
                                                   "exception_type": "CREDIT_LOAD_OVERRIDE", "params": {"override_course": "A105"}, "consumed_at": None}
        self.store.d["sections"][9]["enrolled_count"] = 30
        res = R.create_registration(SID, TERM, sel, store=self.store, facts_loader=heavy)
        self.assertFalse(res["ok"])
        self.assertIn("SECTION_FULL", [e["code"] for e in res["errors"]])

    def test_exception_for_a_different_course_does_not_help(self):
        heavy = make_facts_loader([course(c, hours=4) for c in ["A101", "A102", "A103", "A104", "A105"]], remaining=60)
        self.store.d["exceptions"]["EX-000009"] = {"id": 9, "request_no": "EX-000009", "student_id": SID, "term": TERM, "status": "APPROVED",
                                                   "exception_type": "CREDIT_LOAD_OVERRIDE", "params": {"override_course": "A199"}, "consumed_at": None}
        res = R.validate_registration(SID, TERM, self.pick(["A101", "A102", "A103", "A104", "A105"]), store=self.store, facts_loader=heavy)
        self.assertIn("MAX_HOURS", [e["code"] for e in res["errors"]])

    def test_seat_failure_rolls_back_everything(self):
        # last seat disappears between validation and write -> transaction aborts, no half registration
        self.store.d["sections"][1]["capacity"] = 1
        self.store.d["sections"][1]["enrolled_count"] = 0
        original = self.store.d["sections"][1]
        tx_adjust = R.PgStore  # keep import used
        sel = self.pick(["A101", "A102", "A103", "A104"])
        # simulate a competing writer taking the seat after our check by making adjust_seats fail for section 1
        from fakes import MemoryTx
        real = MemoryTx.adjust_seats
        def boom(self_, sid, delta):
            if sid == 1 and delta > 0:
                raise RuntimeError('violates check constraint "course_sections_check"')
            return real(self_, sid, delta)
        MemoryTx.adjust_seats = boom
        try:
            res = self.create(sel)
        finally:
            MemoryTx.adjust_seats = real
        self.assertFalse(res["ok"])
        self.assertEqual(res["errors"][0]["code"], "SECTION_FULL")
        self.assertEqual(self.store.d["registrations"], {})
        self.assertEqual(self.store.d["sections"][3]["enrolled_count"], 0)


if __name__ == "__main__":
    unittest.main()
