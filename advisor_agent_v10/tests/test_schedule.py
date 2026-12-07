"""Integration tests for the Schedule & Conflict Agent's deterministic section tools."""
import unittest

import pgshim  # noqa: F401
from advisor import db
from advisor.services import rules, schedule


@unittest.skipUnless(pgshim.DATABASE_READY, "needs the configured PostgreSQL demo database")
class ScheduleFixtures(unittest.TestCase):
    TERM = "2026-SPRING"

    def section_id(self, course_code, section_code):
        row = db.fetch_one(
            """SELECT id FROM course_sections
               WHERE term = %(term)s AND course_code = %(course)s AND section_code = %(section)s""",
            {"term": self.TERM, "course": course_code, "section": section_code},
        )
        self.assertIsNotNone(row, (course_code, section_code))
        return int(row["id"])

    def test_deliberate_conflict_is_detected(self):
        ids = [self.section_id("CCE452", "S1"), self.section_id("CCE442", "S1")]
        result = schedule.detect_conflicts(term=self.TERM, section_ids=ids)
        self.assertGreaterEqual(result["conflict_count"], 1)
        self.assertFalse(result["is_conflict_free"])
        self.assertEqual(result["conflicts"][0]["day"], "TUESDAY")

    def test_alternate_section_repairs_conflict(self):
        ids = [self.section_id("CCE452", "S1"), self.section_id("CCE442", "S2")]
        result = schedule.detect_conflicts(term=self.TERM, section_ids=ids)
        self.assertEqual(result["conflict_count"], 0)
        self.assertTrue(result["is_conflict_free"])

    def test_solver_finds_alternate_section(self):
        sid = db.fetch_one("SELECT id FROM students WHERE student_number = '20223003'")["id"]
        result = schedule.build_schedule(sid, self.TERM, ["CCE452", "CCE442"])
        self.assertTrue(result["success"], result)
        assignments = {x["course_code"]: x for x in result["assigned_sections"]}
        self.assertEqual(set(assignments), {"CCE452", "CCE442"})
        self.assertEqual(assignments["CCE442"]["section_code"], "S2")
        self.assertTrue(result["schedule_data_is_synthetic"])

    def test_full_section_is_never_offered_as_available(self):
        result = schedule.get_sections(self.TERM, "CCE452", include_full=True)
        sections = {x["section_code"]: x for x in result["sections"]}
        self.assertEqual(sections["S2"]["seats_available"], 0)
        opened = schedule.get_sections(self.TERM, "CCE452", include_full=False)
        self.assertNotIn("S2", {x["section_code"] for x in opened["sections"]})

    def test_missing_course_section_is_not_reported_as_conflict_free(self):
        result = schedule.detect_conflicts(term=self.TERM, course_codes=["ZZZ999"])
        self.assertEqual(result["courses_without_available_sections"], ["ZZZ999"])
        self.assertFalse(result["is_conflict_free"])

    def test_prerequisite_checker_exposes_missing_requirement(self):
        candidate = db.fetch_one(
            """SELECT s.id AS student_id, p.course_code
               FROM students s
               JOIN prerequisites p ON p.program_id = s.program_id AND p.kind = 'PRE'
               WHERE s.status = 'ACTIVE'
                 AND NOT EXISTS (
                     SELECT 1 FROM enrollments e JOIN grade_scale g ON g.letter = e.grade
                     WHERE e.student_id = s.id AND e.course_code = p.course_code
                       AND e.status = 'COMPLETED' AND g.is_passing
                 )
                 AND NOT EXISTS (
                     SELECT 1 FROM enrollments e JOIN grade_scale g ON g.letter = e.grade
                     WHERE e.student_id = s.id AND e.course_code = p.prereq_code
                       AND e.status = 'COMPLETED' AND g.is_passing
                 )
               ORDER BY s.student_number, p.course_code LIMIT 1"""
        )
        self.assertIsNotNone(candidate, "seed data should include an unmet prerequisite case")
        result = rules.check_prerequisites(candidate["student_id"], candidate["course_code"], self.TERM)
        self.assertTrue(result.get("missing_prerequisites") or result.get("conditional_requirements") or result.get("reasons_not_eligible"), result)
        self.assertFalse(result.get("eligible_now", False))

    def test_unavailable_day_is_respected(self):
        sid = db.fetch_one("SELECT id FROM students WHERE student_number = '20223003'")["id"]
        result = schedule.build_schedule(sid, self.TERM, ["CCE442"], ["TUESDAY"])
        self.assertTrue(result["success"], result)
        self.assertNotIn("TUESDAY", {m["day"] for section in result["assigned_sections"] for m in section["meeting_times"]})


if __name__ == "__main__":
    unittest.main()
