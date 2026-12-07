"""Exception & Approval rules: bylaw-grounded checks, draft -> confirm -> submit -> human decision. No database needed."""
import unittest

from fakes import MemoryStore
from advisor import approval
from advisor.services import exception_requests as X

TERM = "2026-SPRING"
SID = 1
PROF = {"student_number": "20223003", "full_name": "Test Student", "program_code": "CCE", "cgpa": 3.1, "earned_hours": 100, "status": "ACTIVE"}


def entry(code, hours=3, **kw):
    return {"code": code, "name": code, "credit_hours": hours, "course_type": "PROGRAM", **kw}


def facts(**over):
    elig = {"eligible": [entry("A1", 4), entry("A2", 4), entry("A3", 4), entry("A4", 4), entry("A5", 4)], "conditional": [],
            "blocked": [{**entry("B1"), "blocked_because": ["not in the list of courses opened for 2026-SPRING"]},
                        {**entry("B2"), "blocked_because": ["prerequisite X not passed"]}],
            "credit_limit": {"min_hours": 12, "max_hours": 18}}
    f = {"profile": PROF, "term": TERM, "current_term": "2026-FALL", "registration_terms": [TERM], "elig": elig,
         "info": {c: {"credit_hours": 4} for c in ["A1", "A2", "A3", "A4", "A5"]} | {"B1": {"credit_hours": 3}, "B2": {"credit_hours": 3}},
         "passed": set(), "in_progress_hours": {"C1": 6, "C2": 6, "C3": 6}}
    f.update(over)
    return f


class ExceptionRules(unittest.TestCase):
    def setUp(self):
        self.store = MemoryStore()
        approval.clear()

    def test_prerequisite_waiver_is_refused_and_never_drafted(self):
        chk = X.check_exception_rules(SID, "PREREQUISITE_WAIVER", TERM, ["B2"], justification="need it", facts=facts())
        self.assertFalse(chk["allowed_by_bylaw"])
        self.assertFalse(chk["eligible"])
        self.assertIn("Art. 11", chk["reasons"][0])
        res = X.create_draft(SID, "PREREQUISITE_WAIVER", TERM, ["B2"], {}, "need it", store=self.store, facts=facts())
        self.assertFalse(res["ok"])
        self.assertEqual(self.store.d["exceptions"], {})          # nothing stored at all

    def test_seat_capacity_override_refused(self):
        self.assertFalse(X.check_exception_rules(SID, "SEAT_CAPACITY_OVERRIDE", TERM, ["A1"], justification="x", facts=facts())["allowed_by_bylaw"])

    def test_credit_load_one_course_rule(self):
        ok = X.check_exception_rules(SID, "CREDIT_LOAD_OVERRIDE", TERM, ["A1", "A2", "A3", "A4", "A5"], justification="graduating", facts=facts())  # 20h vs 18
        self.assertTrue(ok["eligible"], ok)
        self.assertIn(ok["params"]["override_course"], ["A1", "A2", "A3", "A4", "A5"])
        two = facts(); two["elig"]["credit_limit"] = {"min_hours": 12, "max_hours": 10}
        bad = X.check_exception_rules(SID, "CREDIT_LOAD_OVERRIDE", TERM, ["A1", "A2", "A3", "A4", "A5"], justification="x", facts=two)  # 20h vs 10: >1 course over
        self.assertFalse(bad["eligible"])
        within = X.check_exception_rules(SID, "CREDIT_LOAD_OVERRIDE", TERM, ["A1", "A2", "A3"], justification="x", facts=facts())
        self.assertFalse(within["eligible"])
        self.assertIn("no credit-load exception is needed", within["reasons"][0])


    def test_underload_exception_is_allowed_only_one_course_short(self):
        f = facts()
        f["elig"]["credit_limit"] = {"min_hours": 14, "max_hours": 21, "max_courses": 7,
                                      "min_program_courses": 2, "max_university_courses": 2}
        # Three 4-hour courses leave a two-hour shortfall; this is within one eligible course.
        ok = X.check_exception_rules(SID, "CREDIT_LOAD_OVERRIDE", TERM, ["A1", "A2", "A3"],
                                     justification="Only one remaining course is available before graduation", facts=f)
        self.assertTrue(ok["eligible"], ok)
        self.assertEqual(ok["params"]["load_direction"], "BELOW_MINIMUM")
        self.assertEqual(ok["params"]["plan_hours"], 12)
        # One selected 4-hour course leaves a ten-hour gap, which is more than one course.
        bad = X.check_exception_rules(SID, "CREDIT_LOAD_OVERRIDE", TERM, ["A1"],
                                      justification="graduating", facts=f)
        self.assertFalse(bad["eligible"])

    def test_missing_justification_is_requested_not_invented(self):
        chk = X.check_exception_rules(SID, "CREDIT_LOAD_OVERRIDE", TERM, ["A1", "A2", "A3", "A4", "A5"], justification=None, facts=facts())
        self.assertIn("justification", chk["missing"])
        self.assertFalse(chk["ready_to_draft"])
        self.assertFalse(X.create_draft(SID, "CREDIT_LOAD_OVERRIDE", TERM, ["A1", "A2", "A3", "A4", "A5"], {}, "", store=self.store, facts=facts())["ok"])

    def test_course_opening_only_when_course_not_offered_and_unblocked(self):
        self.assertTrue(X.check_exception_rules(SID, "COURSE_OPENING_BELOW_MINIMUM", TERM, ["B1"], justification="graduation", facts=facts())["eligible"])
        self.assertFalse(X.check_exception_rules(SID, "COURSE_OPENING_BELOW_MINIMUM", TERM, ["A1"], justification="x", facts=facts())["eligible"])  # already offered
        self.assertFalse(X.check_exception_rules(SID, "COURSE_OPENING_BELOW_MINIMUM", TERM, ["B2"], justification="x", facts=facts())["eligible"])  # prerequisite blocker

    def test_other_university_needs_72_hours_one_course_and_reason(self):
        f = facts()
        chk = X.check_exception_rules(SID, "OTHER_UNIVERSITY_COURSE", TERM, ["A1"], {}, "x", facts=f)
        self.assertIn("reason", chk["missing"])
        chk = X.check_exception_rules(SID, "OTHER_UNIVERSITY_COURSE", TERM, ["A1"], {"reason": "NO_INSTRUCTOR"}, "x", facts=f)
        self.assertTrue(chk["eligible"], chk)
        low = facts(profile={**PROF, "earned_hours": 60})
        self.assertFalse(X.check_exception_rules(SID, "OTHER_UNIVERSITY_COURSE", TERM, ["A1"], {"reason": "NO_INSTRUCTOR"}, "x", facts=low)["eligible"])
        self.assertFalse(X.check_exception_rules(SID, "OTHER_UNIVERSITY_COURSE", TERM, ["A1", "A2"], {"reason": "NO_INSTRUCTOR"}, "x", facts=f)["eligible"])

    def test_withdrawal_keeps_minimum_hours(self):
        f = facts()
        ok = X.check_exception_rules(SID, "COURSE_WITHDRAWAL", "2026-FALL", ["C1"], justification="x", facts=f)   # 12 left < 14 -> refused
        self.assertFalse(ok["eligible"])
        f2 = facts(in_progress_hours={"C1": 3, "C2": 6, "C3": 6, "C4": 3})
        self.assertTrue(X.check_exception_rules(SID, "COURSE_WITHDRAWAL", "2026-FALL", ["C1"], justification="x", facts=f2)["eligible"])   # 15 left
        self.assertFalse(X.check_exception_rules(SID, "COURSE_WITHDRAWAL", TERM, ["C1"], justification="x", facts=f2)["eligible"])           # wrong term

    def draft_ok(self):
        res = X.create_draft(SID, "CREDIT_LOAD_OVERRIDE", TERM, ["A1", "A2", "A3", "A4", "A5"], {}, "I am graduating", store=self.store, facts=facts())
        self.assertTrue(res["ok"], res)
        return res

    def test_full_workflow_draft_submit_decide(self):
        res = self.draft_ok()
        no = res["draft"]["request_no"]
        self.assertEqual(res["draft"]["status"], "DRAFT")
        self.assertEqual(res["information_sent"]["student_number"], "20223003")
        # submit WITHOUT approval -> refused, still a draft
        with self.assertRaises(approval.ApprovalError):
            X.submit_request(SID, no, None, store=self.store, facts=facts())
        self.assertEqual(self.store.d["exceptions"][no]["status"], "DRAFT")
        # approval for a different payload is refused
        bad = approval.grant(SID, "EXCEPTION_SUBMIT", {"request_no": "EX-999999"})
        with self.assertRaises(approval.ApprovalError):
            X.submit_request(SID, no, bad, store=self.store, facts=facts())
        good = approval.grant(SID, "EXCEPTION_SUBMIT", {"request_no": no})
        sub = X.submit_request(SID, no, good, store=self.store, facts=facts())
        self.assertTrue(sub["ok"]); self.assertEqual(sub["request"]["status"], "PENDING")
        with self.assertRaises(approval.ApprovalError):          # grants are single-use
            X.submit_request(SID, no, good, store=self.store, facts=facts())
        # a non-admin cannot decide; the advisor can
        with self.assertRaises(PermissionError):
            X.decide_request(no, "APPROVED", "student_user", store=self.store)
        out = X.decide_request(no, "APPROVED", "advisor_admin", "ok", store=self.store)
        self.assertEqual(out["request"]["status"], "APPROVED")
        self.assertFalse(X.decide_request(no, "REJECTED", "advisor_admin", store=self.store)["ok"])   # already decided
        self.assertEqual(X.get_status(SID, no, store=self.store)["requests"][0]["status"], "APPROVED")

    def test_students_cannot_see_or_submit_each_others_requests(self):
        no = self.draft_ok()["draft"]["request_no"]
        self.assertEqual(X.get_status(2, no, store=self.store)["requests"], [])
        g = approval.grant(2, "EXCEPTION_SUBMIT", {"request_no": no})
        self.assertFalse(X.submit_request(2, no, g, store=self.store, facts=facts())["ok"])

    def test_cancel(self):
        no = self.draft_ok()["draft"]["request_no"]
        self.assertTrue(X.cancel_request(SID, no, store=self.store)["ok"])
        self.assertFalse(X.cancel_request(SID, no, store=self.store)["ok"])


if __name__ == "__main__":
    unittest.main()
