"""Deterministic text helpers for the registration and exception/approval workflows.

Nothing here calls an LLM.  Confirmation in particular MUST stay deterministic: a write only happens after the
student sends an unambiguous confirm word in the turn right after a proposal (see agent.human_review).
"""
from __future__ import annotations

import re

_CODE = r"(?<![A-Za-z0-9])[A-Za-z]{2,5}\s*-?\s*\d{3}(?!\d)"
_DIACRITICS = re.compile(r"[\u0640\u064B-\u065F]")
_PUNCT = re.compile(r"[^\w\s\-]", re.UNICODE)


def normalize(text: str) -> str:
    text = _DIACRITICS.sub("", (text or "").lower())
    text = text.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا").replace("ى", "ي").replace("ة", "ه")
    return " ".join(_PUNCT.sub(" ", text).split())


def extract_codes(text: str) -> list[str]:
    found = re.findall(_CODE, text or "")
    return list(dict.fromkeys(re.sub(r"[\s\-]+", "", c).upper() for c in found))


# ---------------------------------------------------------------------------------------------
# confirmation (deterministic)
# ---------------------------------------------------------------------------------------------
_CONFIRM = {normalize(x) for x in [
    "confirm", "confirmed", "i confirm", "yes", "yes confirm", "yes i confirm", "y", "ok", "okay", "go ahead",
    "yes go ahead", "proceed", "do it", "approve", "i approve",
    "نعم", "ايوه", "أيوه", "ايوة", "أيوة", "تمام", "موافق", "أنا موافق", "اوافق", "أوافق", "أؤكد", "اؤكد", "تأكيد",
    "اكد", "أكد", "نفذ", "كمل", "اعتمد",
]}
_CANCEL = {normalize(x) for x in [
    "no", "n", "cancel", "stop", "never mind", "nevermind", "dont", "don't", "no cancel", "decline", "abort",
    "لا", "لأ", "لاا", "الغاء", "إلغاء", "الغي", "ألغي", "مش موافق", "لا شكرا", "متنفذش", "بلاش", "وقف",
]}


def is_confirmation(text: str) -> bool:
    return normalize(text) in _CONFIRM


def is_cancellation(text: str) -> bool:
    return normalize(text) in _CANCEL


# ---------------------------------------------------------------------------------------------
# registration requests
# ---------------------------------------------------------------------------------------------
_REGISTRATION_HELP = [
    r"\bhow (?:do|can) i (?:register|enroll)\b", r"\bhow to (?:register|enroll)\b",
    r"\bwhere can i (?:register|enroll)\b", r"ازاي اسجل", r"كيف اسجل", r"طريقة التسجيل",
]
_REGISTER = [
    r"\bregister (me|us|these|them|those|the (plan|courses|schedule|timetable)|it|my (plan|courses))\b",
    r"\bregister (for |in )?" + _CODE, r"\benroll (me )?in " + _CODE,
    r"\benroll me\b", r"\bsign me up\b", r"\bgo ahead and register\b", r"\bplease register\b",
    r"سجل لي", r"سجلي", r"سجلني", r"اعمل لي تسجيل", r"ثبت التسجيل", r"سجل المواد", r"سجل الخطه", r"سجل الجدول",
]
_REMOVE = [
    r"\b(cancel|remove|delete|clear|undo)\b.*\b(my )?registration\b", r"\bwithdraw my registration\b",
    r"الغي تسجيلي", r"احذف تسجيلي", r"امسح تسجيلي", r"الغاء التسجيل", r"الغاء تسجيلي", r"شيل تسجيلي",
]
_EDIT_PHRASES = [
    r"\b(edit|change|modify|update)\b.*\bregistration\b", r"عدل تسجيلي", r"غير تسجيلي", r"تعديل التسجيل", r"عدل التسجيل",
]
_VIEW = [
    r"\bmy registration\b", r"\bshow .*registration\b", r"\bwhat am i registered\b", r"\bregistered courses\b",
    r"\bcurrent registration\b", r"تسجيلي", r"المواد المسجله", r"المواد اللي سجلتها", r"انا مسجل",
]
_DROP_MARKERS = [r"\bdrop\b", r"\bremove\b", r"\bdelete\b", r"\bcancel\b", r"\bwithdraw from\b",
                 r"احذف", r"شيل", r"الغي", r"امسح", r"احذفلي"]
_ADD_MARKERS = [r"\badd\b", r"\binclude\b", r"\bregister\b", r"\benroll( in)?\b", r"اضف", r"ضيف", r"زود", r"سجل"]
_SWAP_EN = re.compile(rf"(?:replace|swap|switch)\s+({_CODE})\s+(?:with|for|to|by)\s+({_CODE})", re.I)
_SWAP_AR = re.compile(rf"(?:بدل|استبدل|غير)\s+({_CODE})\s+(?:ب|بـ|ل|الي|مع)\s*({_CODE})", re.I)


def _any(patterns: list[str], text: str) -> bool:
    return any(re.search(p, text) for p in patterns)


def parse_registration_request(question: str) -> dict | None:
    """Return {action: view|register|edit|remove, add, drop, codes} or None when this is not a registration turn.

    Reading registration status ("what am I registered in?") is allowed; anything that changes a registration
    returns a *proposal* request - the write happens only after confirmation."""
    q = normalize(question)
    codes = extract_codes(question)
    # Eligibility questions belong to Academic Rules, not the Registration page.
    # Explicit imperative requests ("register me for CCE101") remain registration intents.
    registration_help = _any(_REGISTRATION_HELP, q)
    if not registration_help and re.search(r"\b(?:can i|may i|am i allowed to|do i qualify to)\s+(?:register|enroll)\b", q):
        return None
    if _any(_REMOVE, q) and not codes:
        return {"action": "remove", "add": [], "drop": [], "codes": []}

    add: list[str] = []
    drop: list[str] = []
    swap = _SWAP_EN.search(question or "") or _SWAP_AR.search(question or "")
    if swap:
        drop = [re.sub(r"[\s\-]+", "", swap.group(1)).upper()]
        add = [re.sub(r"[\s\-]+", "", swap.group(2)).upper()]
    else:
        # nearest preceding drop/add marker decides each course code
        markers = []
        for pat in _DROP_MARKERS:
            markers += [(m.start(), "drop") for m in re.finditer(pat, q)]
        for pat in _ADD_MARKERS:
            markers += [(m.start(), "add") for m in re.finditer(pat, q)]
        markers.sort()
        for m in re.finditer(_CODE, question or ""):
            code = re.sub(r"[\s\-]+", "", m.group(0)).upper()
            pos_in_q = len(normalize((question or "")[: m.start()]))
            kind = None
            for pos, k in markers:
                if pos <= pos_in_q:
                    kind = k
            if kind == "drop" and code not in drop:
                drop.append(code)
            elif kind == "add" and code not in add:
                add.append(code)
    if drop or _any(_EDIT_PHRASES, q):
        return {"action": "edit", "add": add, "drop": drop, "codes": codes}
    if add and re.search(r"\b(add|include)\b|اضف|ضيف|زود", q):
        return {"action": "edit", "add": add, "drop": [], "codes": codes}
    if _any(_REGISTRATION_HELP, q):
        return {"action": "register", "add": [], "drop": [], "codes": codes}
    if _any(_REGISTER, q):
        return {"action": "register", "add": [], "drop": [], "codes": codes}
    if _any(_VIEW, q):
        return {"action": "view", "add": [], "drop": [], "codes": []}
    return None


# ---------------------------------------------------------------------------------------------
# exception / approval requests
# ---------------------------------------------------------------------------------------------
_EXCEPTION_WORDS = ["exception", "petition", "override", "special approval", "استثناء", "استثنايي", "موافقه استثنايي",
                    "طلب موافقه", "approval request", "request approval", "underload"]
_CREDIT_LOAD_EXCEPTION = re.compile(
    r"\b(?:one|a|an|1)\s+(?:extra|additional|more)\s+(?:course|class)\b.{0,90}"
    r"\b(?:above|over|beyond|exceed(?:ing)?)\b.{0,45}\b(?:credit|hour|load|limit)\b|"
    r"\b(?:above|over|beyond)\s+(?:my\s+)?(?:credit|hour|course|load)?\s*limit\b|"
    r"\b(?:exceed|exceeding|go over|overload)\b.{0,60}\b(?:credit|hour|load|limit)\b",
    re.I,
)
_TYPE_KEYWORDS = [  # order = priority
    ("PREREQUISITE_WAIVER", ["prerequisite", "prereq", "متطلب سابق", "شرطها السابق", "شرط سابق", "مستوفي شرط",
                             "مستوفي شرطها", "المتطلبات السابقه", "المتطلب السابق"]),
    ("CREDIT_LOAD_OVERRIDE", ["exceed the maximum", "exceed maximum", "more hours", "extra hours", "overload",
                              "credit limit", "hour limit", "above the limit", "over the limit", "below the minimum",
                              "underload", "less than the minimum", "fewer than the minimum", "graduation minimum load",
                              "تجاوز الحد", "أقل من الحد الأدنى", "اقل من الحد الادنى", "أقل من الحد الأدني",
                              "الحد الأدنى للساعات", "الحد الادنى للساعات", "ساعات أقل من الحد", "عبء دراسي أقل",
                              "ساعات زياده", "ساعات اضافيه", "زياده الساعات", "اكتر من الحد", "الحد الاقصي للساعات",
                              "الحد الاقصى للساعات", "زياده عن الحد"]),
    ("LATE_REGISTRATION", ["late registration", "register late", "missed the registration", "missed registration",
                           "تسجيل متاخر", "التسجيل المتاخر", "فاتني التسجيل", "فاتني ميعاد التسجيل", "فات ميعاد التسجيل"]),
    ("COURSE_OPENING_BELOW_MINIMUM", ["open the course", "open a section", "course is not offered", "not offered",
                                      "isn t offered", "فتح مقرر", "فتح الماده", "مش مطروحه", "غير مطروحه", "مش مطروح",
                                      "فتح شعبه"]),
    ("OTHER_UNIVERSITY_COURSE", ["another university", "other university", "different university", "جامعه اخري",
                                 "جامعه اخرى", "جامعه تانيه", "جامعه تانية"]),
    ("COURSE_WITHDRAWAL", ["withdraw", "withdrawal", "انسحاب", "انسحب", "اسحب ماده", "اسحب مقرر"]),
    ("SEAT_CAPACITY_OVERRIDE", ["section is full", "full section", "over capacity", "شعبه مليانه", "الشعبه ممتلئه",
                                "شعبه كامله", "شعبها كامله", "شعبها مليانه", "شعبه كاملة", "اكتمل العدد", "الشعبه كامله",
                                "زياده سعه", "شعبة مليانة", "شعبها كاملة", "الشعبة كاملة", "الشعبة ممتلئة"]),
]
_STATUS_WORDS = [r"\bstatus\b.*\b(request|exception|petition)\b", r"\b(request|exception|petition)\b.*\bstatus\b",
                 r"حاله\s+(الطلب|طلبي|الاستثناء)", r"حاله طلب", r"طلبي (وصل|اتقبل|اتوافق)", r"ex-\d{3,}"]


def extract_request_no(text: str) -> str | None:
    m = re.search(r"\bEX-\d{3,}\b", text or "", re.I)
    return m.group(0).upper() if m else None


_HOURS_OVER = re.compile(r"\b(2[2-9]|3\d)\s*(credit\s*)?(hours?|hrs?|ساعه|ساعات)\b")


def detect_exception_type(question: str) -> str | None:
    q = " " + normalize(question) + " "
    if _HOURS_OVER.search(q) and not any(normalize(w) in q for w in ["prerequisite", "متطلب سابق"]):
        return "CREDIT_LOAD_OVERRIDE"
    for etype, words in _TYPE_KEYWORDS:
        if any(normalize(w) in q for w in words):
            return etype
    return None


def is_exception_status_request(question: str) -> bool:
    q = normalize(question)
    return bool(extract_request_no(question)) or _any(_STATUS_WORDS, q)


def is_exception_request(question: str) -> bool:
    q = " " + normalize(question) + " "
    if any(normalize(w) in q for w in _EXCEPTION_WORDS):
        return True
    # A student may describe the action without using the word "exception", e.g.
    # "I need one extra course above my credit limit to graduate on time".
    # Route that specific overload/underload intent through the deterministic exception workflow.
    if detect_exception_type(question) == "CREDIT_LOAD_OVERRIDE" and _CREDIT_LOAD_EXCEPTION.search(q):
        return True
    return detect_exception_type(question) in {"COURSE_WITHDRAWAL", "LATE_REGISTRATION", "OTHER_UNIVERSITY_COURSE"}


_JUST_MARKERS = re.compile(
    r"(?:\bbecause\b|\bsince\b|\breason is\b|\breason:|\bdue to\b|\bas i\b|السبب|لأني|لاني|لأن|لان|بسبب|علشان|عشان)"
    r"\s*[:,\-]?\s*(.+)$", re.I | re.S)


def extract_justification(question: str) -> str | None:
    """The student's own stated reason, copied verbatim from their message (never generated)."""
    m = _JUST_MARKERS.search(question or "")
    if not m:
        return None
    tail = m.group(1).strip()
    return tail if len(tail) >= 5 else None


def extract_other_university_reason(question: str) -> str | None:
    q = " " + normalize(question) + " "
    if any(w in q for w in ["instructor", "faculty member", "no one teaches", "عضو هيئه التدريس", "مدرس", "دكتور", "مفيش حد يدرس"]):
        return "NO_INSTRUCTOR"
    if any(w in q for w in ["fewer than 10", "minimum enrollment", "less than 10", "عدد الطلاب", "اقل من 10"]):
        return "BELOW_MINIMUM_ENROLLMENT"
    if any(w in q for w in ["graduat", "تخرج", "التخرج"]):
        return "SENIOR_NEEDS_GRADUATION"
    return None


def classify_workflow_intent(question: str) -> str | None:
    """Intents added for the Registration and Exception & Approval agents (None = fall through to old routing)."""
    if is_confirmation(question):
        return "CONFIRM"
    if is_cancellation(question):
        return "CANCEL"
    if is_exception_status_request(question):
        return "EXCEPTION_STATUS"
    if is_exception_request(question):
        return "EXCEPTION"
    reg = parse_registration_request(question)
    if reg:
        return {"view": "REGISTRATION_VIEW", "register": "REGISTRATION", "edit": "REGISTRATION", "remove": "REGISTRATION"}[reg["action"]]
    return None
