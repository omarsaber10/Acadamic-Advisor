"""Workflow-graph smoke tests. No external LLM API is required by these tests."""
import unittest

import pgshim

try:
    from langchain_core.messages import AIMessage
    from advisor.agent import build_graph
    HAVE_GRAPH = True
except ImportError:
    HAVE_GRAPH = False


class FakeLLM:
    def invoke(self, messages):
        # The Supervisor consumes routing JSON; the final answer node can safely use a short fixed answer.
        last = messages[-1]
        text = str(getattr(last, "content", ""))
        if "Return JSON only" in str(getattr(messages[0], "content", "")):
            return AIMessage(content='{"intent":"PROFILE","goal":"review profile","target_course":null,"unavailable_days":[]}')
        return AIMessage(content="Deterministic workflow smoke-test response.")


@unittest.skipUnless(HAVE_GRAPH and pgshim.DATABASE_READY,
                     "needs langgraph, langchain_core and the configured PostgreSQL demo database")
class AgentFlow(unittest.TestCase):
    def test_profile_route_builds_shared_state_and_trace(self):
        graph = build_graph(llm=FakeLLM())
        student_id = __import__("advisor.db", fromlist=["fetch_one"]).fetch_one(
            "SELECT id FROM students WHERE student_number = '20221001'"
        )["id"]
        result = graph.invoke(
            {"messages": [("user", "What is my GPA?")]},
            {"configurable": {"student_id": student_id, "thread_id": "test-profile-route"}, "recursion_limit": 30},
        )
        self.assertEqual(result["intent"], "PROFILE")
        self.assertIn("cumulative_gpa", result["profile"])
        self.assertTrue(any("Student Profile Agent" in step for step in result["tool_trace"]))
        self.assertTrue(any("Academic Rules Agent" in step for step in result["tool_trace"]))
        self.assertIn("response", result)


if __name__ == "__main__":
    unittest.main()
