"""Invariant tests for tools 1-9 against a real database (all 20 seeded students).
They check the rules the bylaws impose, recomputed independently of the service code."""
import unittest

import pgshim  # noqa: F401  (routes db through psql when psycopg is missing)
from advisor import db, terms
from advisor.services import audit, catalog, common, planning, student

requires_database = unittest.skipUnless(pgshim.DATABASE_READY, "needs the configured PostgreSQL demo database")


def all_students():
    return db.fetch_all("SELECT id, student_number, status, program_id FROM students ORDER BY id")


@requires_database
class TermHelpers(unittest.TestCase):
    def test_cycle(self):
        self.assertEqual(terms.next_term_code("2026-FALL"), "2026-SPRING")
        self.assertEqual(terms.next_term_code("2026-SPRING"), "2027-FALL")
        self.assertEqual(terms.next_term_code("2026-SPRING", include_summer=True), "2026-SUMMER")
        self.assertEqual(terms.next_term_code("2026-SUMMER"), "2027-FALL")
        self.assertEqual(terms.term_label("2026-SPRING"), "Spring 2027")
        self.assertEqual(terms.term_label("2026-FALL"), "Fall 2026")

    def test_current_and_next(self):
        self.assertEqual(terms.current_term(), "2026-FALL")
        self.assertEqual(terms.next_term(), "2026-SPRING")


@requires_database
class Profile(unittest.TestCase):
    def test_remaining_hours_never_below_naive_figure(self):
        """Requirement-based remaining hours can only exceed 'total - earned' (surplus electives)."""
        for s in all_students():
            p = student.get_student_profile(s["id"])
            self.assertGreaterEqual(p["remaining_hours"], max(p["total_hours_required"] - p["earned_hours"], 0), s)
            self.assertLessEqual(p["remaining_hours_after_current_term"], p["remaining_hours"])

    def test_surplus_electives_do_not_hide_missing_hours(self):
        """Regression: 20212001 passed 7 electives but only 5 count; 'total - earned' said 7 hours left,
        the unmet requirements are really 13."""
        p = student.get_student_profile(pgshim.sid("20212001"))
        self.assertEqual(p["remaining_hours"], 13)
        self.assertEqual(p["surplus_earned_hours"], 6)
        self.assertEqual(p["remaining_hours_after_current_term"], 5)  # ECE492 (5 h) once current courses pass

    def test_graduated_students_have_nothing_left(self):
        for s in all_students():
            if s["status"] == "GRADUATED":
                a = audit.get_degree_audit(s["id"])
                self.assertEqual(a["remaining_hours"], 0)
                self.assertEqual(a["complete_groups"], a["total_groups"])

    def test_unknown_student(self):
        self.assertIn("error", student.get_student_profile(999999))

    def test_transcript_count_matches(self):
        for s in all_students():
            n = db.fetch_one("SELECT count(*) AS n FROM enrollments WHERE student_id = %(s)s", {"s": s["id"]})["n"]
            t = student.get_transcript(s["id"])
            self.assertEqual(t["count"], n)
            self.assertEqual(sum(len(x["courses"]) for x in t["terms"]), n)

    def test_transcript_filters(self):
        s = all_students()[5]["id"]
        t = student.get_transcript(s, status="in_progress")
        self.assertTrue(all(c["status"] == "IN_PROGRESS" for x in t["terms"] for c in x["courses"]))
        self.assertIn("error", student.get_transcript(s, status="nonsense"))


@requires_database
class CreditLimit(unittest.TestCase):
    def test_band_rules(self):
        for s in all_students():
            lim = student.get_credit_limit(s["id"], "MAIN")
            prof = student.get_profile_row(s["id"])
            self.assertLessEqual(lim["min_hours"], lim["max_hours"])
            if prof["cgpa"] is not None and prof["cgpa"] < 2.0:
                self.assertEqual(lim["max_hours"], 14, "academic warning must get the minimum load")
            if lim["gpa_used"] >= 3.0:
                self.assertEqual(lim["max_hours"], 21)
        self.assertIn("error", student.get_credit_limit(all_students()[0]["id"], "WINTER"))

    def test_summer_band(self):
        for s in all_students():
            lim = student.get_credit_limit(s["id"], "SUMMER")
            self.assertLessEqual(lim["max_hours"], 9)
            self.assertEqual(lim["max_university_courses"], 1)
            self.assertEqual(lim["min_program_courses"], 1 if lim["gpa_used"] < 2.0 else 2)


@requires_database
class Eligibility(unittest.TestCase):
    def test_non_active_students_refused(self):
        for s in all_students():
            if s["status"] != "ACTIVE":
                self.assertIn("error", planning.get_eligible_courses(s["id"]))
                self.assertIn("error", planning.recommend_courses(s["id"]))

    def test_eligible_courses_really_are_eligible(self):
        """Recompute prerequisites independently with raw SQL."""
        for s in all_students():
            if s["status"] != "ACTIVE":
                continue
            res = planning.get_eligible_courses(s["id"], include_blocked=True)
            passed = common.passed_codes(s["id"])
            prereqs = db.fetch_all(
                "SELECT course_code, prereq_code FROM prerequisites WHERE program_id = %(p)s AND kind = 'PRE'",
                {"p": s["program_id"]},
            )
            need: dict[str, set] = {}
            for r in prereqs:
                need.setdefault(r["course_code"], set()).add(r["prereq_code"])
            for e in res["eligible"]:
                self.assertFalse(need.get(e["code"], set()) - passed, f"{s['student_number']} {e['code']}")
                self.assertNotIn(e["code"], passed)
            for e in res["blocked"]:
                self.assertTrue(e["blocked_because"])
            codes = [e["code"] for e in res["eligible"] + res["conditional"]]
            self.assertEqual(len(codes), len(set(codes)))

    def test_season_filter(self):
        s = next(x for x in all_students() if x["status"] == "ACTIVE")
        spring = planning.get_eligible_courses(s["id"], "2026-SPRING")
        fall = planning.get_eligible_courses(s["id"], "2027-FALL")
        info = common.courses_by_code()
        for e in spring["eligible"]:
            self.assertIn(info[e["code"]]["offered_in"], ("SPRING", "ANY"))
        for e in fall["eligible"]:
            self.assertIn(info[e["code"]]["offered_in"], ("FALL", "ANY"))

    def test_graduation_project_needs_earned_hours(self):
        gp = {r["code"] for r in db.fetch_all("SELECT code FROM courses WHERE min_completed_hours > 0")}
        self.assertTrue(gp, "catalog should contain graduation-project courses")
        checked = 0
        for s in all_students():
            if s["status"] != "ACTIVE":
                continue
            prof = student.get_profile_row(s["id"])
            res = planning.get_eligible_courses(s["id"], include_blocked=True)
            offered = {e["code"] for e in res["eligible"]}
            if prof["earned_hours"] < 124:
                checked += 1
                self.assertFalse(offered & gp, f"{s['student_number']} has {prof['earned_hours']} earned hours")
        self.assertGreater(checked, 3)


@requires_database
class Recommendation(unittest.TestCase):
    def test_respects_bylaw_limits(self):
        for s in all_students():
            if s["status"] != "ACTIVE":
                continue
            for term in ("2026-SPRING", "2026-SUMMER", "2027-FALL"):
                r = planning.recommend_courses(s["id"], term)
                lim = r["credit_limit"]
                rec = r["recommended"]
                self.assertLessEqual(r["total_credit_hours"], lim["max_hours"], (s, term))
                self.assertEqual(r["total_credit_hours"], sum(c["credit_hours"] for c in rec))
                self.assertLessEqual(sum(1 for c in rec if c["credit_hours"] > 0), lim["max_courses"])
                if lim["max_university_courses"] is not None:
                    self.assertLessEqual(sum(1 for c in rec if c["course_type"] == "UNIVERSITY"),
                                         lim["max_university_courses"], (s, term))
                passed = common.passed_codes(s["id"])
                self.assertFalse({c["code"] for c in rec} & passed)

    def test_recommended_subset_of_eligible(self):
        for s in all_students():
            if s["status"] != "ACTIVE":
                continue
            e = planning.get_eligible_courses(s["id"])
            ok = {c["code"] for c in e["eligible"] + e["conditional"]}
            r = planning.recommend_courses(s["id"])
            self.assertLessEqual({c["code"] for c in r["recommended"]}, ok)

    def test_retakes_ranked_first(self):
        found = False
        for s in all_students():
            if s["status"] != "ACTIVE":
                continue
            r = planning.recommend_courses(s["id"])
            flags = ["retake" in " ".join(c["why"]) for c in r["recommended"]]
            if any(flags):
                found = True
                self.assertEqual(flags, sorted(flags, reverse=True), "retakes must come before other courses")
        self.assertTrue(found, "seed data should contain at least one student with a retake candidate")

    def test_max_hours_override(self):
        s = next(x for x in all_students() if x["status"] == "ACTIVE")
        r = planning.recommend_courses(s["id"], max_hours=9)
        self.assertLessEqual(r["total_credit_hours"], 9)


@requires_database
class Audit(unittest.TestCase):
    def test_matches_group_progress_view(self):
        """Python audit must agree with the schema's student_group_progress view."""
        for s in all_students():
            a = audit.get_degree_audit(s["id"])
            view = {r["group_name"]: r for r in db.fetch_all(
                "SELECT group_name, required_courses, completed_courses FROM student_group_progress WHERE student_id = %(s)s",
                {"s": s["id"]})}
            for g in a["groups"]:
                v = view[g["group"]]
                self.assertEqual(g["required_courses"], v["required_courses"], g["group"])
                self.assertEqual(g["completed_courses"], v["completed_courses"], (s["student_number"], g["group"]))

    def test_complete_group_has_nothing_missing(self):
        for s in all_students():
            for g in audit.get_degree_audit(s["id"])["groups"]:
                if g["complete"]:
                    self.assertEqual(g["still_needed"], [])
                    self.assertEqual(g["slots_left"], 0)
                else:
                    self.assertTrue(g["still_needed"] or g["in_progress"])

    def test_hours(self):
        for s in all_students():
            a = audit.get_degree_audit(s["id"])
            self.assertEqual(a["remaining_hours_by_total_minus_earned"], max(a["total_hours_required"] - a["earned_hours"], 0))
            self.assertGreaterEqual(a["remaining_hours"], a["remaining_hours_by_total_minus_earned"])
            # earned = hours that count + surplus, so remaining = total - (earned - surplus)
            self.assertEqual(a["remaining_hours"], max(a["total_hours_required"] - (a["earned_hours"] - a["surplus_earned_hours"]), 0))


@requires_database
class RealScenarios(unittest.TestCase):
    """Hand-checked scenarios from the real catalog and seed students."""

    def test_final_term_student(self):
        r = planning.recommend_courses(pgshim.sid("20212001"))
        self.assertEqual([c["code"] for c in r["recommended"]], ["ECE492"])
        self.assertTrue(any("final term" in w for w in r["warnings"]))

    def test_probation_student_gets_exactly_minimum_load(self):
        r = planning.recommend_courses(pgshim.sid("20231002"))
        self.assertEqual(r["total_credit_hours"], 14)
        self.assertEqual(r["credit_limit"]["max_hours"], 14)

    def test_retake_comes_first(self):
        r = planning.recommend_courses(pgshim.sid("20222002"))
        self.assertEqual(r["recommended"][0]["code"], "ENG336")
        self.assertIn("retake", " ".join(r["recommended"][0]["why"]))

    def test_suspended_student_refused(self):
        self.assertIn("error", planning.recommend_courses(pgshim.sid("20233003")))

    def test_new_student_flagged_as_assumption(self):
        lim = student.get_credit_limit(pgshim.sid("20262001"), "MAIN")
        self.assertTrue(any("ASSUMPTION" in n for n in lim["notes"]))


@requires_database
class Estimate(unittest.TestCase):
    def test_estimate(self):
        for s in all_students():
            if s["status"] == "GRADUATED":
                self.assertIn("message", audit.estimate_remaining_semesters(s["id"]))
                continue
            e = audit.estimate_remaining_semesters(s["id"])
            self.assertGreaterEqual(e["estimated_semesters_realistic"], e["estimated_semesters_fastest"])
            self.assertGreaterEqual(e["estimated_semesters_fastest"], e["longest_prerequisite_chain"]["length"])
            if e["remaining_hours_after_current_term"] == 0:
                self.assertLessEqual(e["estimated_semesters_realistic"], e["longest_prerequisite_chain"]["length"])
        s = next(x for x in all_students() if x["status"] == "ACTIVE")
        a = audit.estimate_remaining_semesters(s["id"], hours_per_semester=10)
        self.assertEqual(a["load_used"]["realistic_hours_per_semester"], 10)


@requires_database
class Catalog(unittest.TestCase):
    def setUp(self):
        self.sid = next(x for x in all_students() if x["status"] == "ACTIVE")["id"]

    def test_code_normalisation(self):
        r = catalog.search_courses(self.sid, "elc 141")
        self.assertEqual(r["courses"][0]["code"], "ELC141")

    def test_search_by_name_and_empty(self):
        self.assertEqual(catalog.search_courses(self.sid, "Software Engineering")["courses"][0]["code"], "CCE333")
        self.assertIn("CCE321", [c["code"] for c in catalog.search_courses(self.sid, "الدوائر المنطقية")["courses"]])
        self.assertIn("error", catalog.search_courses(self.sid, "   "))

    def test_details_with_prereq_status(self):
        pre = db.fetch_one(
            """SELECT p.program_id, p.course_code, p.prereq_code FROM prerequisites p
               JOIN students s ON s.program_id = p.program_id WHERE s.id = %(s)s LIMIT 1""", {"s": self.sid})
        d = catalog.get_course_details(self.sid, pre["course_code"].lower())
        self.assertEqual(d["code"], pre["course_code"])
        self.assertIn(pre["prereq_code"], [p["code"] for p in d["prerequisites"]])
        self.assertTrue(all("student_status" in p for p in d["prerequisites"]))
        up = catalog.get_course_details(self.sid, pre["prereq_code"])
        self.assertIn(pre["course_code"], [u["code"] for u in up["unlocks_courses"]])

    def test_unknown_course(self):
        d = catalog.get_course_details(self.sid, "ZZZ999")
        self.assertIn("error", d)


@requires_database
class RealCatalog(unittest.TestCase):
    """Checks that only make sense with the real bylaws catalog."""

    def test_known_prerequisites(self):
        power = next(s for s in all_students() if s["student_number"] == "20221001")["id"]
        d = catalog.get_course_details(power, "EPM452")
        pre = {p["code"] for p in d["prerequisites"]}
        raw = {r["prereq_code"] for r in db.fetch_all(
            """SELECT prereq_code FROM prerequisites WHERE course_code = 'EPM452'
               AND program_id = (SELECT program_id FROM students WHERE student_number = '20221001')""")}
        self.assertEqual(pre, raw)

    def test_graduated_students_audit_complete(self):
        for s in all_students():
            if s["status"] == "GRADUATED":
                a = audit.get_degree_audit(s["id"])
                self.assertEqual(a["remaining_hours"], 0, s["student_number"])
                self.assertEqual(a["complete_groups"], a["total_groups"], s["student_number"])
                self.assertTrue(a["gpa_meets_graduation_minimum"])

    def test_new_students_get_assumed_band_and_plan(self):
        for num in ("20262001", "20263002"):
            sid = next(s for s in all_students() if s["student_number"] == num)["id"]
            lim = student.get_credit_limit(sid, "MAIN")
            self.assertTrue(any("ASSUMPTION" in n for n in lim["notes"]), num)
            r = planning.recommend_courses(sid)
            self.assertTrue(r["recommended"])
            self.assertGreaterEqual(r["total_credit_hours"], lim["min_hours"])

    def test_field_training_only_in_summer(self):
        for s in all_students():
            if s["status"] != "ACTIVE":
                continue
            for term in ("2026-SPRING", "2027-FALL"):
                rec = planning.recommend_courses(s["id"], term)["recommended"]
                self.assertFalse([c for c in rec if c["course_type"] == "TRAINING"], (s["student_number"], term))
            summer = planning.recommend_courses(s["id"], "2026-SUMMER")["recommended"]
            self.assertLessEqual(sum(1 for c in summer if c["course_type"] == "TRAINING"), 1)

    def test_no_silent_shortfall(self):
        """Either the minimum load is reached, or the result explains why not."""
        for s in all_students():
            if s["status"] != "ACTIVE":
                continue
            for term in ("2026-SPRING", "2027-FALL"):
                r = planning.recommend_courses(s["id"], term)
                lim = r["credit_limit"]
                if r["total_credit_hours"] < lim["min_hours"]:
                    txt = " ".join(r["warnings"])
                    self.assertTrue("minimum load" in txt or "final term" in txt, (s["student_number"], term, r["warnings"]))

    def test_final_term_student_detected(self):
        sid = next(s for s in all_students() if s["student_number"] == "20212001")["id"]
        r = planning.recommend_courses(sid)
        self.assertEqual(r["requirement_groups_still_open_after_this_term"], [])
        self.assertTrue(any("final term" in w for w in r["warnings"]))


if __name__ == "__main__":
    unittest.main()
