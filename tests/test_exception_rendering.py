"""The exception replies must be readable text, never raw JSON, and drafts must say how to confirm."""
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import unittest
import fake_langgraph
fake_langgraph.install()
from advisor import agent  # noqa: E402
from langchain_core.messages import HumanMessage  # noqa: E402

REFUSED = {"mode": "refused", "check": {"title": "Register a course without passing its prerequisite", "bylaw_ref": "Art. 11-و",
           "reasons": ["No waiver exists."], "alternatives": ["Register the prerequisite first."], "checks": []},
           "policy_refs": [{"citation": "مادة (11): خطة الدراسة", "article": 11}]}


class Rendering(unittest.TestCase):
    def test_refused_is_text(self):
        s = agent._render_exception_result(REFUSED, "I need an exception")
        self.assertNotIn('"mode"', s)
        self.assertIn("not allowed by the bylaws", s)
        self.assertIn("Register the prerequisite first.", s)
        self.assertIn("nothing was sent", s)

    def test_refused_arabic(self):
        s = agent._render_exception_result(REFUSED, "محتاج استثناء")
        self.assertIn("غير مسموح", s)

    def test_draft_has_confirm_footer(self):
        res = {"mode": "draft", "check": {"required_documents": ["Form"]}, "information_sent": {"student_number": "1", "name": "A", "program": "CCE", "cumulative_gpa": 3.0, "earned_hours": 100},
               "draft": {"request_no": "EX-1", "title": "T", "bylaw_ref": "B", "term": "2026-SPRING", "course_codes": ["CCE452"], "approver": "Council", "justification": "because"}}
        s = agent._render_exception_result(res, "x") + agent._confirmation_footer("x")
        self.assertIn("EX-1", s); self.assertIn("CONFIRM", s); self.assertIn("NOT been submitted", s)

    def test_status_and_submitted(self):
        r = {"request_no": "EX-1", "title": "T", "status": "PENDING", "term": "2026-SPRING", "course_codes": ["A"], "decision_note": None}
        self.assertIn("PENDING", agent._render_exception_result({"mode": "status", "requests": [r]}, "x"))
        self.assertIn("EX-1", agent._render_exception_result({"mode": "submitted", "ok": True, "request": r}, "x"))

    def test_fallback_never_dumps_json(self):
        st = {"intent": "EXCEPTION", "exception_result": REFUSED}
        self.assertNotIn('"mode"', agent._fallback_answer("q", st))

    def test_profile_answer_is_formatted_not_raw_json(self):
        state = {
            "intent": "PROFILE",
            "profile": {"program": {"name": "Computer and Control Engineering"}, "status": "ACTIVE",
                        "cumulative_gpa": 3.25, "earned_hours": 96, "in_progress_hours": 15,
                        "remaining_hours": 42, "next_term_label": "Spring 2027"},
            "academic_status": {"status": "ACTIVE", "cumulative_gpa": 3.25, "earned_hours": 96,
                                 "in_progress_hours": 15, "remaining_hours": 42,
                                 "degree_audit": {"complete_groups": 4, "total_groups": 7}},
            "rules_result": {"credit_limit": {"min_hours": 12, "max_hours": 18, "max_courses": 6}},
        }
        answer = agent._fallback_answer("What is my GPA?", state)
        self.assertIn("Your academic summary", answer)
        self.assertIn("3.25", answer)
        self.assertIn("96", answer)
        self.assertIn("Minimum: 12 hours", answer)
        self.assertIn("Maximum: 18 hours", answer)
        self.assertNotIn('"cumulative_gpa"', answer)
        self.assertNotIn("{", answer)

    def test_prerequisite_answer_explains_the_decision(self):
        state = {
            "intent": "PREREQUISITE", "target_course": "CCE452",
            "rules_result": {"course_check": {"course_code": "CCE452", "course_name": "Control Systems",
                "term": "2026-SPRING", "eligible_now": False, "conditional": False,
                "prerequisites": [{"code": "CCE331", "status": "not_passed"}],
                "missing_prerequisites": ["CCE331"],
                "reasons_not_eligible": ["Missing passed prerequisite(s): CCE331"]}},
        }
        answer = agent._fallback_answer("Can I take CCE452?", state)
        self.assertIn("not currently eligible", answer)
        self.assertIn("CCE331", answer)
        self.assertNotIn('"eligible_now"', answer)

    def test_general_and_unrelated_questions_do_not_become_random_plans(self):
        self.assertEqual(agent._fallback_answer("hello", {"intent": "GENERAL"}).splitlines()[0], "Hello! I can help you with:")
        class NeverCall:
            def invoke(self, messages):
                raise AssertionError("The model should not be called for greetings or unrelated requests")
        for question in ("hello", "what is the capital of France?"):
            state = {"messages": [HumanMessage(content=question)]}
            routed = agent._supervisor_node(state, NeverCall())
            self.assertEqual(routed["intent"], "GENERAL")
        self.assertEqual(agent._after_rules({"intent": "GENERAL"}), "response_agent")

    def test_credit_limit_question_is_not_misrouted_to_prerequisite_check(self):
        self.assertEqual(agent.classify_request("How many credit hours can I take next term?"), "PROFILE")

    def test_numeric_course_load_question_is_not_misrouted_to_prerequisite_check(self):
        for question in ("Can I take 18 credit hours?", "May I register 6 courses next term?"):
            self.assertEqual(agent.classify_request(question), "PROFILE", question)

    def test_register_eligibility_questions_use_academic_rules_not_registration_command(self):
        question = "Can I register for CCE452 next term?"
        self.assertEqual(agent.classify_request(question), "PREREQUISITE")
        routed = agent._supervisor_node({"messages": [HumanMessage(content=question)]}, object())
        self.assertEqual(routed["intent"], "PREREQUISITE")
        self.assertEqual(routed["target_course"], "CCE452")

    def test_profile_synonyms_are_classified_without_an_llm(self):
        for question in ("What is my CGPA?", "How many credit hours have I earned?",
                         "How many credits do I have left?", "Show my academic standing"):
            self.assertEqual(agent.classify_request(question), "PROFILE", question)

    def test_arabic_profile_uses_arabic_missing_values_and_status(self):
        answer = agent._render_profile_answer("ما هو معدلي؟", {
            "profile": {"status": "ACTIVE", "program": {"name": "CCE"}},
            "academic_status": {"status": "ACTIVE"},
        })
        self.assertIn("نشط", answer)
        self.assertIn("غير متاح في السجل", answer)
        self.assertNotIn("not available", answer)

    def test_arabic_course_eligibility_extracts_course_code(self):
        question = "هل أقدر أسجل مادة CCE452 الترم القادم؟"
        routed = agent._supervisor_node({"messages": [HumanMessage(content=question)]}, object())
        self.assertEqual(routed["intent"], "PREREQUISITE")
        self.assertEqual(routed["target_course"], "CCE452")

    def test_known_requests_do_not_need_llm_routing(self):
        class NeverCall:
            def invoke(self, messages):
                raise AssertionError("Deterministically classifiable requests must not call the LLM")
        routed = agent._supervisor_node({"messages": [HumanMessage(content="What is my GPA?")]}, NeverCall())
        self.assertEqual(routed["intent"], "PROFILE")



if __name__ == "__main__":
    unittest.main()
