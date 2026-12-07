"""Wiring test for the 19 read-only tool wrappers.

If langchain_core is not installed (as in the offline sandbox this was written in), minimal stand-ins for
`tool` and `RunnableConfig` are injected so the wrapper logic (student_id injection, JSON output, error
handling) can still run. With the real library installed the real decorators are used and the test also
checks that `config` is hidden from the tool schema the model sees."""
import json
import sys
import types
import unittest

import pgshim  # noqa: F401

REAL = True
try:
    from langchain_core.runnables import RunnableConfig  # noqa: F401
    from langchain_core.tools import tool  # noqa: F401
except ImportError:
    REAL = False
    runnables = sys.modules.get("langchain_core.runnables") or types.ModuleType("langchain_core.runnables")
    runnables.RunnableConfig = dict
    tools_mod = types.ModuleType("langchain_core.tools")
    tools_mod.tool = lambda f: f
    pkg = sys.modules.get("langchain_core") or types.ModuleType("langchain_core")
    pkg.__path__ = getattr(pkg, "__path__", [])
    sys.modules.update({"langchain_core": pkg, "langchain_core.runnables": runnables, "langchain_core.tools": tools_mod})

from advisor import tools  # noqa: E402

EXPECTED = {
    "get_student_profile", "get_transcript", "get_academic_status", "search_courses", "get_course_details",
    "get_credit_limit", "check_prerequisites", "get_eligible_courses", "recommend_courses", "get_degree_audit",
    "estimate_remaining_semesters", "simulate_delay", "search_bylaws", "get_sections", "detect_conflicts",
    "suggest_alternatives", "optimize_schedule", "graduation_roadmap", "list_seat_alerts",
}


def name_of(t):
    return getattr(t, "name", None) or t.__name__


def call(t, **kw):
    fn = t.func if hasattr(t, "func") else t
    return json.loads(fn(**kw))


class Wiring(unittest.TestCase):
    def setUp(self):
        self.cfg = {"configurable": {"student_id": 1}}

    def test_all_specialist_tools(self):
        self.assertEqual({name_of(t) for t in tools.ALL_TOOLS}, EXPECTED)
        self.assertEqual(len(tools.ALL_TOOLS), 19)

    def test_every_tool_has_description(self):
        for t in tools.ALL_TOOLS:
            doc = getattr(t, "description", None) or t.__doc__
            self.assertTrue(doc and len(doc) > 40, name_of(t))

    @unittest.skipUnless(pgshim.DATABASE_READY, "needs the configured PostgreSQL demo database")
    def test_each_tool_returns_json(self):
        calls = {
            "get_student_profile": {}, "get_transcript": {}, "get_academic_status": {},
            "search_courses": {"query": "ELC141"}, "get_course_details": {"course": "ELC141"},
            "get_credit_limit": {}, "check_prerequisites": {"course": "ELC141"},
            "get_eligible_courses": {}, "recommend_courses": {}, "get_degree_audit": {},
            "estimate_remaining_semesters": {}, "simulate_delay": {"course": "ELC141"},
            "search_bylaws": {"query": "الإنذار الأكاديمي"}, "get_sections": {"term": "2026-SPRING"},
            "detect_conflicts": {"term": "2026-SPRING", "course_codes": ["CCE452", "CCE442"]},
            "suggest_alternatives": {"course_code": "CCE452"},
            "optimize_schedule": {"term": "2026-SPRING", "course_codes": ["CCE452", "CCE442"]},
            "graduation_roadmap": {}, "list_seat_alerts": {},
        }
        public_tools = {"search_bylaws", "get_sections", "detect_conflicts"}
        for t in tools.ALL_TOOLS:
            kw = dict(calls[name_of(t)])
            if name_of(t) not in public_tools:
                kw["config"] = self.cfg
            out = call(t, **kw)
            self.assertIsInstance(out, dict)
            self.assertNotIn("error", out, name_of(t))

    @unittest.skipUnless(pgshim.DATABASE_READY, "needs the configured PostgreSQL demo database")
    def test_student_is_taken_from_config(self):
        self.cfg["configurable"]["student_id"] = pgshim.sid("20221001")
        other = pgshim.sid("20231002")
        a = call(tools.get_student_profile, config=self.cfg)
        b = call(tools.get_student_profile, config={"configurable": {"student_id": other}})
        self.assertEqual(a["student_number"], "20221001")
        self.assertEqual(b["student_number"], "20231002")

    def test_missing_student_returns_error_not_exception(self):
        out = call(tools.get_degree_audit, config={"configurable": {}})
        self.assertIn("error", out)

    def test_arabic_not_escaped(self):
        fn = tools.search_bylaws.func if hasattr(tools.search_bylaws, "func") else tools.search_bylaws
        self.assertIn("مادة", fn(query="الإنذار الأكاديمي"))

    @unittest.skipUnless(REAL, "needs real langchain_core")
    def test_config_hidden_from_model_schema(self):
        for t in tools.ALL_TOOLS:
            self.assertNotIn("config", t.args, name_of(t))
            self.assertNotIn("student_id", t.args, name_of(t))


if __name__ == "__main__":
    unittest.main()
