"""Chat workflows through the real graph wiring: exception drafting, human confirmation, registration redirect.
Uses in-memory stores and a fake LLM, so it needs neither PostgreSQL nor an API key."""
import unittest

import fake_langgraph
fake_langgraph.install()
from fakes import MemoryStore, make_facts_loader  # noqa: E402,F401
from test_exception_logic import PROF, facts as exc_facts  # noqa: E402

from advisor import approval, agent, terms  # noqa: E402
from advisor.services import exception_requests as X, registration, student  # noqa: E402

SID = 1
RENAME = {"A1": "ABC101", "A2": "ABC102", "A3": "ABC103", "A4": "ABC104", "A5": "ABC105", "B1": "ABC201", "B2": "ABC202"}


def chat_facts():
    f = exc_facts()
    e = f["elig"]
    for key in ("eligible", "conditional", "blocked"):
        e[key] = [{**c, "code": RENAME.get(c["code"], c["code"])} for c in e[key]]
    f["info"] = {RENAME.get(k, k): v for k, v in f["info"].items()}
    return f


class FakeLLM:
    def invoke(self, messages):
        class R: content = "{}"
        r = R()
        text = messages[0].content if messages else ""
        if "final response node" in text:
            import json, re
            payload = json.loads(text.split("DATABASE/TOOL RESULTS JSON:\n", 1)[1])
            r.content = "ANSWER:" + str((payload.get("exception_result") or {}).get("mode")) + ":" + str(payload.get("approval_status"))
        return r


class ChatWorkflows(unittest.TestCase):
    def setUp(self):
        approval.clear()
        self.store = MemoryStore()
        self._patched = []
        def patch(obj, name, value):
            self._patched.append((obj, name, getattr(obj, name)))
            setattr(obj, name, value)
        patch(terms, "current_term", lambda: "2026-FALL")
        patch(terms, "next_term", lambda include_summer=False: "2026-SPRING")
        patch(X, "PgStore", lambda: self.store)
        patch(X, "_load_facts", lambda sid, term: chat_facts())
        patch(student, "get_student_profile", lambda sid: {"student_number": "20223003", "name": "T", "status": "ACTIVE", "program": {"code": "CCE", "name": "x"},
              "level_name": "L4", "cumulative_gpa": 3.1, "earned_hours": 100, "next_term": "2026-SPRING", "next_term_label": "Spring 2027"})
        patch(student, "get_transcript", lambda sid, **k: {"count": 0, "terms": []})
        patch(student, "get_academic_status", lambda sid: {"status": "ACTIVE"})
        patch(student, "get_credit_limit", lambda sid, tt=None: {"min_hours": 12, "max_hours": 18})
        patch(agent, "search_bylaws", lambda q, top_k=4: {"results": [{"citation": "Art. 15", "article": "15", "text": "..."}]})
        patch(registration, "get_registration", lambda sid, term, store=None: None)
        self.graph = agent.build_graph(llm=FakeLLM())
        self.n = 0

    def tearDown(self):
        for obj, name, old in reversed(self._patched):
            setattr(obj, name, old)

    def say(self, text, thread="t1"):
        cfg = {"configurable": {"student_id": SID, "thread_id": thread}, "recursion_limit": 40}
        res = self.graph.invoke({"messages": [("user", text)]}, cfg)
        return res

    def rows(self):
        return self.store.d["exceptions"]

    def test_prerequisite_waiver_request_is_refused_and_nothing_is_stored(self):
        res = self.say("محتاج أسجل مادة مش مستوفي شرطها السابق. ينفع أقدم طلب استثناء للمرشد الأكاديمي؟")
        self.assertEqual(res["exception_result"]["mode"], "refused")
        self.assertIn("Art. 11", res["exception_result"]["check"]["reasons"][0])
        self.assertEqual(self.rows(), {})
        self.assertIsNone(res.get("pending_action"))
        # even an explicit "confirm" right afterwards cannot submit anything
        res = self.say("confirm")
        self.assertEqual(res["approval_status"], "NOTHING_PENDING")
        self.assertEqual(self.rows(), {})

    def test_draft_then_confirm_submits_exactly_once(self):
        res = self.say("I want an exception to take ABC101 ABC102 ABC103 ABC104 ABC105 (more hours than the limit) because I am graduating this term")
        self.assertEqual(res["exception_result"]["mode"], "draft", res["exception_result"])
        self.assertEqual(res["approval_status"], "AWAITING_CONFIRMATION")
        self.assertIn("CONFIRM", res["response"])
        no = res["exception_result"]["draft"]["request_no"]
        self.assertEqual(self.rows()[no]["status"], "DRAFT")                      # drafted, NOT submitted
        res = self.say("confirm")
        self.assertEqual(res["exception_result"]["mode"], "submitted")
        self.assertEqual(self.rows()[no]["status"], "PENDING")
        res = self.say("confirm")                                                  # second confirm does nothing
        self.assertEqual(res["approval_status"], "NOTHING_PENDING")
        self.assertEqual(self.rows()[no]["status"], "PENDING")
        self.assertEqual(sum(1 for a in self.store.d["audit"] if a[1] == "EXCEPTION_SUBMITTED"), 1)

    def test_natural_language_one_course_overload_asks_for_full_plan_then_drafts(self):
        first = self.say("I want to take one extra course above my credit limit because I need it to graduate on time")
        self.assertEqual(first["intent"], "EXCEPTION")
        self.assertEqual(first["exception_result"]["mode"], "need_info")
        self.assertIn("course_codes", first["exception_result"]["check"]["missing"])
        self.assertNotIn("{", first["response"])
        self.assertIn("complete proposed course list", first["response"])
        self.assertEqual(self.rows(), {})

        second = self.say("ABC101 ABC102 ABC103 ABC104 ABC105")
        self.assertEqual(second["exception_result"]["mode"], "draft", second["exception_result"])
        self.assertEqual(second["exception_result"]["check"]["params"]["load_direction"], "ABOVE_MAXIMUM")
        self.assertEqual(second["exception_result"]["draft"]["justification"], "I need it to graduate on time")
        self.assertEqual(len(self.rows()), 1)

    def test_missing_justification_is_asked_for_then_draft_is_built_from_the_students_answer(self):
        res = self.say("exception to take ABC101 ABC102 ABC103 ABC104 ABC105 more hours than the limit")
        self.assertEqual(res["exception_result"]["mode"], "need_info")
        self.assertIn("justification", res["exception_result"]["check"]["missing"])
        self.assertEqual(self.rows(), {})
        res = self.say("I am in my final semester and need these courses to graduate")
        self.assertEqual(res["exception_result"]["mode"], "draft", res["exception_result"])
        no = res["exception_result"]["draft"]["request_no"]
        self.assertEqual(self.rows()[no]["justification"], "I am in my final semester and need these courses to graduate")

    def test_course_codes_are_not_mistaken_for_a_missing_justification(self):
        first = self.say("I need an exception to exceed my credit limit")
        self.assertEqual(first["exception_result"]["mode"], "need_info")
        self.assertIn("justification", first["exception_result"]["check"]["missing"])
        second = self.say("ABC101 ABC102 ABC103 ABC104 ABC105")
        self.assertEqual(second["exception_result"]["mode"], "need_info")
        self.assertIn("justification", second["exception_result"]["check"]["missing"])
        self.assertEqual(self.rows(), {})
        third = self.say("I need these courses to graduate this term")
        self.assertEqual(third["exception_result"]["mode"], "draft")
        draft = third["exception_result"]["draft"]
        self.assertEqual(draft["justification"], "I need these courses to graduate this term")

    def test_confirmation_only_applies_to_the_immediately_previous_proposal(self):
        res = self.say("I want an exception to take ABC101 ABC102 ABC103 ABC104 ABC105 more hours than the limit because I am graduating")
        no = res["exception_result"]["draft"]["request_no"]
        moved_on = self.say("What is my GPA?")                                      # student moves on
        self.assertEqual(moved_on["intent"], "PROFILE")
        self.assertIsNone(moved_on.get("pending_action"))
        self.assertEqual(self.rows()[no]["status"], "CANCELLED")
        res = self.say("confirm")
        self.assertEqual(res["approval_status"], "NOTHING_PENDING")
        self.assertEqual(self.rows()[no]["status"], "CANCELLED")

    def test_unrelated_question_is_not_consumed_as_exception_justification(self):
        first = self.say("exception to take ABC101 ABC102 ABC103 ABC104 ABC105 more hours than the limit")
        self.assertEqual(first["exception_result"]["mode"], "need_info")
        self.assertIn("justification", first["exception_context"]["awaiting"])

        followup = self.say("What is my GPA?")
        self.assertEqual(followup["intent"], "PROFILE")
        self.assertIsNone(followup.get("exception_context"))
        self.assertNotIn("What is my GPA?", str(followup.get("exception_result", {})))

    def test_requested_exception_justification_is_still_accepted(self):
        first = self.say("exception to take ABC101 ABC102 ABC103 ABC104 ABC105 more hours than the limit")
        self.assertEqual(first["exception_result"]["mode"], "need_info")
        followup = self.say("I am in my final semester and need these courses to graduate")
        self.assertEqual(followup["exception_result"]["mode"], "draft")
        self.assertEqual(followup["exception_result"]["draft"]["justification"],
                         "I am in my final semester and need these courses to graduate")

    def test_cancel_discards_the_draft(self):
        res = self.say("I want an exception to take ABC101 ABC102 ABC103 ABC104 ABC105 more hours than the limit because I am graduating")
        no = res["exception_result"]["draft"]["request_no"]
        res = self.say("cancel")
        self.assertEqual(res["approval_status"], "DECLINED")
        self.assertEqual(self.rows()[no]["status"], "CANCELLED")

    def test_unsupported_request_type_lists_supported_ones(self):
        res = self.say("I need a special exception please")
        self.assertEqual(res["exception_result"]["mode"], "need_type")
        self.assertTrue(any(t["type"] == "COURSE_WITHDRAWAL" for t in res["exception_result"]["supported"]))

    def test_status_request(self):
        res = self.say("I want an exception to take ABC101 ABC102 ABC103 ABC104 ABC105 more hours than the limit because I am graduating")
        no = res["exception_result"]["draft"]["request_no"]
        self.say("confirm")
        X.decide_request(no, "APPROVED", "advisor_admin", "ok", store=self.store)
        res = self.say(f"what is the status of request {no}")
        self.assertEqual(res["exception_result"]["requests"][0]["status"], "APPROVED")

    def test_registration_in_chat_redirects_and_writes_nothing(self):
        res = self.say("سجل لي شعب المواد دي")
        self.assertIn("Registration", res["response"])
        self.assertEqual(self.store.d["registrations"], {})

    def test_greeting_skips_profile_and_rules_database_work(self):
        res = self.say("hello")
        self.assertEqual(res["intent"], "GENERAL")
        self.assertIn("Hello! I can help you with:", res["response"])
        self.assertFalse(any("Student Profile Agent" in step for step in res.get("tool_trace", [])))
        self.assertFalse(any("Academic Rules Agent" in step for step in res.get("tool_trace", [])))

    def test_bylaw_question_skips_unrelated_student_profile_load(self):
        res = self.say("What do the bylaws say about the maximum credit hours?")
        self.assertEqual(res["intent"], "POLICY")
        self.assertTrue(res.get("policy_result", {}).get("results"))
        self.assertFalse(any("Student Profile Agent" in step for step in res.get("tool_trace", [])))
        res = self.say("register me for ABC101 and ABC102")
        self.assertIn("Registration page", res["response"])
        self.assertEqual(self.store.d["registrations"], {})

    def test_write_function_refuses_without_the_graphs_approval(self):
        res = self.say("I want an exception to take ABC101 ABC102 ABC103 ABC104 ABC105 more hours than the limit because I am graduating")
        no = res["exception_result"]["draft"]["request_no"]
        with self.assertRaises(approval.ApprovalError):
            X.submit_request(SID, no, None, store=self.store, facts=chat_facts())
        self.assertEqual(self.rows()[no]["status"], "DRAFT")


if __name__ == "__main__":
    unittest.main()
