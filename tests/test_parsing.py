"""Deterministic text helpers: confirmation, registration phrases, exception types. No database needed."""
import unittest

import fakes  # noqa: F401  (sets sys.path)
from advisor import parsing as P


class Parsing(unittest.TestCase):
    def test_confirm_and_cancel_are_exact_words_only(self):
        for t in ["confirm", "Yes", "تمام", "أؤكد", "ok", "تأكيد"]:
            self.assertTrue(P.is_confirmation(t), t)
        for t in ["yes but change the course", "I do not confirm", "confirm CCE331 delay please", "what if I confirm"]:
            self.assertFalse(P.is_confirmation(t), t)
        for t in ["cancel", "no", "إلغاء", "لا"]:
            self.assertTrue(P.is_cancellation(t), t)
        self.assertFalse(P.is_cancellation("cancel my registration"))

    def test_how_to_register_routes_to_registration_page_instead_of_eligibility(self):
        for question in ("How do I register for CCE452?", "How can I enroll in CCE452?", "ازاي اسجل CCE452؟"):
            result = P.classify_workflow_intent(question)
            self.assertEqual(result, "REGISTRATION", question)

    def test_registration_phrases(self):
        self.assertEqual(P.classify_workflow_intent("سجل لي شعب المواد دي"), "REGISTRATION")
        self.assertEqual(P.classify_workflow_intent("register me for CCE452"), "REGISTRATION")
        self.assertEqual(P.classify_workflow_intent("show my registration"), "REGISTRATION_VIEW")
        self.assertIsNone(P.classify_workflow_intent("Can I take CCE452 next term?"))
        self.assertIsNone(P.classify_workflow_intent("Can I register for CCE452?"))
        self.assertIsNone(P.classify_workflow_intent("May I enroll in CCE452?"))
        self.assertIsNone(P.classify_workflow_intent("What if I delay CCE331?"))
        self.assertEqual(P.parse_registration_request("drop CCE331 and add CCE442")["drop"], ["CCE331"])
        self.assertEqual(P.parse_registration_request("replace CCE331 with CCE442")["add"], ["CCE442"])

    def test_exception_types_and_intent(self):
        q = "محتاج أسجل مادة مش مستوفي شرطها السابق. ينفع أقدم طلب استثناء للمرشد الأكاديمي؟"
        self.assertEqual(P.classify_workflow_intent(q), "EXCEPTION")
        self.assertEqual(P.detect_exception_type(q), "PREREQUISITE_WAIVER")
        self.assertEqual(P.detect_exception_type("exception to take 23 hours"), "CREDIT_LOAD_OVERRIDE")
        self.assertEqual(P.classify_workflow_intent("I need an underload exception for next term"), "EXCEPTION")
        self.assertEqual(P.detect_exception_type("I need an underload exception for next term"), "CREDIT_LOAD_OVERRIDE")
        self.assertEqual(P.classify_workflow_intent("I want to withdraw from CCE331"), "EXCEPTION")
        self.assertEqual(
            P.classify_workflow_intent("I want to take one extra course above my credit limit because I need it to graduate on time"),
            "EXCEPTION",
        )
        self.assertEqual(P.detect_exception_type("I want to take one extra course above my credit limit"), "CREDIT_LOAD_OVERRIDE")
        self.assertIsNone(P.classify_workflow_intent("What is my credit limit?"))
        self.assertEqual(P.classify_workflow_intent("status of request EX-000012"), "EXCEPTION_STATUS")
        self.assertEqual(P.extract_request_no("status of ex-000012"), "EX-000012")

    def test_justification_is_copied_not_invented(self):
        self.assertEqual(P.extract_justification("exception please because I am graduating"), "I am graduating")
        self.assertIsNone(P.extract_justification("I want an exception"))


if __name__ == "__main__":
    unittest.main()
