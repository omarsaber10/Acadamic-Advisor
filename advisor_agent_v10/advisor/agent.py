"""LangGraph orchestration for the advisor chat: Supervisor + specialist agents + a General Advisor.

Supervisor -> Student Profile -> Academic Rules -> Course Planning -> Schedule & Conflict -> Response
       |-> (ROADMAP) Profile -> Rules -> Course Planning (multi-term roadmap) -> Response
       |-> (MONITOR) Monitoring agent: create / list seat watches (n8n delivers the alerts) -> Response
       |-> (GENERAL) General Advisor agent: LLM + READ-ONLY tools for questions no specialist covers
       |-> direct response / exception status / human review when the request does not need profile data
       |-> Exception & Approval -> (human review on the next turn) -> Response

Academic calculations, timetable checks and bylaw exception checks are deterministic Python/database operations.
The LLM routes ambiguous requests and powers the General Advisor agent, which answers free-form questions by
calling read-only tools (it can never register, submit or approve anything). Specialist answers and all
validation remain deterministic.
Registration is NOT an agent: it is done in the Streamlit Registration page. The chat never writes registrations.
The only write the chat can make is submitting an exception request, and only after the student replies
CONFIRM to the draft shown in the previous turn (see human_review_node and advisor/approval.py).
"""
from __future__ import annotations

import json
import re
from typing import Annotated, TypedDict

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages

import time

from . import approval, config as app_config, db, parsing, terms
from .llm import get_llm
from .rag.index import search_bylaws
from .services import (audit, catalog, exception_requests, monitoring, planning, registration, roadmap, rules,
                       schedule, student)

VALID_INTENTS = {"PROFILE", "POLICY", "PREREQUISITE", "PLANNING", "SCHEDULE", "WHAT_IF", "ROADMAP", "MONITOR", "GENERAL"}

ROADMAP_PHRASES = [
    "roadmap", "graduation plan", "when will i graduate", "when can i graduate", "how many semesters",
    "how many terms", "semesters left", "terms left", "plan for each semester", "plan for every semester",
    "graduate in", "graduate within", "خطة لكل ترم", "خطة لكل فصل", "خطة التخرج", "خطة تخرج", "امتى هتخرج",
    "إمتى هتخرج", "امتى اتخرج", "إمتى أتخرج", "متى أتخرج", "متى اتخرج", "متى سأتخرج", "كام ترم", "كام فصل",
    "عدد الترمات", "عدد الفصول", "الترمات الجاية", "باقي كام ترم", "فاضل كام ترم", "فاضلي كام ترم",
]
GRAD_WORDS = ["أتخرج", "اتخرج", "هتخرج", "تخرجي", "التخرج", "graduat"]
TERM_WORDS = ["ترمات", "ترم", "فصول", "فصلين", "ترمين", "semester", "terms"]
MONITOR_PHRASES = [
    "بلغني", "بلّغني", "نبهني", "نبّهني", "ابعتلي تنبيه", "ابعت لي تنبيه", "عرفني لما", "عرّفني لما",
    "لما يتفتح مكان", "لو اتفتح مكان", "لما يفضى مكان", "لو فضي مكان", "لو فضى مكان", "تنبيه مقعد",
    "تنبيهات المقاعد", "تنبيهاتي", "راقب", "تابع لي", "notify me", "alert me", "let me know when",
    "seat alert", "watch the section", "watch this course", "my alerts", "my seat alerts",
]
_AR_NUMBERS = {"واحد": 1, "اتنين": 2, "اثنين": 2, "إثنين": 2, "تلات": 3, "تلاتة": 3, "ثلاث": 3, "ثلاثة": 3,
               "اربع": 4, "أربع": 4, "اربعة": 4, "أربعة": 4, "خمس": 5, "خمسة": 5, "ست": 6, "ستة": 6}


def _target_terms(question: str) -> int | None:
    """'3 ترمات' / '٣ فصول' / 'تلات ترمات' / 'in 3 semesters' / 'ترمين' -> int."""
    q = (question or "").translate(str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")).lower()
    m = re.search(r"(\d{1,2})\s*(?:ترم|ترمات|فصل|فصول|سمستر|semesters?|terms?)", q)
    if m:
        return int(m.group(1))
    if "ترمين" in q or "فصلين" in q or "two semesters" in q or "two terms" in q:
        return 2
    for word, n in _AR_NUMBERS.items():
        if re.search(rf"{word}\s*(?:ترم|ترمات|فصول)", q):
            return n
    for word, n in {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6}.items():
        if re.search(rf"\b{word}\s+(?:semesters?|terms?)", q):
            return n
    return None


def _is_roadmap(q: str) -> bool:
    if any(p in q for p in ROADMAP_PHRASES):
        return True
    return any(g in q for g in GRAD_WORDS) and any(t in q for t in TERM_WORDS) and _target_terms(q) is not None


def _is_monitor(q: str) -> bool:
    return any(p in q for p in MONITOR_PHRASES)
DAY_TOKENS = {
    "monday": "MONDAY", "tuesday": "TUESDAY", "wednesday": "WEDNESDAY", "thursday": "THURSDAY",
    "friday": "FRIDAY", "saturday": "SATURDAY", "sunday": "SUNDAY",
    "الاثنين": "MONDAY", "الإثنين": "MONDAY", "الثلاثاء": "TUESDAY", "الأربعاء": "WEDNESDAY",
    "الاربعاء": "WEDNESDAY", "الخميس": "THURSDAY", "الجمعة": "FRIDAY", "السبت": "SATURDAY",
    "الأحد": "SUNDAY", "الاحد": "SUNDAY",
}


class AdvisorState(TypedDict, total=False):
    messages: Annotated[list[AnyMessage], add_messages]
    intent: str
    user_goal: str
    term: str | None
    target_course: str | None
    requested_codes: list[str]
    preferences: dict
    student_context: str
    profile: dict
    transcript: dict
    academic_status: dict
    rules_result: dict
    policy_result: dict
    planning_result: dict
    requested_plan_validation: dict
    schedule_result: dict
    retry_count: int
    exclude_codes: list[str]
    force_recommendation: bool
    needs_replanning: bool
    validation_errors: list
    tool_trace: list[str]
    response: str
    # exception & approval workflow
    exception_context: dict | None      # draft being assembled over several turns (type, courses, justification ...)
    exception_result: dict
    pending_action: dict | None         # what the student is being asked to confirm (valid for the next turn only)
    approval_status: str                # "", AWAITING_CONFIRMATION, APPROVED, DECLINED, NOTHING_PENDING, EXPIRED
    approval_id: str | None
    approved_action: dict | None
    registration_info: dict
    monitoring_result: dict
    general_answered: bool


def _sid(config: RunnableConfig) -> int:
    try:
        return int(config["configurable"]["student_id"])
    except (KeyError, TypeError, ValueError):
        raise RuntimeError("No student is logged in for this session.")


def _latest_user_text(state: AdvisorState) -> str:
    for message in reversed(state.get("messages", [])):
        if getattr(message, "type", "") in ("human", "user"):
            content = message.content
            if isinstance(content, list):
                return "".join(part.get("text", "") if isinstance(part, dict) else str(part) for part in content)
            return str(content or "")
    return ""


def _explicit_codes(question: str) -> list[str]:
    return parsing.extract_codes(question)


def _unavailable_days(question: str) -> list[str]:
    lowered = (question or "").lower()
    found = []
    for token, day in DAY_TOKENS.items():
        if token in lowered and day not in found:
            found.append(day)
    return found


def classify_request(question: str) -> str:
    """High-precision route for clear requests; the LLM supervisor handles ambiguous requests."""
    workflow = parsing.classify_workflow_intent(question)
    if workflow:
        return workflow
    q = (question or "").lower()
    if _is_monitor(q):
        return "MONITOR"
    # General bylaw questions should use the indexed bylaws, not the generic capabilities message.
    # Keep student-specific load/GPA questions on PROFILE so their answer can use the student's record.
    general_policy_terms = [
        "what does the bylaw say", "what do the bylaws say", "according to the bylaws",
        "what is allowed by the regulations", "is it allowed by the regulations",
        "ما الذي تنص عليه اللائحة", "اللائحة بتقول ايه", "اللائحة بتقول إيه",
        "ماذا تنص اللائحة", "حسب اللائحة", "بحسب اللائحة", "في اللائحة",
        "فى اللائحة", "الحد المسموح حسب النظام", "هل النظام يسمح", "ما هي ضوابط",
        "ايه ضوابط", "إيه ضوابط", "ما القواعد الخاصة", "ما القاعدة الخاصة",
        "الإنذار الأول", "الانذار الاول", "الإنذار الثاني", "الانذار الثاني",
        "نسبة الغياب", "نسبة الحضور", "بسبب الغياب", "الحرمان من المقرر",
        "الغياب", "الحضور", "إنذار بسبب", "انذار بسبب", "الغياب المسموح",
        "attendance warning", "absence warning", "absence percentage", "attendance requirement",
    ]
    student_specific_terms = ["معدلي", "المعدل بتاعي", "عندي", "لي كام", "my ", "i can", "am i"]
    if any(term in q for term in general_policy_terms) and not any(term in q for term in student_specific_terms):
        return "POLICY"
    if any(x in q for x in ["what if", "if i delay", "if i postpone", "delay ", "postpone", "defer ", "لو أجلت", "لو اجلت", "لو أخرت", "لو اخرت", "تأجيل مادة"]):
        return "WHAT_IF"
    if _is_roadmap(q):
        return "ROADMAP"
    if any(x in q for x in ["bylaw", "policy", "regulation", "article", "academic warning", "withdrawal rule",
                            "اللائحة", "الإنذار الأكاديمي", "الانذار الاكاديمي", "مادة رقم", "حسب اللائحة", "بحسب اللائحة"]):
        return "POLICY"
    if re.search(r"\b(?:can i|may i|am i allowed to)\s+(?:register|enroll|take)\s+\d+\s*(?:credit\s*)?(?:hours?|credits?|courses?)\b", q):
        return "PROFILE"
    if any(x in q for x in ["how many credit hours can i take", "how many courses can i take", "what is my credit limit",
                            "maximum credit hours", "max credit hours", "minimum credit hours", "credit limit",
                            "maximum course load", "maximum number of courses", "max courses per term", "how many courses am i allowed",
                            "الحد الأقصى للساعات", "الحد الاقصى للساعات", "الحد الأدنى للساعات",
                            "الحد الادنى للساعات", "الساعات المسموحة", "عدد الساعات المسموح"]):
        return "PROFILE"
    if re.search(r"\bhow many (?:credit )?(?:hours|credits) (?:have i (?:earned|completed)|do i have left|are left)\b", q):
        return "PROFILE"
    if any(x in q for x in ["prerequisite", "prereq", "corequisite", "prerequisites for", "prerequisite for",
                            "am i eligible for", "am i eligible to", "can i register", "can i enroll", "may i register",
                            "am i allowed to register", "can i take",
                            "متطلب سابق", "المتطلبات السابقة", "متطلبات المادة", "هل أقدر أسجل", "هل اقدر اسجل", "هل اقدر اخد"]):
        return "PREREQUISITE"
    if any(x in q for x in ["conflict", "clash", "timetable", "schedule", "section", "thursday", "monday", "tuesday", "wednesday", "friday", "saturday", "sunday",
                            "تعارض", "الجدول", "شعبة", "شعب", "محاضرات", "مش فاضي", "مشغول", "ما عنديش وقت", "ماعنديش وقت", "غير متاح", "الخميس"]):
        return "SCHEDULE"
    if any(x in q for x in ["my gpa", "my grades", "my transcript", "my profile", "academic status", "how many hours have i",
                            "my cgpa", "cumulative gpa", "academic standing", "my student status", "earned credit hours",
                            "completed credit hours", "remaining credit hours", "hours remaining", "credits remaining",
                            "graduation progress", "degree progress", "how many credits have i", "how many courses have i passed",
                            "how many courses have i completed", "where am i", "my progress", "معدلي", "المعدل التراكمي",
                            "درجاتي", "كشف الدرجات", "الساعات المتبقية", "كم ساعة خلصت", "فاضلي كام ساعة",
                            "حالتي الأكاديمية", "حالتي الاكاديمية", "الساعات اللي خلصتها", "أنا واقف فين", "انا واقف فين",
                            "مستوايا"]):
        return "PROFILE"
    if any(x in q for x in ["what can i take", "which courses can i take", "show eligible courses", "eligible courses",
                            "recommend courses", "recommendation", "course plan", "plan my semester", "graduate as soon as",
                            "graduate faster", "courses should i take", "خطة دراسية", "مواد أسجل", "مواد اسجل",
                            "أسرع وقت", "اسرع وقت", "مواد الترم", "أقترح", "اقترح", "المواد المتاحة", "ايه المواد"]):
        return "PLANNING"
    return "GENERAL"


def _fallback_target(question: str, codes: list[str]) -> str | None:
    lowered = (question or "").lower()
    for marker in ["delay", "postpone", "defer", "drop", "تأجيل", "أجلت", "اجلت", "أخر", "اخرت"]:
        pos = lowered.find(marker)
        if pos >= 0:
            value = question[pos + len(marker):].strip(" :،,-؟?!.")
            value = re.sub(r"\b(this|next)\s+(term|semester)\b", "", value, flags=re.I).strip()
            if value:
                return value[:100]
    return codes[0] if codes else None


def _parse_model_json(content: str) -> dict:
    if isinstance(content, list):
        content = "".join(x.get("text", "") if isinstance(x, dict) else str(x) for x in content)
    raw = str(content or "").strip()
    match = re.search(r"\{.*\}", raw, flags=re.S)
    if not match:
        return {}
    try:
        value = json.loads(match.group(0))
        return value if isinstance(value, dict) else {}
    except json.JSONDecodeError:
        return {}


WORKFLOW_INTENTS = {"CONFIRM", "CANCEL", "EXCEPTION", "EXCEPTION_STATUS", "REGISTRATION", "REGISTRATION_VIEW"}


def _merge_exception_context(prev: dict | None, question: str, codes: list[str], term: str | None, fresh: bool) -> dict:
    """Assemble the exception draft from the student's own words (never generated by the LLM)."""
    ctx = dict(prev or {}) if not fresh else {}
    etype = parsing.detect_exception_type(question)
    if etype and (fresh or not ctx.get("exception_type")):
        ctx["exception_type"] = etype
    if codes:
        ctx["course_codes"] = codes
    if term:
        ctx["term"] = term
    just = parsing.extract_justification(question)
    awaiting = list(ctx.get("awaiting") or [])
    # A message that supplies only course codes, a term, or an exception type is not a reason.
    # Do not accidentally store those identifiers as the student's justification.
    supplied_type = parsing.detect_exception_type(question)
    if (not just and "justification" in awaiting and not fresh and len(question.strip()) >= 8
            and not codes and not term and not supplied_type):
        just = question.strip()          # the student was asked for the reason; their answer is the reason
    if just:
        ctx["justification"] = just
    params = dict(ctx.get("params") or {})
    reason = parsing.extract_other_university_reason(question) if ctx.get("exception_type") == "OTHER_UNIVERSITY_COURSE" else None
    if reason:
        params["reason"] = reason
    ctx["params"] = params
    return ctx


def _exception_followup_matches(question: str, context: dict | None) -> bool:
    """Return True only when the new message plausibly supplies a field we explicitly requested."""
    if not context or not context.get("awaiting") or _is_smalltalk(question):
        return False
    # A fresh, independently classifiable request always takes precedence over a pending prompt.
    if parsing.classify_workflow_intent(question) is not None or classify_request(question) != "GENERAL":
        return False
    awaiting = set(context.get("awaiting") or [])
    if "exception_type" in awaiting and parsing.detect_exception_type(question):
        return True
    if "course_codes" in awaiting and _explicit_codes(question):
        return True
    if "term" in awaiting and re.search(r"\b20\d{2}-(?:FALL|SPRING|SUMMER)\b", question, flags=re.I):
        return True
    if "justification" in awaiting:
        text = question.strip()
        # Do not consume another question, greeting, or service request as a justification.
        if len(text) >= 8 and not text.endswith(("?", "؟")) and not _is_smalltalk(text):
            return True
    return False


def _discard_superseded_pending_action(state: AdvisorState, config: RunnableConfig | None, intent: str) -> bool:
    """A draft is valid for the immediately following confirmation turn only."""
    pending = state.get("pending_action")
    if not pending or intent in ("CONFIRM", "CANCEL"):
        return False
    if config is None:
        return False
    sid = _sid(config)
    if int(pending.get("student_id", -1)) != sid:
        # Never attempt to cancel another student's request from a stale conversation state.
        return False
    result = exception_requests.cancel_request(sid, pending["request_no"])
    if result.get("ok"):
        return True
    # An already absent/closed draft is harmless; other failures must stop the turn so the
    # graph does not silently forget a draft it failed to invalidate.
    if "not found" in str(result.get("error", "")).lower() or "cannot be cancelled" in str(result.get("error", "")).lower():
        return False
    raise RuntimeError("The previous exception draft could not be safely discarded. Please retry your message.")


def _workflow_supervisor(state: AdvisorState, question: str, intent: str) -> dict:
    """Deterministic supervisor path for confirmation / exception / registration turns (no LLM involved)."""
    codes = _explicit_codes(question)
    term_match = re.search(r"\b(20\d{2}-(?:FALL|SPRING|SUMMER))\b", question, flags=re.I)
    term = term_match.group(1).upper() if term_match else None
    update = {
        "intent": intent, "user_goal": {
            "CONFIRM": "execute the single action the student just approved", "CANCEL": "discard the pending action",
            "EXCEPTION": "check the bylaws for an exception path and prepare a draft request for the student",
            "EXCEPTION_STATUS": "report the status of the student's exception requests",
            "REGISTRATION": "point the student to the Registration page", "REGISTRATION_VIEW": "show the student's current registration",
        }[intent],
        "term": term, "target_course": None, "requested_codes": codes,
        "preferences": {"unavailable_days": _unavailable_days(question)},
        "profile": {}, "transcript": {}, "academic_status": {}, "rules_result": {}, "policy_result": {},
        "planning_result": {}, "requested_plan_validation": {}, "schedule_result": {}, "retry_count": 0,
        "exclude_codes": [], "force_recommendation": False, "needs_replanning": False, "validation_errors": [],
        "tool_trace": [f"Supervisor routed request to {intent} (deterministic)"], "response": "",
        "exception_result": {}, "registration_info": {}, "approval_status": "", "approval_id": None, "approved_action": None,
        "monitoring_result": {}, "general_answered": False,
    }
    if intent not in ("CONFIRM", "CANCEL"):
        update["pending_action"] = None          # a confirmation only ever applies to the immediately previous proposal
    if intent == "EXCEPTION":
        prev = state.get("exception_context")
        awaiting = bool(prev and prev.get("awaiting"))
        etype = parsing.detect_exception_type(question)
        merge = awaiting and _exception_followup_matches(question, prev) and (etype is None or etype == prev.get("exception_type"))
        update["exception_context"] = _merge_exception_context(prev, question, codes, term, fresh=not merge)
    elif intent not in ("CONFIRM", "CANCEL"):
        update["exception_context"] = None
    return update


def _is_smalltalk(question: str) -> bool:
    text = re.sub(r"[\W_]+", " ", (question or "").lower()).strip()
    phrases = {
        "hi", "hello", "hey", "good morning", "good afternoon", "good evening", "thanks", "thank you",
        "شكرا", "شكرًا", "مرحبا", "مرحباً", "اهلا", "أهلا", "السلام عليكم", "ازيك", "إزيك", "تمام",
    }
    return text in phrases


def _has_academic_context(question: str) -> bool:
    q = (question or "").lower()
    markers = (
        "gpa", "grade", "transcript", "student", "academic", "course", "class", "semester", "term", "credit",
        "prerequisite", "registration", "register", "enroll", "section", "timetable", "schedule", "conflict",
        "bylaw", "policy", "regulation", "graduat", "withdraw", "exception", "university", "college",
        "معدل", "درجات", "سجل", "أكاديمي", "اكاديمي", "مادة", "مواد", "مقرر", "مقررات", "ترم", "فصل",
        "ساعات", "متطلب", "تسجيل", "شعبة", "جدول", "تعارض", "لائحة", "تخرج", "استثناء", "جامعة", "كلية",
    )
    return any(marker in q for marker in markers) or bool(re.search(r"\bart(?:icle)?\s*\d+", q))


def _course_query_from_question(question: str) -> str | None:
    text = (question or "").strip().rstrip("؟?!.،")
    patterns = [
        r"(?:can i|may i|am i allowed to)\s+(?:take|register for|enroll in)\s+(.+)",
        r"(?:check (?:the )?prerequisites? for|prerequisites? for|am i eligible for)\s+(.+)",
        r"(?:هل\s*[أا]قدر\s*(?:اسجل|اخد|آخذ)\s*(?:في\s*)?(?:مادة\s*)?|"
        r"هل\s*يمكنني\s*(?:تسجيل|اخذ|أخذ)\s*(?:مادة\s*)?|متطلبات\s*مادة\s+)(.+)",
    ]
    for pattern in patterns:
        match = re.search(pattern, text, flags=re.I)
        if match:
            value = match.group(1).strip(" :،,-؟?!.؛;")
            value = re.sub(r"\s+(?:(?:in|for)\s+)?(?:the\s+)?(?:next|this|coming)\s+(?:term|semester)\b.*$", "", value, flags=re.I).strip()
            if value:
                return value[:100]
    return None


def _supervisor_node(state: AdvisorState, llm, config: RunnableConfig | None = None) -> dict:
    question = _latest_user_text(state)
    workflow = parsing.classify_workflow_intent(question)
    ctx = state.get("exception_context")
    if workflow is None and _exception_followup_matches(question, ctx):
        workflow = "EXCEPTION"                    # the student supplied a field requested for the draft
    discarded_pending = _discard_superseded_pending_action(state, config, workflow or "")
    if workflow in WORKFLOW_INTENTS:
        update = _workflow_supervisor(state, question, workflow)
        if discarded_pending:
            update["tool_trace"].append("Previous unconfirmed exception draft discarded because the student started a new request")
        return update

    heuristic_intent = classify_request(question)
    codes = _explicit_codes(question)
    model_route = {}

    # Do not call the LLM for requests already understood by deterministic rules.
    # Apart from reducing latency, this prevents an irrelevant model route from changing slots.
    if heuristic_intent == "GENERAL" and not _is_smalltalk(question) and _has_academic_context(question):
        try:
            result = llm.invoke([
                SystemMessage(content=(
                    "You are a routing-only Supervisor for a university academic-advising assistant. "
                    "The student may write Egyptian Arabic, Modern Standard Arabic, or English; understand all three. "
                    "Return JSON only: {\"intent\":\"...\"}. Choose one of PROFILE (GPA, hours, standing, load limit), "
                    "POLICY (what the bylaws say), PREREQUISITE (can I take course X), PLANNING (next-term course plan), "
                    "SCHEDULE (timetable/sections/conflicts), WHAT_IF (delay a course), ROADMAP (multi-term graduation plan, "
                    "how many terms are left), MONITOR (alert me when a seat opens), GENERAL (anything else). "
                    "Route to a specialist only when the student clearly asks for that academic service. "
                    "Greetings, thanks, general questions, explanations and unclear requests must be GENERAL; "
                    "a general assistant with read-only tools answers those. "
                    "Do not invent course names, weekdays, terms, student facts, or goals."
                )),
                HumanMessage(content=question),
            ])
            model_route = _parse_model_json(result.content)
        except Exception:
            model_route = {}

    candidate_intent = str(model_route.get("intent", "")).upper()
    intent = heuristic_intent if heuristic_intent != "GENERAL" else (
        candidate_intent if candidate_intent in VALID_INTENTS else "GENERAL"
    )

    term_match = re.search(r"\b(20\d{2}-(?:FALL|SPRING|SUMMER))\b", question, flags=re.I)
    term = term_match.group(1).upper() if term_match else None
    target_course = _fallback_target(question, codes)
    if target_course is None and intent == "PREREQUISITE":
        target_course = _course_query_from_question(question)
    if target_course is None and heuristic_intent == "GENERAL" and candidate_intent == "WHAT_IF":
        target_course = _fallback_target(question, codes)

    goal = {
        "WHAT_IF": "compare the current recommendation with a scenario that delays one course",
        "ROADMAP": "distribute the remaining degree requirements over future terms and check a graduation target",
        "MONITOR": "watch a full course for an open seat and notify the student (no automatic registration)",
        "SCHEDULE": "find a conflict-free timetable while respecting the student's unavailable days",
        "PLANNING": "recommend a course plan using deterministic academic rules",
        "POLICY": "retrieve relevant bylaw passages",
        "PROFILE": "summarize the logged-in student's academic record and credit limit",
        "PREREQUISITE": "check one course against the student's prerequisites and term eligibility",
        "GENERAL": "answer the question with the General Advisor agent (read-only tools), or explain capabilities",
    }[intent]

    update = {
        "intent": intent, "user_goal": goal, "term": term, "target_course": target_course,
        "requested_codes": codes, "preferences": {"unavailable_days": _unavailable_days(question)},
        "profile": {}, "transcript": {}, "academic_status": {}, "rules_result": {}, "policy_result": {},
        "planning_result": {}, "requested_plan_validation": {}, "schedule_result": {}, "retry_count": 0,
        "exclude_codes": [], "force_recommendation": False, "needs_replanning": False,
        "validation_errors": [], "tool_trace": [f"Supervisor routed request to {intent}"], "response": "",
        "exception_result": {}, "registration_info": {}, "approval_status": "", "approval_id": None, "approved_action": None,
        "pending_action": None, "exception_context": None, "monitoring_result": {}, "general_answered": False,
    }
    if discarded_pending:
        update["tool_trace"].append("Previous unconfirmed exception draft discarded because the student started a new request")
    return update


def _profile_agent(state: AdvisorState, config: RunnableConfig) -> dict:
    sid = _sid(config)
    profile = student.get_student_profile(sid)
    transcript = student.get_transcript(sid)
    status = student.get_academic_status(sid)
    if "error" in profile:
        context = "No student record was found for this session."
    else:
        context = (
            f"Student no. {profile['student_number']}; {profile['name']}; program {profile['program']['code']} "
            f"({profile['program']['name']}); status {profile['status']}; level {profile['level_name']}; "
            f"CGPA {profile['cumulative_gpa']}; earned hours {profile['earned_hours']}; "
            f"next term {profile['next_term']} ({profile['next_term_label']})."
        )
    return {
        "profile": profile, "transcript": transcript, "academic_status": status, "student_context": context,
        "tool_trace": state.get("tool_trace", []) + ["Student Profile Agent: get_profile + get_transcript + get_academic_status"],
    }


def _rules_agent(state: AdvisorState, config: RunnableConfig) -> dict:
    sid = _sid(config)
    term = state.get("term")
    profile = state.get("profile", {})
    result = {"status": profile.get("status"), "registration_advice_allowed": profile.get("status") == "ACTIVE"}
    if profile.get("status") == "ACTIVE":
        result["credit_limit"] = student.get_credit_limit(sid, terms.term_type(term or terms.next_term()))
        if state.get("intent") in {"PLANNING", "SCHEDULE", "WHAT_IF"}:
            result["eligible_courses"] = planning.get_eligible_courses(sid, term, include_blocked=True)
        if state.get("target_course"):
            result["course_check"] = rules.check_prerequisites(sid, state["target_course"], term)
    elif profile.get("status"):
        result["warning"] = f"Student status is {profile['status']}; course-planning/schedule recommendations are disabled."
    policy_result = {}
    if state.get("intent") == "POLICY":
        policy_query = _latest_user_text(state)
        lowered_query = policy_query.lower()
        # Add the terminology used by the source article so paraphrased questions still
        # retrieve the relevant chunk from the keyword retriever.
        if any(marker in lowered_query for marker in ("غياب", "حضور", "الإنذار", "الانذار", "absence", "attendance")):
            policy_query += " مادة 18 المواظبة نسبة الغياب الإنذار الأول الإنذار الثاني الحرمان من المقرر"
        policy_result = search_bylaws(policy_query, top_k=4)
    elif state.get("intent") == "EXCEPTION":
        # guide 4.6 step 1: the Rules agent searches the official bylaws for an exception path
        ctx = state.get("exception_context") or {}
        spec = exception_requests.EXCEPTION_TYPES.get(ctx.get("exception_type") or "")
        policy_result = search_bylaws(spec["policy_query"] if spec else _latest_user_text(state), top_k=3)
    return {
        "rules_result": result, "policy_result": policy_result,
        "tool_trace": state.get("tool_trace", []) + ["Academic Rules Agent: credit_limit + eligibility/prerequisite checks" + (" + search_policy" if policy_result else "")],
    }


def _planning_agent(state: AdvisorState, config: RunnableConfig) -> dict:
    sid = _sid(config)
    profile = state.get("profile", {})
    if profile.get("status") != "ACTIVE":
        return {"planning_result": {"error": f"Student status is {profile.get('status')}; course planning is disabled."},
                "tool_trace": state.get("tool_trace", []) + ["Course Planning Agent: stopped by status guard"]}

    term = state.get("term")
    if state.get("intent") == "ROADMAP":
        result = roadmap.compare_roadmaps(sid, _target_terms(_latest_user_text(state)))
        return {"planning_result": result,
                "tool_trace": state.get("tool_trace", []) + ["Course Planning Agent: degree_audit + optimize_plan over future terms (graduation roadmap)"]}
    if state.get("intent") == "WHAT_IF":
        target = state.get("target_course")
        if not target:
            result = {"error": "Name the course you want to delay so I can compare the plans."}
        else:
            result = planning.simulate_delay(sid, target, term)
        return {"planning_result": result, "tool_trace": state.get("tool_trace", []) + ["Course Planning Agent: simulate_delay"]}

    result = {}
    requested_validation = {}
    requested_codes = state.get("requested_codes", [])
    if state.get("intent") == "SCHEDULE" and requested_codes and not state.get("force_recommendation"):
        requested_validation = planning.validate_course_selection(sid, requested_codes, term)
        if requested_validation.get("valid"):
            result = {
                "term": requested_validation["term"],
                "recommended": requested_validation["selected_courses"],
                "total_credit_hours": requested_validation["total_credit_hours"],
                "credit_limit": requested_validation["credit_limit"],
                "warnings": requested_validation.get("warnings", []),
                "plan_source": "student-selected courses after deterministic rule validation",
                "no_database_writes": True,
            }
        else:
            result = {"error": "The supplied course set did not pass academic validation.",
                      "validation_errors": requested_validation.get("errors", [])}
    else:
        result = planning.recommend_courses(sid, term, exclude_codes=set(state.get("exclude_codes", [])))
        if "error" not in result:
            result["plan_source"] = "deterministic recommendation engine"
    degree = audit.get_degree_audit(sid)
    if "error" not in degree:
        result["degree_audit_summary"] = {
            "remaining_hours": degree.get("remaining_hours"),
            "gpa_meets_graduation_minimum": degree.get("gpa_meets_graduation_minimum"),
            "complete_groups": degree.get("complete_groups"),
            "total_groups": degree.get("total_groups"),
        }
    return {
        "planning_result": result, "requested_plan_validation": requested_validation,
        "tool_trace": state.get("tool_trace", []) + ["Course Planning Agent: degree_audit + " + ("validate_course_selection" if requested_validation else "optimize_plan/recommend_courses")],
    }


def _schedule_agent(state: AdvisorState, config: RunnableConfig) -> dict:
    plan = state.get("planning_result", {})
    if "error" in plan:
        return {"schedule_result": {"skipped": True, "reason": "Planning validation did not produce a usable plan."},
                "needs_replanning": False,
                "tool_trace": state.get("tool_trace", []) + ["Schedule & Conflict Agent: skipped because the plan was invalid"]}
    intent = state.get("intent")
    if intent not in {"PLANNING", "SCHEDULE", "GENERAL", "WHAT_IF"}:
        return {"schedule_result": {}, "needs_replanning": False}

    codes = []
    if intent == "WHAT_IF":
        codes = list((plan.get("scenario_plan") or {}).get("courses", []))
    elif state.get("requested_plan_validation", {}).get("valid") and not state.get("force_recommendation"):
        codes = list(state.get("requested_plan_validation", {}).get("selected_course_codes", []))
    else:
        codes = [c["code"] for c in plan.get("recommended", []) if isinstance(c, dict) and c.get("code")]
    result = schedule.build_schedule(_sid(config), state.get("term") or plan.get("term"), codes,
                                     state.get("preferences", {}).get("unavailable_days", []))
    retry_count = int(state.get("retry_count", 0))
    needs_replanning = False
    excluded = list(state.get("exclude_codes", []))
    force_recommendation = bool(state.get("force_recommendation", False))
    validation_errors = list(state.get("validation_errors", []))
    if not result.get("success") and intent != "WHAT_IF" and retry_count < app_config.MAX_SCHEDULE_REPLANS:
        repair_code = result.get("repair_course_code")
        if repair_code:
            if repair_code not in excluded:
                excluded.append(repair_code)
            retry_count += 1
            needs_replanning = True
            force_recommendation = True
            validation_errors.append({"stage": "schedule", "course_excluded_for_replanning": repair_code,
                                      "reason": result.get("reasons", ["No conflict-free assignment"])[0]})
    return {
        "schedule_result": result, "retry_count": retry_count, "exclude_codes": excluded,
        "force_recommendation": force_recommendation, "needs_replanning": needs_replanning,
        "validation_errors": validation_errors,
        "tool_trace": state.get("tool_trace", []) + ["Schedule & Conflict Agent: get_sections + detect_conflicts + " + ("bounded replan requested" if needs_replanning else "schedule result checked")],
    }


def _policy_refs(state: AdvisorState) -> list[dict]:
    return [{"citation": r.get("citation"), "article": r.get("article")} for r in (state.get("policy_result") or {}).get("results", [])[:3]]


def _exception_agent(state: AdvisorState, config: RunnableConfig) -> dict:
    """Exception & Approval Agent: bylaw check -> draft -> (student confirms next turn) -> submit -> track status."""
    sid = _sid(config)
    trace = list(state.get("tool_trace", []))
    intent = state.get("intent")

    # ---- step 5 of the workflow: submit, but only with the grant issued by the human-review node ----
    if state.get("approval_status") == "APPROVED" and (state.get("approved_action") or {}).get("type") == "EXCEPTION_SUBMIT":
        action = state["approved_action"]
        try:
            res = exception_requests.submit_request(sid, action["request_no"], state.get("approval_id"))
        except approval.ApprovalError as exc:
            res = {"ok": False, "error": str(exc)}
        return {"exception_result": {"mode": "submitted", **res}, "approval_id": None,
                "tool_trace": trace + ["Exception & Approval Agent: submit_request (after student confirmation)"]}

    if intent == "EXCEPTION_STATUS":
        res = exception_requests.get_status(sid, parsing.extract_request_no(_latest_user_text(state)))
        return {"exception_result": {"mode": "status", **res}, "tool_trace": trace + ["Exception & Approval Agent: get_status"]}

    # ---- steps 2-3: check the bylaws, then prepare a draft ----
    ctx = dict(state.get("exception_context") or {})
    etype = ctx.get("exception_type")
    if not etype:
        ctx["awaiting"] = ["exception_type"]
        return {"exception_context": ctx, "exception_result": {"mode": "need_type", "supported": exception_requests.list_types()},
                "tool_trace": trace + ["Exception & Approval Agent: request type not recognised"]}
    check = exception_requests.check_exception_rules(sid, etype, ctx.get("term"), ctx.get("course_codes"), ctx.get("params"),
                                                     ctx.get("justification"))
    refs = _policy_refs(state)
    failed = bool(check["reasons"]) or any(not c["passed"] for c in check["checks"])
    if not check["allowed_by_bylaw"] or failed:
        return {"exception_context": None, "exception_result": {"mode": "refused" if not check["allowed_by_bylaw"] else "not_eligible",
                                                                "check": check, "policy_refs": refs},
                "tool_trace": trace + ["Exception & Approval Agent: check_exception_rules -> no valid path, nothing drafted or submitted"]}
    if check["missing"]:
        ctx["awaiting"] = check["missing"]
        return {"exception_context": ctx, "exception_result": {"mode": "need_info", "check": check, "policy_refs": refs},
                "tool_trace": trace + [f"Exception & Approval Agent: check_exception_rules -> missing {', '.join(check['missing'])}"]}
    out = exception_requests.create_draft(sid, etype, ctx.get("term"), ctx.get("course_codes"), ctx.get("params"),
                                          ctx.get("justification"), policy_refs=refs)
    if not out["ok"]:
        return {"exception_context": None, "exception_result": {"mode": "not_eligible", "check": out["check"], "policy_refs": refs},
                "tool_trace": trace + ["Exception & Approval Agent: draft rejected by checks"]}
    pending = {"type": "EXCEPTION_SUBMIT", "request_no": out["draft"]["request_no"], "student_id": sid, "created": time.time()}
    return {"exception_context": None, "pending_action": pending, "approval_status": "AWAITING_CONFIRMATION",
            "exception_result": {"mode": "draft", "check": out["check"], "draft": out["draft"],
                                 "information_sent": out["information_sent"], "policy_refs": refs},
            "tool_trace": trace + ["Exception & Approval Agent: check_exception_rules + draft saved; waiting for student confirmation"]}


def _human_review_node(state: AdvisorState, config: RunnableConfig) -> dict:
    """The human checkpoint. Only an exact CONFIRM / CANCEL reply to the proposal from the previous turn passes."""
    sid = _sid(config)
    trace = list(state.get("tool_trace", []))
    pending = state.get("pending_action")
    if not pending or int(pending.get("student_id", -1)) != sid:
        out = {"approval_status": "NOTHING_PENDING", "pending_action": None, "tool_trace": trace + ["Human review: nothing is waiting for confirmation"]}
        if state.get("intent") == "CANCEL":
            out["exception_context"] = None
        return out
    if time.time() - float(pending.get("created", 0)) > app_config.PENDING_ACTION_TTL_SECONDS:
        exception_requests.cancel_request(sid, pending["request_no"])
        return {"approval_status": "EXPIRED", "pending_action": None, "tool_trace": trace + ["Human review: confirmation expired, draft discarded"]}
    if state.get("intent") == "CANCEL":
        exception_requests.cancel_request(sid, pending["request_no"])
        return {"approval_status": "DECLINED", "pending_action": None, "tool_trace": trace + ["Human review: student declined, draft discarded"]}
    grant = approval.grant(sid, "EXCEPTION_SUBMIT", {"request_no": pending["request_no"]})
    return {"approval_status": "APPROVED", "approval_id": grant, "approved_action": pending, "pending_action": None,
            "tool_trace": trace + ["Human review: student confirmed; one-time approval issued"]}



# ---------------------------------------------------------------------------------------------
# Monitoring agent (guide 4.7): creates/lists seat watches. n8n polls the API and sends the alert.
# ---------------------------------------------------------------------------------------------
def _monitoring_agent(state: AdvisorState, config: RunnableConfig) -> dict:
    sid = _sid(config)
    question = _latest_user_text(state)
    q = question.lower()
    trace = list(state.get("tool_trace", []))
    codes = _explicit_codes(question)
    term = state.get("term") or registration.registration_terms()[0]
    listing = any(x in q for x in ["تنبيهاتي", "تنبيهات المقاعد", "my alerts", "my seat alerts", "list", "اعرض"])
    if not codes:
        if listing:
            watches = monitoring.list_watches(sid)
            return {"monitoring_result": {"mode": "list", "watches": watches},
                    "tool_trace": trace + ["Monitoring Agent: list_seat_watches"]}
        return {"monitoring_result": {"mode": "need_code"},
                "tool_trace": trace + ["Monitoring Agent: course code missing"]}
    code = codes[0]
    channel = "EMAIL"
    if "telegram" in q or "تليجرام" in q or "تلجرام" in q:
        channel = "BOTH" if ("email" in q or "ايميل" in q or "إيميل" in q or "بريد" in q) else "TELEGRAM"
    check = rules.check_prerequisites(sid, code, term)
    if "error" in check:
        return {"monitoring_result": {"mode": "error", "error": check["error"], "course": code},
                "tool_trace": trace + ["Monitoring Agent: check_prerequisites -> course not resolved"]}
    if not (check.get("eligible_now") or check.get("conditional")):
        return {"monitoring_result": {"mode": "not_eligible", "course": code, "term": term,
                                      "reasons": check.get("reasons_not_eligible") or []},
                "tool_trace": trace + ["Monitoring Agent: check_prerequisites -> not eligible, no watch created"]}
    seats = monitoring.current_open_seats(code, term)
    if seats > 0:
        sections = [s for s in schedule._section_rows(term) if s["course_code"] == code and s["status"] == "OPEN"
                    and int(s["seats_available"]) > 0]
        return {"monitoring_result": {"mode": "seats_now", "course": code, "term": term, "sections": sections},
                "tool_trace": trace + ["Monitoring Agent: check_seats -> seats already available, no watch needed"]}
    out = monitoring.create_watch(sid, code, term, channel)
    return {"monitoring_result": {"mode": "created" if out.get("ok") else "error", **out, "course": code, "term": term},
            "tool_trace": trace + ["Monitoring Agent: check_seats + check_prerequisites + watch_seat_changes"
                                   + (" (stored)" if out.get("ok") else " (rejected)")]}


def _render_monitoring_answer(question: str, result: dict) -> str:
    ar = _is_arabic(question)
    mode = result.get("mode")
    if mode == "list":
        watches = result.get("watches") or []
        if not watches:
            return ("مفيش عندك تنبيهات مقاعد حاليًا. اكتب مثلًا: «بلغني لو اتفتح مكان في CCE452»." if ar else
                    "You have no seat alerts. Try: \"notify me when a seat opens in CCE452\".")
        lines = ["## تنبيهات المقاعد" if ar else "## Your seat alerts"]
        for w in watches:
            lines.append(f"- **{w['course_code']}** ({w['term']}) | {w['channel']} | {w['status']}"
                         + (f" | {'آخر تنبيه' if ar else 'last sent'}: {str(w['notified_at'])[:16]}" if w.get("notified_at") else ""))
        return "\n".join(lines)
    if mode == "need_code":
        return ("اكتب كود المادة اللي عايزني أراقبها، مثلًا: «بلغني لو اتفتح مكان في CCE452». وتقدر تكتب «تنبيهاتي» لعرض التنبيهات الحالية."
                if ar else "Which course should I watch? Include its code, e.g. \"notify me when a seat opens in CCE452\". Say \"my alerts\" to list them.")
    if mode == "not_eligible":
        return ((f"مش هقدر أراقب {result['course']} لأنك مش مستوفي شروطه حاليًا:\n" if ar else
                 f"I won't watch {result['course']} because you are not currently eligible:\n")
                + "\n".join(f"- {r}" for r in result.get("reasons", [])))
    if mode == "seats_now":
        lines = [(f"في أماكن متاحة دلوقتي في {result['course']} ({result['term']}), مش محتاج تنبيه:" if ar else
                  f"{result['course']} already has open seats for {result['term']}, so no alert is needed:")]
        for sec in result.get("sections", []):
            lines.append(f"- {sec['section_code']}: {sec['seats_available']}/{sec['capacity']}")
        lines.append("سجّل من صفحة «التسجيل»." if ar else "Register on the Registration page.")
        return "\n".join(lines)
    if mode == "created":
        w = result.get("watch") or {}
        channel = {"EMAIL": "الإيميل" if ar else "e-mail", "TELEGRAM": "Telegram", "BOTH": "Telegram + e-mail"}.get(w.get("channel"), w.get("channel"))
        exp = str(w.get("expires_at") or "")[:10]
        return ((f"تمام ✅ هراقب {result['course']} لفصل {result['term']} وأبعتلك على {channel} أول ما يتفتح مكان "
                 f"مناسب لجدولك الحالي وحد الساعات. التنبيه شغال لحد {exp}.\n"
                 "مش هسجلك تلقائيًا؛ القرار ليك. تقدر تلغي التنبيه من صفحة «التنبيهات».") if ar else
                (f"Done ✅ I am watching {result['course']} for {result['term']} and will notify you by {channel} as soon as a seat "
                 f"opens that fits your current timetable and credit limit. The watch is active until {exp}.\n"
                 "You will not be registered automatically. Cancel it on the Alerts page."))
    return (("تعذر إنشاء التنبيه: " if ar else "Could not create the alert: ") + str(result.get("error", "")))


# ---------------------------------------------------------------------------------------------
# General Advisor agent: questions no specialist route covers (LLM + read-only tools)
# ---------------------------------------------------------------------------------------------
GENERAL_SYSTEM_PROMPT = """You are the Academic Advisor assistant for the Electrical Engineering department, Faculty of
Engineering, Suez Canal University (2021 credit-hour bylaws). You talk to ONE logged-in student.

How to work:
- Use the tools to look up facts (student record, courses, prerequisites, sections, bylaws, roadmap). Never invent
  grades, GPAs, course codes, sections, seats, dates or bylaw articles. If a tool returns nothing, say so.
- For any rule or regulation, call search_bylaws and cite the article (e.g. "مادة 15"). Quote briefly.
- You are READ-ONLY. You cannot register courses, submit or approve exception requests, or change any data.
  Registration happens on the Registration page; exception requests start by asking you "عايز أقدم طلب استثناء ...";
  seat alerts start with "بلغني لو اتفتح مكان في <course code>".
- General study or engineering questions (e.g. what a course covers, study tips) are fine: answer briefly and
  helpfully, then connect back to the student's plan if useful. Politely decline clearly unrelated requests.
- Reply in the student's language and dialect (Egyptian Arabic -> Egyptian Arabic, English -> English).
- Be concise, structured with short bullet lists, and state uncertainty. Final decisions belong to the human
  academic advisor and the College Council.
"""


def _content_text(content) -> str:
    if isinstance(content, list):
        return "".join(b.get("text", "") if isinstance(b, dict) else str(b) for b in content)
    return str(content or "")


def _general_agent(state: AdvisorState, llm, config: RunnableConfig) -> dict:
    question = _latest_user_text(state)
    trace = list(state.get("tool_trace", []))
    if _is_smalltalk(question) or not app_config.GENERAL_AGENT_ENABLED:
        return {"tool_trace": trace + ["General Advisor: greeting / disabled -> capabilities message"]}
    from .tools import ALL_TOOLS  # local import keeps module import light for tests

    try:
        sid = _sid(config)
        prof = student.get_student_profile(sid)
        context = ("Student context: " + json.dumps(
            {k: prof.get(k) for k in ("student_number", "name", "status", "program", "level_name", "cumulative_gpa",
                                      "earned_hours", "in_progress_hours", "remaining_hours", "current_term",
                                      "next_term", "next_term_label", "academic_warning")},
            ensure_ascii=False, default=str)) if "error" not in prof else "Student context: unavailable."
        bound = llm.bind_tools(ALL_TOOLS)
        by_name = {t.name: t for t in ALL_TOOLS}
        history = [m for m in state.get("messages", [])[:-1] if getattr(m, "type", "") in ("human", "ai")][-6:]
        msgs = [SystemMessage(content=GENERAL_SYSTEM_PROMPT + "\n" + context), *history, HumanMessage(content=question)]
        used = []
        answer = ""
        for _ in range(max(1, app_config.GENERAL_AGENT_MAX_STEPS)):
            ai = bound.invoke(msgs)
            msgs.append(ai)
            calls = getattr(ai, "tool_calls", None) or []
            if not calls:
                answer = _content_text(ai.content).strip()
                break
            for call in calls:
                tool = by_name.get(call.get("name"))
                if tool is None:
                    content = json.dumps({"error": f"unknown tool {call.get('name')}"})
                    msgs.append(ToolMessage(content=content, tool_call_id=call.get("id") or call.get("name")))
                    continue
                used.append(call["name"])
                msgs.append(tool.invoke(call, config=config))
        if not answer:
            final = llm.invoke(msgs + [HumanMessage(content="Answer the student now using the tool results above, without calling more tools.")])
            answer = _content_text(final.content).strip()
        if not answer:
            raise RuntimeError("empty model answer")
        return {"response": answer, "general_answered": True,
                "tool_trace": trace + ["General Advisor agent (LLM): " + (", ".join(dict.fromkeys(used)) or "no tools needed")]}
    except Exception as exc:  # noqa: BLE001 - offline model, quota, network: fall back to the capabilities text
        return {"tool_trace": trace + [f"General Advisor agent unavailable ({type(exc).__name__}); capabilities message"]}


def _render_roadmap_answer(question: str, state: AdvisorState) -> str:
    ar = _is_arabic(question)
    data = state.get("planning_result") or {}
    if data.get("error"):
        return ("تعذر إنشاء خطة التخرج: " if ar else "Could not build the graduation roadmap: ") + str(data["error"])
    main, alt = data.get("main_plan") or {}, data.get("alternative_plan") or {}
    target = data.get("target_terms")
    season_ar = {"FALL": "خريف", "SPRING": "ربيع", "SUMMER": "صيف"}

    def label(t: dict) -> str:
        if not ar:
            return t["term_label"]
        season, year = t["term_label"].split(" ")
        return f"{season_ar.get(season.upper(), season)} {year}"

    lines = ["## خطة التخرج المقترحة" if ar else "## Graduation roadmap"]
    lines.append((f"- **الساعات المكتسبة:** {main.get('earned_hours')} + {main.get('in_progress_hours')} قيد الدراسة" if ar else
                  f"- **Earned hours:** {main.get('earned_hours')} + {main.get('in_progress_hours')} in progress"))
    lines.append((f"- **المتبقي حسب متطلبات البرنامج (بعد الترم الحالي):** {main.get('remaining_hours_after_current_term')} ساعة" if ar else
                  f"- **Remaining by program requirements (after this term):** {main.get('remaining_hours_after_current_term')} hours"))
    if target:
        ok = main.get("meets_target")
        lines.append(("" if not ar else "") + (
            (f"- **هدفك ({target} ترمات):** " + ("✅ ممكن حسب القيود الحالية" if ok else "❌ غير ممكن حسب القيود الحالية")) if ar else
            (f"- **Your target ({target} terms):** " + ("✅ achievable under current constraints" if ok else "❌ not achievable under current constraints"))))
    if main.get("graduation_term_label"):
        lines.append((f"- **أقرب ترم تخرج متوقع (مع الصيفي):** {label({'term_label': main['graduation_term_label']})} — {main['terms_needed']} ترم/فصل" if ar else
                      f"- **Earliest expected graduation (with summers):** {main['graduation_term_label']} — {main['terms_needed']} terms"))
    if alt.get("graduation_term_label"):
        lines.append((f"- **بدون ترمات صيفية:** {label({'term_label': alt['graduation_term_label']})} — {alt['terms_needed']} ترم/فصل (الصيف للتدريب الميداني فقط)" if ar else
                      f"- **Without summer courses:** {alt['graduation_term_label']} — {alt['terms_needed']} terms (summers used for field training only)"))
    lines += ["", "### الخطة الرئيسية (أسرع مسار)" if ar else "### Main plan (fastest)"]
    for t in main.get("terms", []):
        if not t.get("courses"):
            continue
        lines.append(f"#### {label(t)} — {t['credit_hours']} " + ("ساعة" if ar else "hours")
                     + (" ⚠️ " + ("أقل من الحد الأدنى" if ar else "below minimum load") if t.get("below_minimum_load") else ""))
        for c in t["courses"]:
            lines.append(f"- **{c['code']}** — {c['name']} ({c['credit_hours']})" + (" 🔴" if c.get("critical") else ""))
    if main.get("critical_courses"):
        lines += ["", ("**🔴 مواد حرجة** (على أطول سلسلة متطلبات؛ تأجيلها يؤخر التخرج): " if ar else
                       "**🔴 Critical courses** (longest prerequisite chain; delaying them delays graduation): ")
                  + ", ".join(main["critical_courses"][:8])]
    lines += ["", "*" + ("تقديرية: بنفترض النجاح في كل المواد وإن المواد تتطرح في مواسمها المعتادة؛ جداول الفصول المستقبلية الرسمية غير متاحة. لم يتم تسجيل أي شيء."
                         if ar else "Estimate: assumes every course is passed and offered in its usual season; official future timetables are not available. Nothing was registered.") + "*"]
    return "\n".join(lines)


def _after_rules(state: AdvisorState) -> str:
    intent = state.get("intent")
    if intent in {"PLANNING", "SCHEDULE", "WHAT_IF", "ROADMAP"}:
        return "planning_agent"
    if intent == "GENERAL":
        return "response_agent"
    if intent in {"EXCEPTION", "EXCEPTION_STATUS"}:
        return "exception_agent"
    if intent in {"CONFIRM", "CANCEL"}:
        return "human_review"
    return "response_agent"


def _after_supervisor(state: AdvisorState) -> str:
    """Skip unnecessary database reads for greetings and workflows with dedicated entry nodes."""
    intent = state.get("intent")
    if intent == "GENERAL":
        return "general_agent"
    if intent == "MONITOR":
        return "monitoring_agent"
    if intent in {"REGISTRATION", "REGISTRATION_VIEW"}:
        return "response_agent"
    if intent == "EXCEPTION_STATUS":
        return "exception_agent"
    if intent in {"CONFIRM", "CANCEL"}:
        return "human_review"
    if intent == "POLICY":
        return "rules_agent"
    return "profile_agent"


def _after_human_review(state: AdvisorState) -> str:
    return "exception_agent" if state.get("approval_status") == "APPROVED" else "response_agent"


def _after_schedule(state: AdvisorState) -> str:
    return "planning_agent" if state.get("needs_replanning") else "response_agent"


def _state_payload(state: AdvisorState) -> dict:
    return {
        "intent": state.get("intent"), "goal": state.get("user_goal"), "term": state.get("term"),
        "preferences": state.get("preferences"), "profile": state.get("profile"),
        "academic_status": state.get("academic_status"), "transcript_summary": {
            "count": state.get("transcript", {}).get("count"),
            "terms": state.get("transcript", {}).get("terms", [])[-4:],
        },
        "rules_result": state.get("rules_result"), "policy_result": state.get("policy_result"),
        "planning_result": state.get("planning_result"), "schedule_result": state.get("schedule_result"),
        "validation_errors": state.get("validation_errors"), "retry_count": state.get("retry_count"),
        "exception_result": state.get("exception_result"), "approval_status": state.get("approval_status"),
    }


def _render_exception_result(result: dict, question: str) -> str:
    """Readable, deterministic text for every exception result (no LLM needed; never raw JSON)."""
    ar = _is_arabic(question)
    mode = result.get("mode")
    check = result.get("check") or {}
    refs = [r.get("citation") for r in (result.get("policy_refs") or []) if r.get("citation")]
    ref_line = ""
    if refs:
        ref_line = ("\n\nمراجع اللائحة: " if ar else "\n\nRelated bylaws: ") + "; ".join(refs[:3])

    if mode in ("refused", "not_eligible"):
        title = check.get("title") or ""
        bylaw = check.get("bylaw_ref") or ""
        lines = []
        if mode == "refused":
            lines.append(f"لا أستطيع تجهيز هذا الطلب: «{title}» غير مسموح به في اللائحة ({bylaw})." if ar else
                         f"I can't prepare this request: \"{title}\" is not allowed by the bylaws ({bylaw}).")
        else:
            lines.append(f"طلب «{title}» لا يستوفي الشروط حاليًا ({bylaw})." if ar else
                         f"Your \"{title}\" request does not currently meet the conditions ({bylaw}).")
        reasons = check.get("reasons") or []
        if reasons:
            lines.append(("\nالسبب:" if ar else "\nWhy:"))
            lines += [f"- {r}" for r in reasons]
        failed = [c for c in (check.get("checks") or []) if not c.get("passed")]
        if failed:
            lines.append(("\nالشروط التي لم تتحقق:" if ar else "\nChecks that failed:"))
            lines += [f"- {c['name']}: {c['detail']}" for c in failed]
        alts = check.get("alternatives") or []
        if alts:
            lines.append(("\nما يمكنك فعله بدلًا من ذلك:" if ar else "\nWhat you can do instead:"))
            lines += [f"- {a}" for a in alts]
        lines.append(("\nلم يتم إنشاء أي طلب ولم يُرسل شيء للمراجعة." if ar else
                      "\nNo request was created and nothing was sent for review."))
        return "\n".join(lines) + ref_line

    if mode == "need_type":
        lines = [("أي نوع من الاستثناءات تريد؟ الأنواع المتاحة:" if ar else "Which kind of exception do you need? Supported types:")]
        for s in result.get("supported", []):
            tag = ("" if s.get("allowed_by_bylaw") else (" (غير مسموح باللائحة)" if ar else " (not allowed by the bylaws)"))
            lines.append(f"- {s['title']} - {s['bylaw_ref']}{tag}")
        lines.append(("\nاكتب نوع الطلب والمقرر وسببك بكلماتك." if ar else
                      "\nTell me the type, the course code(s) and your reason in your own words."))
        return "\n".join(lines)

    if mode == "draft":
        d = result.get("draft") or {}
        sent = result.get("information_sent") or {}
        docs = check.get("required_documents") or []
        courses = ", ".join(d.get("course_codes") or []) or "-"
        if ar:
            lines = [f"جهزت مسودة الطلب (رقم {d.get('request_no')}) ولم تُرسل بعد:",
                     f"- النوع: {d.get('title')}", f"- المرجع: {d.get('bylaw_ref')}", f"- الفصل: {d.get('term')}",
                     f"- المقررات: {courses}", f"- جهة الاعتماد: {d.get('approver')}", f"- السبب: {d.get('justification')}"]
            if docs:
                lines.append("- المستندات المطلوبة: " + "; ".join(docs))
            if sent:
                lines.append(f"- البيانات التي ستُرسل: {sent.get('student_number')} - {sent.get('name')} - {sent.get('program')} - "
                             f"GPA {sent.get('cumulative_gpa')} - {sent.get('earned_hours')} ساعة معتمدة")
            lines.append("\nالموافقة النهائية من المرشد/المجلس وليست من هذا النظام.")
        else:
            lines = [f"I prepared your request draft (no. {d.get('request_no')}). It has NOT been submitted yet:",
                     f"- Type: {d.get('title')}", f"- Bylaw: {d.get('bylaw_ref')}", f"- Term: {d.get('term')}",
                     f"- Courses: {courses}", f"- Approver: {d.get('approver')}", f"- Your reason: {d.get('justification')}"]
            if docs:
                lines.append("- Required documents: " + "; ".join(docs))
            if sent:
                lines.append(f"- Data that will be sent: {sent.get('student_number')} - {sent.get('name')} - {sent.get('program')} - "
                             f"GPA {sent.get('cumulative_gpa')} - {sent.get('earned_hours')} earned hours")
            lines.append("\nThe decision belongs to the human reviewer, not to this assistant.")
        return "\n".join(lines) + ref_line

    if mode == "submitted":
        r = result.get("request") or {}
        if not result.get("ok"):
            return ("تعذر إرسال الطلب بسبب خطأ داخلي. لم يتم إرسال أي طلب؛ حاول مرة أخرى أو تواصل مع المرشد الأكاديمي."
                    if ar else "The request could not be submitted because of an internal error. Nothing was sent; try again or contact the academic advisor.")
        return ((f"تم إرسال طلبك. رقم الطلب {r.get('request_no')} وحالته PENDING بانتظار قرار المسؤول. تابعه من صفحة «My requests» أو اسأل عن حالة طلباتي."
                 if ar else
                 f"Your request was submitted. Tracking number {r.get('request_no')}, status PENDING until a human reviewer decides. "
                 "Follow it on the \"My requests\" page, or ask me for the status of your requests."))

    if mode == "status":
        reqs = result.get("requests") or []
        if not reqs:
            return result.get("error") or ("ليس لديك أي طلبات استثناء حتى الآن." if ar else "You have no exception requests yet.")
        lines = [("طلباتك:" if ar else "Your requests:")]
        for r in reqs:
            line = f"- {r['request_no']} | {r['title']} | {r['status']} | {r.get('term')} | {', '.join(r.get('course_codes') or []) or '-'}"
            if r.get("decision_note"):
                line += (f" | ملاحظة: {r['decision_note']}" if ar else f" | note: {r['decision_note']}")
            lines.append(line)
        return "\n".join(lines)
    return ""


def _display(value, missing: str = "not available") -> str:
    if value is None or value == "":
        return missing
    if isinstance(value, float):
        return f"{value:.2f}"
    return str(value)


def _join_values(value) -> str:
    if isinstance(value, (list, tuple, set)):
        return ", ".join(str(x) for x in value if x not in (None, ""))
    return _display(value)


def _render_profile_answer(question: str, state: AdvisorState) -> str:
    ar = _is_arabic(question)
    profile = state.get("profile") or {}
    status = state.get("academic_status") or {}
    if "error" in profile or "error" in status:
        return ("لم أتمكن من العثور على السجل الأكاديمي المرتبط بحسابك. تحقق من الحساب أو تواصل مع شؤون الطلاب."
                if ar else "I could not find the academic record linked to your account. Check the signed-in account or contact student affairs.")

    degree = status.get("degree_audit") or {}
    program = profile.get("program") or {}
    if not isinstance(program, dict):
        program = {"name": str(program)}
    limits = (state.get("rules_result") or {}).get("credit_limit") or profile.get("next_term_credit_limit") or {}
    gpa = status.get("cumulative_gpa", profile.get("cumulative_gpa"))
    earned = status.get("earned_hours", profile.get("earned_hours"))
    in_progress = status.get("in_progress_hours", profile.get("in_progress_hours"))
    remaining = degree.get("remaining_hours", status.get("remaining_hours", profile.get("remaining_hours")))
    remaining_after = degree.get("remaining_hours_after_current_term", status.get("remaining_hours_after_current_term",
                                                                                       profile.get("remaining_hours_after_current_term")))
    groups_done = degree.get("complete_groups")
    groups_total = degree.get("total_groups")

    if ar:
        missing = "غير متاح في السجل"
        raw_status = str(status.get("status", profile.get("status", "")) or "").upper()
        status_label = {"ACTIVE": "نشط", "INACTIVE": "غير نشط", "SUSPENDED": "موقوف", "GRADUATED": "متخرج"}.get(raw_status, raw_status or missing)
        lines = ["## ملخصك الأكاديمي",
                 f"- **البرنامج:** {_display(program.get('name') or degree.get('program'), missing)}",
                 f"- **الحالة:** {status_label}",
                 f"- **المعدل التراكمي:** {_display(gpa, missing)}",
                 f"- **الساعات المكتسبة:** {_display(earned, missing)}",
                 f"- **الساعات قيد الدراسة:** {_display(in_progress, missing)}",
                 f"- **الساعات المتبقية حسب متطلبات البرنامج:** {_display(remaining, missing)}"]
        if remaining_after is not None:
            lines.append(f"- **المتبقي بعد اجتياز مواد الفصل الحالي:** {_display(remaining_after, missing)}")
        next_term = profile.get("next_term_label") or profile.get("next_term")
        if next_term:
            lines.append(f"- **الفصل القادم:** {next_term}")
        if groups_done is not None and groups_total is not None:
            lines += ["", "### التقدم نحو استيفاء متطلبات التخرج",
                      f"- المجموعات المكتملة: {groups_done} من {groups_total}"]
        if limits:
            lines += ["", "### حد العبء الدراسي للفصل القادم",
                      f"- الحد الأدنى: {_display(limits.get('min_hours'), missing)} ساعة",
                      f"- الحد الأقصى: {_display(limits.get('max_hours'), missing)} ساعة"]
            if limits.get("max_courses") is not None:
                lines.append(f"- الحد الأقصى لعدد المقررات: {limits['max_courses']}")
            if limits.get("min_program_courses") is not None:
                lines.append(f"- الحد الأدنى لمقررات التخصص: {limits['min_program_courses']}")
            basis = limits.get("gpa_basis")
            if basis:
                basis_label = {"last_term": "معدل آخر فصل رئيسي", "cumulative": "المعدل التراكمي"}.get(basis, basis)
                lines.append(f"- أساس تحديد الحد: {basis_label}")
        if status.get("academic_warning") or profile.get("academic_warning"):
            lines += ["", "**تنبيه:** السجل يشير إلى إنذار أكاديمي وفق البيانات المتاحة."]
        for note in (degree.get("notes") or status.get("warnings") or []):
            lines.append(f"- ملاحظة: {note}")
        lines += ["", "*هذه معلومات إرشادية مستخرجة من السجل وقواعد المشروع، وليست اعتمادًا رسميًا من شؤون الطلاب.*"]
    else:
        lines = ["## Your academic summary",
                 f"- **Program:** {_display(program.get('name') or degree.get('program'))}",
                 f"- **Status:** {_display(status.get('status', profile.get('status')))}",
                 f"- **Cumulative GPA:** {_display(gpa)}",
                 f"- **Earned credit hours:** {_display(earned)}",
                 f"- **In-progress credit hours:** {_display(in_progress)}",
                 f"- **Remaining hours by program requirements:** {_display(remaining)}"]
        if remaining_after is not None:
            lines.append(f"- **Remaining after passing current courses:** {_display(remaining_after)}")
        next_term = profile.get("next_term_label") or profile.get("next_term")
        if next_term:
            lines.append(f"- **Next term:** {next_term}")
        if groups_done is not None and groups_total is not None:
            lines += ["", "### Graduation requirement progress", f"- Completed requirement groups: {groups_done} of {groups_total}"]
        if limits:
            lines += ["", "### Next-term credit-load limits",
                      f"- Minimum: {_display(limits.get('min_hours'))} hours",
                      f"- Maximum: {_display(limits.get('max_hours'))} hours"]
            if limits.get("max_courses") is not None:
                lines.append(f"- Maximum course count: {limits['max_courses']}")
            if limits.get("min_program_courses") is not None:
                lines.append(f"- Minimum program courses: {limits['min_program_courses']}")
            if limits.get("gpa_basis"):
                lines.append(f"- GPA basis used: {limits['gpa_basis']}")
        if status.get("academic_warning") or profile.get("academic_warning"):
            lines += ["", "**Academic warning:** Your stored record meets the warning condition."]
        for note in (degree.get("notes") or status.get("warnings") or []):
            lines.append(f"- Note: {note}")
        lines += ["", "*This is advisory information from the stored record and project rules, not an official clearance.*"]
    return "\n".join(lines)


def _render_prerequisite_answer(question: str, state: AdvisorState) -> str:
    ar = _is_arabic(question)
    check = (state.get("rules_result") or {}).get("course_check") or {}
    if not state.get("target_course"):
        return ("اكتب كود المقرر أو اسمه الكامل حتى أتحقق من متطلباته السابقة وأهليتك لتسجيله."
                if ar else "Please provide the course code or full course name so I can check its prerequisites and your eligibility.")
    if "error" in check:
        matches = check.get("matches") or []
        if matches:
            heading = "وجدت أكثر من مقرر مطابق. اختر الكود الصحيح:" if ar else "More than one course matches. Please choose a course code:"
            return heading + "\n" + "\n".join(f"- **{x.get('code')}** — {x.get('name', '')}" for x in matches)
        msg = ("تعذر تحديد المقرر: " if ar else "I could not identify the course: ") + str(check["error"])
        return msg + ("\nأرسل كود المقرر لتجنب الالتباس." if ar else "\nSend its course code to avoid ambiguity.")

    code = check.get("course_code", state.get("target_course"))
    name = check.get("course_name", "")
    term = check.get("term") or state.get("term") or ("الفصل القادم" if ar else "the next term")
    if check.get("eligible_now") is True:
        status_line = ("**النتيجة: مستوفٍ للشروط وفق السجل الحالي.**" if ar else "**Result: eligible according to the current stored record.**")
    elif check.get("conditional"):
        status_line = ("**النتيجة: أهلية مشروطة.** يجب اجتياز المتطلبات قيد الدراسة أولًا." if ar else
                       "**Result: conditionally eligible.** The listed in-progress requirements must be passed first.")
    else:
        status_line = ("**النتيجة: غير مستوفٍ للشروط حاليًا.**" if ar else "**Result: not currently eligible.**")
    lines = ["## نتيجة فحص المقرر" if ar else "## Course eligibility check",
             f"- **المقرر:** {code} — {name}", f"- **الفصل:** {term}", status_line]
    prereqs = check.get("prerequisites") or []
    if prereqs:
        lines += ["", "### المتطلبات السابقة" if ar else "### Prerequisites"]
        labels = {
            "passed": "تم اجتيازه" if ar else "Passed",
            "may_be_taken_together": "يمكن دراسته بالتزامن" if ar else "May be taken together",
            "conditional_on_current_course_passing": "مشروط باجتياز مادة قيد الدراسة" if ar else "Conditional on passing a current course",
            "in_progress_not_yet_passed": "قيد الدراسة ولم يُجتز بعد" if ar else "In progress, not passed yet",
            "not_passed": "لم يُجتز" if ar else "Not passed",
        }
        lines.extend(f"- **{p.get('code')}** — {labels.get(p.get('status'), p.get('status'))}" for p in prereqs)
    for key, heading_ar, heading_en in [
        ("reasons_not_eligible", "أسباب عدم الأهلية", "Why it is not eligible"),
        ("conditional_requirements", "الشروط المعلقة", "Conditions still pending"),
        ("corequisites_to_take_together", "المتطلبات التي تدرس بالتزامن", "Corequisites to take together"),
    ]:
        vals = check.get(key) or []
        if vals:
            lines += ["", f"### {heading_ar if ar else heading_en}"]
            lines.extend(f"- {x}" for x in vals)
    if check.get("minimum_earned_hours_required") is not None:
        lines.append((f"- الساعات المكتسبة: {check.get('earned_hours')}؛ المطلوب: {check.get('minimum_earned_hours_required')}"
                      if ar else f"- Earned hours: {check.get('earned_hours')}; required: {check.get('minimum_earned_hours_required')}"))
    lines += ["", "*هذا فحص إرشادي حسب البيانات المتاحة، وليس تسجيلًا رسميًا.*" if ar else
              "*This is an advisory check based on available data, not an official registration.*"]
    return "\n".join(lines)


def _render_policy_answer(question: str, state: AdvisorState) -> str:
    ar = _is_arabic(question)
    policy = state.get("policy_result") or {}
    results = policy.get("results") or []
    if not results:
        detail = policy.get("error")
        if detail:
            return ("فهرس اللائحة غير متاح حاليًا. أبلغ مسؤول النظام لإعادة بناء الفهرس، ثم أعد المحاولة."
                    if ar else "The bylaws index is unavailable. Ask the system administrator to rebuild it, then try again.")
        return ("لم أعثر على نص ذي صلة في ملف اللائحة المفهرس، لذلك لن أخمّن القاعدة. راجع المرشد الأكاديمي للتأكيد."
                if ar else "I could not find a relevant passage in the indexed bylaws, so I will not guess the rule. Please confirm with the academic advisor.")
    lines = ["## النصوص ذات الصلة من اللائحة" if ar else "## Relevant bylaws excerpts"]
    for item in results[:3]:
        citation = item.get("citation") or item.get("title") or ("مرجع من اللائحة" if ar else "Bylaws reference")
        excerpt = (item.get("text") or "").strip()
        if len(excerpt) > 1500:
            excerpt = excerpt[:1500].rsplit(" ", 1)[0] + " …"
        lines += ["", f"**{citation}**"]
        if excerpt:
            lines.append("> " + excerpt.replace("\n", "\n> "))
    lines += ["", "*المعروض مقتطفات مسترجعة من ملف اللائحة المفهرس؛ يجب مطابقة النص مع النسخة الرسمية السارية قبل اتخاذ إجراء.*" if ar else
              "*These are retrieved excerpts from the indexed bylaw file. Verify them against the current official version before taking action.*"]
    return "\n".join(lines)


def _reason_text(reason) -> str:
    if isinstance(reason, dict):
        if reason.get("reason"):
            value = reason["reason"]
            return _join_values(value)
        return "; ".join(f"{k}: {_join_values(v)}" for k, v in reason.items() if v not in (None, "", [], {}))
    return _join_values(reason)


def _render_what_if_answer(question: str, state: AdvisorState) -> str:
    ar = _is_arabic(question)
    plan = state.get("planning_result") or {}
    if plan.get("error"):
        matches = plan.get("matches") or []
        msg = ("تعذر تنفيذ المحاكاة: " if ar else "I could not run the scenario: ") + str(plan["error"])
        if matches:
            msg += "\n" + ("اختر كود المقرر:" if ar else "Choose a course code:") + "\n" + "\n".join(
                f"- **{m.get('code')}** — {m.get('name', '')}" for m in matches)
        return msg
    target = plan.get("target_course") or {}
    baseline = plan.get("baseline_plan") or {}
    scenario = plan.get("scenario_plan") or {}
    lines = ["## محاكاة تأجيل مقرر" if ar else "## Course-delay scenario",
             f"- **المقرر:** {target.get('code', '')} — {target.get('name', '')}",
             f"- **الفصل محل المقارنة:** {plan.get('term') or state.get('term') or ('الفصل القادم' if ar else 'the next term')}",
             ("- **كان المقرر ضمن الخطة الأساسية:** " + ("نعم" if plan.get("target_was_in_baseline_plan") else "لا")) if ar else
             ("- **Course was in the baseline plan:** " + ("Yes" if plan.get("target_was_in_baseline_plan") else "No")),
             "", "### الخطة الأساسية" if ar else "### Baseline plan",
             f"- المقررات: {_join_values(baseline.get('courses') or [])}" if ar else f"- Courses: {_join_values(baseline.get('courses') or [])}",
             f"- الساعات: {_display(baseline.get('credit_hours'))}" if ar else f"- Credit hours: {_display(baseline.get('credit_hours'))}",
             "", "### الخطة بعد التأجيل" if ar else "### Plan after delaying the course",
             f"- المقررات: {_join_values(scenario.get('courses') or [])}" if ar else f"- Courses: {_join_values(scenario.get('courses') or [])}",
             f"- الساعات: {_display(scenario.get('credit_hours'))}" if ar else f"- Credit hours: {_display(scenario.get('credit_hours'))}"]
    removed, added = plan.get("removed_from_plan") or [], plan.get("added_to_plan") or []
    lines += ["", "### الاختلافات" if ar else "### Changes",
              f"- مقررات لم تعد ضمن الخطة: {_join_values(removed) if removed else 'لا يوجد' if ar else 'None'}" if ar else
              f"- Removed from the plan: {_join_values(removed) if removed else 'None'}",
              f"- مقررات أضيفت بدلًا منها: {_join_values(added) if added else 'لا يوجد' if ar else 'None'}" if ar else
              f"- Added instead: {_join_values(added) if added else 'None'}"]
    downstream = plan.get("downstream_prerequisite_courses") or []
    if downstream:
        lines += ["", "### مقررات لاحقة تعتمد عليه" if ar else "### Downstream prerequisite courses"]
        lines.extend(f"- **{c.get('code')}** — {c.get('name', '')}; offered in: {_join_values(c.get('offered_in'))}" for c in downstream)
    if plan.get("potential_delay"):
        lines.append(("قد يؤثر التأجيل في مقررات لاحقة تعتمد على هذا المقرر." if ar else
                      "Delaying this course may affect later courses that depend on it."))
    else:
        lines.append(("لم تُظهر هذه المقارنة اعتمادًا لاحقًا مؤكدًا أو أن المقرر لم يكن ضمن الخطة الأساسية." if ar else
                      "This comparison did not identify a confirmed downstream dependency, or the course was not in the baseline plan."))
    lines += ["", "*لا يمكن تقدير عدد الفصول التي سيتأخرها التخرج بدقة؛ جداول طرح المقررات المستقبلية الرسمية غير متاحة. هذه محاكاة فقط ولا تغيّر السجل.*" if ar else
              "*An exact graduation delay cannot be estimated because official future-term offerings are unavailable. This is a simulation only and does not change your record.*"]
    return "\n".join(lines)


def _render_planning_answer(question: str, state: AdvisorState) -> str:
    ar = _is_arabic(question)
    plan = state.get("planning_result") or {}
    validation = state.get("requested_plan_validation") or {}
    schedule_result = state.get("schedule_result") or {}
    if plan.get("error"):
        msg = ("لم أتمكن من إنشاء خطة صالحة: " if ar else "I could not produce a valid plan: ") + str(plan["error"])
        errors = validation.get("errors") or plan.get("validation_errors") or []
        if errors:
            msg += "\n\n" + ("الأسباب:" if ar else "Reasons:") + "\n" + "\n".join(
                f"- {_reason_text(e)}" for e in errors)
        return msg
    title = "## خطة المقررات المقترحة" if ar else "## Suggested course plan"
    term = plan.get("term_label") or plan.get("term") or state.get("term") or ("الفصل القادم" if ar else "next term")
    lines = [title, f"- **الفصل:** {term}" if ar else f"- **Term:** {term}"]
    limit = plan.get("credit_limit") or validation.get("credit_limit") or {}
    if limit:
        lines.append((f"- **حد الساعات:** من {_display(limit.get('min_hours'))} إلى {_display(limit.get('max_hours'))} ساعة"
                      if ar else f"- **Credit-load range:** {_display(limit.get('min_hours'))}–{_display(limit.get('max_hours'))} hours"))
    courses = plan.get("recommended") or plan.get("selected_courses") or []
    if courses:
        lines += ["", "### المقررات" if ar else "### Courses"]
        for index, c in enumerate(courses, start=1):
            code = c.get("code", "")
            name = c.get("name") or c.get("name_en") or ""
            hours = c.get("credit_hours", "?")
            lines.append(f"#### {index}. **{code} — {name}**")
            lines.append(f"- **الساعات:** {hours}" if ar else f"- **Credits:** {hours} hours")
            why = c.get("why") or []
            if why:
                lines.append("- **سبب الاختيار:** " + _join_values(why) if ar else "- **Reason:** " + _join_values(why))
            if c.get("conditional") or c.get("only_if_passing_current_courses"):
                conditions = c.get("only_if_passing_current_courses") or []
                lines.append("- **الحالة:** مشروط باجتياز " + _join_values(conditions or ["مواد الفصل الحالي"]) if ar else
                             "- **Status:** Conditional on passing " + _join_values(conditions or ["current in-progress courses"]))
            if c.get("note"):
                lines.append("- **ملاحظة:** " + str(c["note"]) if ar else "- **Note:** " + str(c["note"]))
    else:
        lines.append("\n" + ("لم تُرجع أداة التخطيط مقررات مقترحة." if ar else "The planner returned no recommended courses."))
    total = plan.get("total_credit_hours", validation.get("total_credit_hours"))
    if total is not None:
        lines.append((f"\n**إجمالي الساعات المقترحة: {total}**" if ar else f"\n**Total proposed credit hours: {total}**"))

    alternatives = plan.get("alternatives_not_chosen") or []
    if alternatives:
        lines += ["", "### بدائل لم تدخل الخطة" if ar else "### Eligible alternatives not selected"]
        for c in alternatives[:5]:
            why = c.get("left_out_because") or []
            lines.append(f"- **{c.get('code')} — {c.get('name', '')}**")
            if why:
                lines.append(("  - سبب الاستبعاد: " if ar else "  - Left out because: ") + _join_values(why))
    warnings = plan.get("warnings") or validation.get("warnings") or []
    if warnings:
        lines += ["", "### تنبيهات" if ar else "### Warnings"]
        lines.extend(f"- {w}" for w in warnings)

    errors = validation.get("errors") or []
    if errors:
        lines += ["", "### مشكلات في المواد التي اخترتها" if ar else "### Issues with the requested courses"]
        lines.extend(f"- {_reason_text(e)}" for e in errors)

    if state.get("retry_count", 0):
        for e in state.get("validation_errors", []) or []:
            code = e.get("course_excluded_for_replanning")
            reason = e.get("reason")
            if code:
                lines += ["", (f"**أُعيد التخطيط مرة واحدة بعد استبعاد {code}: {reason}**" if ar else
                                 f"**The plan was recalculated once after excluding {code}: {reason}**")]

    if schedule_result.get("success"):
        lines += ["", "### الشعب والأوقات المقترحة" if ar else "### Suggested sections and meeting times"]
        day_ar = {"SATURDAY": "السبت", "SUNDAY": "الأحد", "MONDAY": "الاثنين", "TUESDAY": "الثلاثاء",
                  "WEDNESDAY": "الأربعاء", "THURSDAY": "الخميس", "FRIDAY": "الجمعة"}
        for section in schedule_result.get("assigned_sections", []):
            meetings = ", ".join(
                f"{day_ar.get(str(m.get('day', '')).upper(), m.get('day')) if ar else m.get('day')} {m.get('start')}–{m.get('end')}"
                for m in section.get("meeting_times", []))
            lines.append(f"- **{section.get('course_code')} / {section.get('section_code')}**")
            lines.append(f"  - **المواعيد:** {meetings}" if ar else f"  - **Meeting times:** {meetings}")
            lines.append(f"  - **المقاعد المتاحة:** {section.get('seats_available')}" if ar else
                         f"  - **Available seats:** {section.get('seats_available')}")
    elif schedule_result and not schedule_result.get("skipped"):
        lines += ["", "### نتيجة فحص الجدول" if ar else "### Timetable check"]
        lines.append("تعذر إيجاد تركيبة شعب تحقق كل القيود." if ar else
                     "No section combination satisfying all timetable constraints was found.")
        lines.extend(f"- {r}" for r in (schedule_result.get("reasons") or []))
    elif state.get("intent") == "SCHEDULE":
        lines += ["", ("لم تتوفر نتيجة صالحة لفحص الشعب." if ar else "No valid section-check result is available.")]

    if plan.get("degree_audit_summary"):
        degree = plan["degree_audit_summary"]
        if degree.get("remaining_hours") is not None:
            lines.append((f"\nالساعات المتبقية حسب تدقيق الخطة: {degree['remaining_hours']}" if ar else
                          f"\nRemaining hours in the degree audit: {degree['remaining_hours']}"))
    if schedule_result.get("schedule_data_is_synthetic") or schedule_result.get("success") is not None:
        lines += ["", "*مواعيد الشعب وأعداد المقاعد في هذه النسخة بيانات تجريبية وليست جدولًا رسميًا. لم يتم تسجيل أي مقرر.*" if ar else
                  "*Section times and seat counts in this prototype are synthetic demo data, not an official timetable. No courses were registered.*"]
    else:
        lines += ["", "*هذه خطة مقترحة فقط؛ لم يتم تسجيل أي مقرر.*" if ar else
                  "*This is a recommendation only; no courses were registered.*"]
    return "\n".join(lines)


def _render_general_answer(question: str) -> str:
    if _is_arabic(question):
        return ("أهلًا! أستطيع مساعدتك في:\n"
                "- عرض المعدل والساعات والتقدم الأكاديمي.\n"
                "- شرح بنود اللائحة من النصوص المتاحة.\n"
                "- فحص متطلبات مقرر وأهليتك له.\n"
                "- اقتراح خطة دراسية وفحص تعارضات الجدول.\n"
                "- محاكاة تأجيل مقرر أو متابعة طلب استثناء.\n\n"
                "اكتب سؤالك مع كود المقرر عند السؤال عن مقرر محدد.")
    return ("Hello! I can help you with:\n"
            "- Your GPA, earned hours, and graduation progress.\n"
            "- Relevant excerpts from the indexed academic bylaws.\n"
            "- Prerequisite and course-eligibility checks.\n"
            "- Course recommendations and timetable-conflict checks.\n"
            "- Course-delay scenarios and exception-request status.\n\n"
            "Include a course code when asking about a specific course.")


def _fallback_answer(question: str, state: AdvisorState) -> str:
    """Deterministic response formatter: user-facing answers never expose raw tool JSON."""
    intent = state.get("intent")
    if intent in {"EXCEPTION", "EXCEPTION_STATUS", "CONFIRM", "CANCEL"}:
        ar = _is_arabic(question)
        result = state.get("exception_result") or {}
        if result.get("mode") == "need_info":
            check = result.get("check") or {}
            missing = set(check.get("missing") or [])
            if check.get("exception_type") == "CREDIT_LOAD_OVERRIDE" and "course_codes" in missing:
                term = check.get("term") or state.get("term") or ("الفصل المطلوب" if ar else "the requested term")
                answer = (f"أحتاج قائمة كاملة بكل المقررات التي تريد تسجيلها في {term}، بما فيها المقرر الذي سيؤدي إلى تجاوز الحد. أرسل الأكواد مفصولة بفواصل."
                          if ar else
                          f"I need your complete proposed course list for {term}, including the course that would exceed the limit. Send all course codes separated by commas.")
                if "justification" in missing:
                    answer += (" واكتب سبب الطلب بكلماتك." if ar else " Also include your reason in your own words.")
                return answer
            items = []
            if "course_codes" in missing:
                items.append("أكواد جميع المقررات المعنية" if ar else "the course code(s) involved")
            if "justification" in missing:
                items.append("سبب الطلب بكلماتك" if ar else "your reason in your own words")
            if "term" in missing:
                items.append("الفصل الدراسي" if ar else "the academic term")
            if items:
                return (("من فضلك أرسل " if ar else "Please provide ") + (" و" if ar else " and ").join(items) + ".")
            return ("أرسل المعلومات الناقصة المطلوبة حتى أتمكن من متابعة التحقق." if ar else
                    "Please provide the missing information so I can continue the checks.")
        rendered = _render_exception_result(result, question) if result else ""
        if rendered:
            return rendered
        status = state.get("approval_status", "")
        status_text = {
            "DECLINED": ("تم إلغاء المسودة ولم يُرسل الطلب." if ar else "The draft was cancelled; nothing was submitted."),
            "NOTHING_PENDING": ("لا يوجد طلب ينتظر التأكيد حاليًا." if ar else "There is no request waiting for confirmation."),
            "EXPIRED": ("انتهت مهلة التأكيد وتم إلغاء المسودة. أعد طلب تجهيزها عند الحاجة." if ar else
                        "The confirmation expired and the draft was discarded. Ask me to prepare it again if needed."),
        }
        return status_text.get(status, _render_general_answer(question))
    if intent == "POLICY":
        return _render_policy_answer(question, state)
    if intent == "PROFILE":
        return _render_profile_answer(question, state)
    if intent == "PREREQUISITE":
        return _render_prerequisite_answer(question, state)
    if intent == "WHAT_IF":
        return _render_what_if_answer(question, state)
    if intent == "ROADMAP":
        return _render_roadmap_answer(question, state)
    if intent == "MONITOR":
        return _render_monitoring_answer(question, state.get("monitoring_result") or {})
    if intent in {"PLANNING", "SCHEDULE"}:
        return _render_planning_answer(question, state)
    return _render_general_answer(question)


def _is_arabic(text: str) -> bool:
    return bool(re.search(r"[\u0600-\u06FF]", text or ""))


def _registration_message(state: AdvisorState, sid: int, question: str) -> str:
    ar = _is_arabic(question)
    lines = []
    shown = False
    for term in registration.registration_terms():
        reg = registration.get_registration(sid, term)
        if reg:
            shown = True
            lines.append((f"تسجيلك لفصل {term}:" if ar else f"Your registration for {term}:"))
            for c in reg["courses"]:
                times = ", ".join(f"{m['day'][:3]} {m['start']}-{m['end']}" for m in c["meeting_times"])
                lines.append(f"- {c['code']} {c['name']} | {c['section_code']} | {c['credit_hours']}h | {times}" + (" (conditional)" if c["conditional"] else ""))
            lines.append((f"المجموع: {reg['total_hours']} ساعة" if ar else f"Total: {reg['total_hours']} credit hours"))
    if state.get("intent") == "REGISTRATION_VIEW":
        if not shown:
            lines.append("ليس لديك تسجيل لأي فصل مفتوح بعد." if ar else "You have no registration for an open term yet.")
    else:
        lines.append("")
        lines.append("التسجيل بيتم من صفحة «Registration» في القائمة الجانبية وليس من الشات: اختار الفصل ثم المواد والشعب من القوائم المنسدلة واضغط حفظ. يمكنك التعديل أو الحذف من نفس الصفحة، وتسجيل واحد فقط لكل فصل."
                     if ar else
                     "Registration is done on the Registration page (side menu), not in chat: pick the term, then courses and sections from the "
                     "drop-downs, and press Save. You can edit or remove it there; only one registration per term is allowed.")
    return "\n".join(lines)


def _confirmation_footer(question: str) -> str:
    return ("\n\nاكتب «تأكيد» لإرسال الطلب أو «إلغاء» لتجاهله." if _is_arabic(question)
            else "\n\nReply CONFIRM to submit this request to the reviewer, or CANCEL to discard the draft.")


def _response_agent(state: AdvisorState, llm=None, student_id: int | None = None) -> dict:
    question = _latest_user_text(state)
    if state.get("intent") in {"REGISTRATION", "REGISTRATION_VIEW"} and student_id is not None:
        answer = _registration_message(state, student_id, question)
        return {"messages": [AIMessage(content=answer)], "response": answer,
                "tool_trace": state.get("tool_trace", []) + ["Supervisor: registration is handled on the Registration page (no chat write)"]}
    if state.get("general_answered") and state.get("response"):
        answer = state["response"]
        return {"messages": [AIMessage(content=answer)], "response": answer,
                "tool_trace": state.get("tool_trace", []) + ["Supervisor: returned the General Advisor answer"]}
    exc_mode = (state.get("exception_result") or {}).get("mode")
    if exc_mode in {"refused", "not_eligible", "need_type", "draft", "submitted", "status"}:
        answer = _render_exception_result(state["exception_result"], question)
        if state.get("approval_status") == "AWAITING_CONFIRMATION":
            answer += _confirmation_footer(question)
        trace_note = "Supervisor: presented exception result (deterministic text)"
    else:
        answer = _fallback_answer(question, state)
        if state.get("approval_status") == "AWAITING_CONFIRMATION":
            answer += _confirmation_footer(question)
        trace_note = "Supervisor: formatted verified results (deterministic response template)"
    answer = (answer or _render_general_answer(question)).strip()
    return {"messages": [AIMessage(content=answer)], "response": answer,
            "tool_trace": state.get("tool_trace", []) + [trace_note]}


def build_graph(llm=None, checkpointer=None):
    """Compile the advisor graph: specialist agents, monitoring, a General Advisor (read-only tools),
    one bounded replanning loop and one human-confirmation checkpoint."""
    llm = llm or get_llm()

    def supervisor_node(state: AdvisorState, config: RunnableConfig) -> dict:
        return _supervisor_node(state, llm, config)

    def general_node(state: AdvisorState, config: RunnableConfig) -> dict:
        return _general_agent(state, llm, config)

    def response_node(state: AdvisorState, config: RunnableConfig) -> dict:
        try:
            sid = _sid(config)
        except RuntimeError:
            sid = None
        return _response_agent(state, llm, sid)

    g = StateGraph(AdvisorState)
    g.add_node("supervisor", supervisor_node)
    g.add_node("profile_agent", _profile_agent)
    g.add_node("rules_agent", _rules_agent)
    g.add_node("planning_agent", _planning_agent)
    g.add_node("schedule_agent", _schedule_agent)
    g.add_node("exception_agent", _exception_agent)
    g.add_node("human_review", _human_review_node)
    g.add_node("monitoring_agent", _monitoring_agent)
    g.add_node("general_agent", general_node)
    g.add_node("response_agent", response_node)
    g.add_edge(START, "supervisor")
    g.add_conditional_edges("supervisor", _after_supervisor, {
        "profile_agent": "profile_agent", "rules_agent": "rules_agent", "response_agent": "response_agent",
        "exception_agent": "exception_agent", "human_review": "human_review",
        "monitoring_agent": "monitoring_agent", "general_agent": "general_agent",
    })
    g.add_edge("monitoring_agent", "response_agent")
    g.add_edge("general_agent", "response_agent")
    g.add_edge("profile_agent", "rules_agent")
    g.add_conditional_edges("rules_agent", _after_rules, {
        "planning_agent": "planning_agent", "exception_agent": "exception_agent",
        "human_review": "human_review", "response_agent": "response_agent",
    })
    g.add_conditional_edges("human_review", _after_human_review, {
        "exception_agent": "exception_agent", "response_agent": "response_agent"})
    g.add_edge("exception_agent", "response_agent")
    g.add_edge("planning_agent", "schedule_agent")
    g.add_conditional_edges("schedule_agent", _after_schedule, {
        "planning_agent": "planning_agent", "response_agent": "response_agent"
    })
    g.add_edge("response_agent", END)
    return g.compile(checkpointer=checkpointer or MemorySaver())


def ask(graph, student_id: int, question: str, thread_id: str | None = None) -> str:
    """Send one request through Supervisor -> Profile -> Rules -> Planning -> Schedule as needed."""
    cfg = {
        "configurable": {"student_id": student_id, "thread_id": thread_id or f"student-{student_id}"},
        "recursion_limit": 40,
    }
    result = graph.invoke({"messages": [HumanMessage(content=question)]}, cfg)
    content = result.get("response") or (result["messages"][-1].content if result.get("messages") else "")
    if isinstance(content, list):
        content = "".join(b.get("text", "") if isinstance(b, dict) else str(b) for b in content)
    return str(content or "").strip()
