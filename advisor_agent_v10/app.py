"""Academic Advisor - Streamlit app.

    streamlit run app.py

Pages
  Advisor Chat     one chat that contains every agent: Student Profile, Academic Rules, Course Planning,
                   Schedule & Conflict, Exception & Approval (the Supervisor routes each message).
  Registration     NOT an agent: drop-downs (term -> group -> course -> section), add courses, save.
                   One registration per student per term; edit or remove it afterwards.
  My Requests      the student's exception / approval requests and their status.
  Advisor Desk     DEMO of the human authority that approves or rejects pending requests.

    Students sign in with their student number and password; the account determines the student context.
"""
from __future__ import annotations

import logging
import re
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

try:  # optional: read DATABASE_URL / API keys from a local .env file
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parent / ".env")
except ImportError:
    pass

import pandas as pd  # noqa: E402
import streamlit as st  # noqa: E402

from advisor import auth, config, db, terms  # noqa: E402
from advisor.services import exception_requests as X, planning, registration, schedule, student  # noqa: E402
from advisor.ui import configure_arabic_ui  # noqa: E402

st.set_page_config(page_title="المرشد الأكاديمي", page_icon="🎓", layout="wide")
configure_arabic_ui()
LOGGER = logging.getLogger("academic_advisor.app")

DAY_ORDER = ["SATURDAY", "SUNDAY", "MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY"]
SAMPLE_PROMPTS = [
    "إيه معدلي التراكمي وفاضلي كام ساعة؟",
    "اعمل لي خطة للترم الجاي من غير محاضرات يوم الخميس وحل أي تعارض في الجدول.",
    "هل ممكن أتخرج خلال 3 ترمات؟ وريني خطة لكل ترم.",
    "إيه اللي يحصل لو أجلت مادة CCE331؟",
    "بلغني لو اتفتح مكان في CCE452",
    "اللائحة بتقول إيه عن الحد الأقصى للساعات؟",
    "عاوز أقدم طلب استثناء لتسجيل مادة لسه ما خلصتش متطلبها السابق.",
    "إيه حالة طلبات الاستثناء بتاعتي؟",
]


# ---------------------------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------------------------
def fmt_times(meeting_times: list[dict]) -> str:
    return ", ".join(f"{m['day'][:3]} {m['start']}-{m['end']}" for m in meeting_times) or "no meeting times"


def timetable_df(courses: list[dict]) -> pd.DataFrame:
    rows = []
    for c in courses:
        for m in c["meeting_times"]:
            rows.append({"Day": m["day"].title(), "From": m["start"], "To": m["end"], "Course": f"{c['code']} {c.get('name', '')}",
                         "Section": c["section_code"], "_o": DAY_ORDER.index(m["day"]) if m["day"] in DAY_ORDER else 9})
    if not rows:
        return pd.DataFrame(columns=["Day", "From", "To", "Course", "Section"])
    return pd.DataFrame(rows).sort_values(["_o", "From"]).drop(columns="_o").reset_index(drop=True)


def flash(kind: str, message: str) -> None:
    st.session_state["flash"] = (kind, message)


def show_flash() -> None:
    item = st.session_state.pop("flash", None)
    if item:
        getattr(st, item[0])(item[1])


def login_screen() -> None:
    """Render the login form and stop the current Streamlit run when unauthenticated."""
    st.title("🎓 المرشد الأكاديمي")
    st.subheader("تسجيل دخول الطالب")
    st.caption("استخدم الرقم الجامعي وكلمة المرور. سيتم اختيار سجلك الأكاديمي من حسابك.")
    with st.form("login_form"):
        identifier = st.text_input("الرقم الجامعي", placeholder="مثال: 20214002")
        password = st.text_input("كلمة المرور", type="password")
        submitted = st.form_submit_button("تسجيل الدخول", type="primary", use_container_width=True)
    if submitted:
        try:
            user = auth.authenticate(identifier, password)
        except Exception as exc:  # noqa: BLE001
            LOGGER.exception("Student login failed")
            st.error("The login service is temporarily unavailable. Check the database connection or contact the system administrator.")
            st.stop()
        if user is None:
            st.error("الرقم الجامعي أو كلمة المرور غير صحيحة.")
        elif user["role"] == "student" and user["status"] != "ACTIVE":
            st.error(f"This account is {user['status'].lower()} and cannot access student services.")
        else:
            st.session_state["auth_user"] = user
            st.rerun()


@st.cache_data(ttl=20, show_spinner=False)
def load_students() -> list[dict]:
    return db.fetch_all(
        """SELECT s.id, s.student_number, s.full_name, s.status, p.code AS program
           FROM students s JOIN programs p ON p.id = s.program_id ORDER BY s.student_number""")


@st.cache_data(ttl=30)
def get_student_profile_cached(student_id: int) -> dict:
    return student.get_student_profile(student_id)


def check_database() -> str | None:
    """Return an error message if the database is not ready, else None."""
    try:
        db.fetch_one("SELECT 1 AS ok")
    except Exception as exc:  # noqa: BLE001
        LOGGER.exception("Database readiness check failed")
        database_target = config.DATABASE_URL.rsplit("@", 1)[-1]
        error_text = str(exc).lower()
        if "password authentication failed" in error_text:
            return (
                f"PostgreSQL is reachable at {database_target}, but it rejected the password "
                "for the configured database user.\n\n"
                "Update DATABASE_URL in the `.env` file next to `app.py`. For the default local "
                "setup, use: `postgresql://postgres:YOUR_PASSWORD@localhost:5432/advisor`. "
                "The `postgres:postgres` value in `.env.example` is only a placeholder. "
                "Then restart the app with `run_app.bat`."
            )
        return (f"Cannot connect to PostgreSQL ({database_target}).\n\n"
                "Check that PostgreSQL is running and that DATABASE_URL in `.env` is correct. "
                "If the database has not been initialized, review README.md before running `python setup_db.py`.")
    try:
        row = db.fetch_one("SELECT to_regclass('public.registrations') AS t, to_regclass('public.students') AS s")
        if not row["s"]:
            return "The database is empty. Run `python setup_db.py` to create the schema and demo data."
        if not row["t"]:
            return "Registration tables are missing. Run `python setup_db.py` (it applies migration_v6_registration_exceptions.sql)."
    except Exception:  # noqa: BLE001
        LOGGER.exception("Database schema readiness check failed")
        return "Could not verify the database schema. Check the application logs and database connection, then try again."
    return None


class OfflineLLM:
    """Used when no model is configured: the graph's deterministic fallbacks write the answers."""

    def bind_tools(self, tools):
        return self

    def invoke(self, messages):
        raise RuntimeError("No LLM configured")


@st.cache_resource(show_spinner="Starting the advisor agents...")
def get_graph():
    from advisor.agent import build_graph
    from advisor.llm import get_llm

    try:
        return build_graph(llm=get_llm()), True
    except Exception:  # noqa: BLE001
        return build_graph(llm=OfflineLLM()), False


def content_text(content) -> str:
    if isinstance(content, list):
        return "".join(b.get("text", "") if isinstance(b, dict) else str(b) for b in content)
    return str(content or "")


# ---------------------------------------------------------------------------------------------
# page: advisor chat
# ---------------------------------------------------------------------------------------------
def page_chat(sid: int, label: str) -> None:
    st.header("💬 المحادثة مع المرشد الأكاديمي")
    st.caption("محادثة واحدة للسؤال عن السجل الأكاديمي واللوائح والخطة الدراسية وتعارضات الجدول وطلبات الاستثناء. "
               "التسجيل في صفحة **التسجيل في المقررات**.")
    student_name = label.split(" — ", 1)[-1]
    graph, llm_ok = get_graph()
    if not llm_ok:
        st.warning("نموذج اللغة غير متاح حاليًا. ما زالت الفحوصات الأكاديمية الأساسية تعمل، لكن قد تحتاج الأسئلة غير الواضحة إلى صياغة أدق.")
    chats = st.session_state.setdefault("chats", {})
    chat = chats.setdefault(sid, {"thread": f"web-{sid}-{uuid.uuid4().hex[:8]}", "messages": [], "awaiting": False})

    with st.sidebar:
        st.markdown("**جرّب أن تسأل:**")
        for i, prompt in enumerate(SAMPLE_PROMPTS):
            if st.button(prompt, key=f"sample_{i}", use_container_width=True):
                st.session_state["queued_input"] = prompt
        if st.button("🧹 محادثة جديدة", use_container_width=True):
            chats.pop(sid, None)
            st.rerun()

    typed = st.chat_input("اسأل عن سجلك أو اللائحة أو الخطة أو الجدول أو طلب استثناء...")
    text = st.session_state.pop("queued_input", None) or typed
    if text:
        chat["messages"].append({"role": "user", "content": text})
        try:
            with st.spinner("جاري تحليل طلبك..."):
                cfg = {"configurable": {"student_id": sid, "thread_id": chat["thread"]}, "recursion_limit": 40}
                result = graph.invoke({"messages": [("user", text)]}, cfg)
            answer = content_text(result.get("response") or (result.get("messages") or [{}])[-1].content).strip()
            chat["messages"].append({"role": "assistant", "content": answer, "trace": result.get("tool_trace", []),
                                     "intent": result.get("intent")})
            chat["awaiting"] = result.get("approval_status") == "AWAITING_CONFIRMATION"
        except Exception:  # noqa: BLE001
            LOGGER.exception("Advisor chat request failed for student_id=%s", sid)
            is_arabic = bool(re.search(r"[\u0600-\u06FF]", text or ""))
            safe_message = ("تعذر إكمال الطلب بسبب مشكلة داخلية. لم يتم تنفيذ أي تسجيل. أعد المحاولة، وإذا تكررت المشكلة تواصل مع مسؤول النظام."
                            if is_arabic else
                            "I could not complete that request because of an internal error. No registration was performed. Please try again; contact the system administrator if it keeps happening.")
            chat["messages"].append({"role": "assistant", "content": safe_message, "trace": []})
            # Reflect the graph's actual one-turn confirmation state if the request failed midway.
            try:
                snapshot = graph.get_state(cfg)
                chat["awaiting"] = bool((snapshot.values or {}).get("pending_action"))
            except Exception:  # the compiled graph may not expose snapshots in a test/offline fallback
                pass

    if not chat["messages"]:
        st.markdown(f"### أهلًا بك يا {student_name} 👋")
        st.write("كيف يمكنني مساعدتك اليوم؟")
        st.info("يمكنك السؤال عن المعدل والساعات المتبقية والمتطلبات السابقة والخطة الدراسية وتعارضات الجدول والتسجيل وطلبات الاستثناء.")
    for m in chat["messages"]:
        with st.chat_message(m["role"]):
            st.markdown(m["content"])
            if m.get("trace"):
                with st.expander(f"Agent trace ({m.get('intent', '')})"):
                    for step in m["trace"]:
                        st.write("• " + step)

    if chat["awaiting"]:
        st.info("هناك مسودة طلب تنتظر قرارك. لم يتم إرسال أي شيء حتى الآن.")
        c1, c2, _ = st.columns([1, 1, 3])
        if c1.button("✅ تأكيد وإرسال", type="primary"):
            st.session_state["queued_input"] = "تأكيد"
            st.rerun()
        if c2.button("✖ إلغاء المسودة"):
            st.session_state["queued_input"] = "إلغاء"
            st.rerun()


# ---------------------------------------------------------------------------------------------
# page: registration (drop-downs, not an agent)
# ---------------------------------------------------------------------------------------------
def section_label(s: dict, held: set[int]) -> str:
    seats = max(0, int(s["seats_available"]))
    if int(s["section_id"]) in held:
        flag = " (your current section)"
    elif s["status"] != "OPEN":
        flag = f" — {s['status']}"
    elif seats == 0:
        flag = " — FULL"
    else:
        flag = ""
    return f"{s['section_code']} · {fmt_times(s['meeting_times'])} · المتاح {seats}/{s['capacity']}{flag}"


def page_registration(sid: int) -> None:
    st.header("📝 التسجيل في المقررات")
    show_flash()
    prof = get_student_profile_cached(sid)
    if "error" in prof:
        st.error(prof["error"])
        return
    if prof["status"] != "ACTIVE":
        st.error(f"حالتك {prof['status']}؛ التسجيل غير متاح حاليًا.")
        return

    open_terms = registration.registration_terms()
    term = st.selectbox("1 · الفصل الدراسي", open_terms, key=f"reg_term_{sid}",
                        format_func=lambda t: f"{t} — {terms.term_label(t)}")
    reg = registration.get_registration(sid, term)
    ekey, dkey = f"editing_{sid}_{term}", f"draft_{sid}_{term}"
    editing = bool(st.session_state.get(ekey)) and reg is not None

    # ------------------------------------------------------------- existing registration (read-only view)
    if reg and not editing:
        st.success(f"لديك تسجيل في **{term}** بإجمالي {reg['total_hours']} ساعة. "
                   "يسمح النظام بتسجيل واحد لكل فصل؛ يمكنك تعديله أو حذفه من الأسفل.")
        df = pd.DataFrame([{"المقرر": c["code"], "الاسم": c["name"], "الشعبة": c["section_code"], "الساعات": c["credit_hours"],
                            "المواعيد": fmt_times(c["meeting_times"]), "مشروط": "نعم" if c["conditional"] else ""}
                           for c in reg["courses"]])
        st.dataframe(df, hide_index=True, use_container_width=True)
        with st.expander("الجدول الأسبوعي", expanded=True):
            st.dataframe(timetable_df(reg["courses"]), hide_index=True, use_container_width=True)
        if any(c["conditional"] for c in reg["courses"]):
            st.caption("مشروط = يعتمد على اجتياز مادة تدرسها حاليًا.")
        c1, c2, _ = st.columns([1, 1, 3])
        if c1.button("✏️ تعديل التسجيل", type="primary"):
            st.session_state[ekey] = True
            st.session_state[dkey] = {c["code"]: int(c["section_id"]) for c in reg["courses"]}
            st.rerun()
        with c2.popover("🗑️ حذف التسجيل"):
            st.warning("سيحذف هذا تسجيلك كاملًا للفصل ويحرر المقاعد.")
            if st.checkbox("نعم، احذف التسجيل", key=f"rm_ok_{sid}_{term}") and st.button("حذف الآن", key=f"rm_go_{sid}_{term}"):
                res = registration.remove_registration(sid, term)
                if res["ok"]:
                    st.session_state.pop(dkey, None)
                    flash("success", f"Your registration for {term} was removed. You can create a new one.")
                else:
                    flash("error", res["errors"][0]["message"])
                st.rerun()
        return

    # ------------------------------------------------------------- builder (new registration or edit)
    options = registration.get_registration_options(sid, term)
    if "error" in options:
        st.error(options["error"])
        return
    limit = options["credit_limit"]
    held = {int(c["section_id"]) for c in reg["courses"]} if reg else set()
    draft: dict = st.session_state.setdefault(dkey, {})

    if editing:
        st.info(f"أنت تعدّل تسجيلك في **{term}**. غيّر القائمة ثم اضغط **حفظ التعديلات**.")
    else:
        st.info(f"لا يوجد تسجيل في **{term}** حتى الآن. أنشئ قائمتك ثم اضغط **حفظ التسجيل**.")
    st.caption(f"Your load limit this term: **{limit['min_hours']}–{limit['max_hours']} credit hours**"
               + (f", at most {limit['max_courses']} courses" if limit.get("max_courses") else "")
               + (f", at most {limit['max_university_courses']} university-requirement courses" if limit.get("max_university_courses") is not None else "")
               + (f", at least {limit['min_program_courses']} program courses" if limit.get("min_program_courses") is not None else "")
               + f" (GPA basis: {limit.get('gpa_basis', '')}).")

    # One-click smoke-test path: propose a normal, bylaw-compliant course load, find open
    # conflict-free sections, then fill the editable draft. This never writes registration.
    if not editing and not draft and st.button("✨ Build a recommended conflict-free demo schedule", key=f"demo_schedule_{sid}_{term}"):
        with st.spinner("Building a recommended load and checking section conflicts..."):
            plan = planning.recommend_courses(sid, term)
            if "error" in plan:
                flash("error", plan["error"])
            elif not plan.get("recommended"):
                flash("warning", "No recommended courses were found for this term.")
            else:
                codes = [c["code"] for c in plan["recommended"]]
                built = schedule.build_schedule(sid, term, codes)
                if not built.get("success"):
                    flash("warning", "The recommended courses were found, but no conflict-free section combination was available. "
                          + " ".join(built.get("reasons", [built.get("error", "Try a different course selection.")])) )
                else:
                    proposed = {x["course_code"]: int(x["section_id"]) for x in built["assigned_sections"]}
                    checked = registration.validate_registration(sid, term, proposed)
                    draft.clear()
                    draft.update(proposed)
                    st.session_state[dkey] = draft
                    if checked.get("valid"):
                        flash("success", f"Loaded a {checked['total_hours']}-hour conflict-free draft. Review it below, then Save registration to write it.")
                    else:
                        details = " ".join(e["message"] for e in checked.get("errors", []))
                        flash("warning", "Loaded the planner's draft for review, but registration checks still need attention: " + details)
            st.rerun()

    by_code = {c["code"]: c for c in options["courses"]}
    available = [c for c in options["courses"] if c["code"] not in draft]
    groups = sorted({g for c in available for g in c["requirement_groups"]})

    st.subheader("2 · اختر مقررًا")
    gcol, ccol = st.columns(2)
    group = gcol.selectbox("مجموعة المتطلبات", ["كل المجموعات"] + groups, key=f"grp_{sid}_{term}")
    pool = [c for c in available if group == "كل المجموعات" or group in c["requirement_groups"]]
    if not pool:
        ccol.selectbox("المقرر", ["(لا توجد مقررات متبقية في هذه المجموعة)"], disabled=True, key=f"crs_empty_{sid}_{term}")
        chosen_code = None
    else:
        chosen_code = ccol.selectbox(
            "المقرر", [c["code"] for c in pool], key=f"crs_{sid}_{term}",
            format_func=lambda code: f"{code} — {by_code[code]['name']} ({by_code[code]['credit_hours']}h)"
                                     + (" · conditional" if by_code[code]["conditional"] else ""))
    if chosen_code:
        info = by_code[chosen_code]
        notes = []
        if info["conditional"]:
            notes.append("Conditional: needs " + ", ".join(map(str, info.get("only_if_passing_current_courses", []))) + " to be passed.")
        if info.get("must_take_together_with"):
            notes.append("Must be taken together with " + ", ".join(info["must_take_together_with"]) + ".")
        if info.get("note"):
            notes.append(info["note"])
        for n in notes:
            st.caption("ℹ️ " + n)
        secs = info["sections"]
        st.subheader("3 · اختر شعبة")
        if not secs:
            st.warning("لا توجد شعب منشورة لهذا المقرر في هذا الفصل.")
        else:
            sec_map = {int(s["section_id"]): s for s in secs}
            sec_id = st.selectbox("الشعبة", list(sec_map), key=f"sec_{sid}_{term}_{chosen_code}",
                                  format_func=lambda i: section_label(sec_map[i], held))
            if st.button("➕ إضافة إلى التسجيل", type="primary"):
                draft[chosen_code] = int(sec_id)
                st.session_state.pop(f"crs_{sid}_{term}", None)
                st.rerun()

    # ---------------------------------------------------------------- the draft + live validation
    st.subheader("4 · Your registration")
    if not draft:
        st.caption("Nothing added yet.")
    else:
        all_sections = {int(s["section_id"]): s for c in options["courses"] for s in c["sections"]}
        for code in sorted(draft):
            c1, c2, c3, c4 = st.columns([3, 5, 1, 1])
            c1.markdown(f"**{code}**  \n{by_code.get(code, {}).get('name', '')}")
            s = all_sections.get(draft[code])
            c2.write(section_label(s, held) if s else f"section {draft[code]}")
            c3.write(f"{by_code.get(code, {}).get('credit_hours', '?')}h")
            if c4.button("✖", key=f"drop_{sid}_{term}_{code}", help=f"Remove {code} from the list"):
                draft.pop(code)
                st.rerun()

    val = registration.validate_registration(sid, term, draft) if draft else None
    if val:
        m1, m2, m3 = st.columns(3)
        m1.metric("Credit hours", f"{val['total_hours']} / {limit['max_hours']}")
        m2.metric("Courses", val["course_count"] if not limit.get("max_courses") else f"{val['course_count']} / {limit['max_courses']}")
        m3.metric("Minimum load", limit["min_hours"])
        for e in val["errors"]:
            st.error(e["message"])
        for w in val["warnings"]:
            st.warning(w)
        error_codes = {e["code"] for e in val["errors"]}
        if "TIME_CONFLICT" in error_codes and st.button("🛠️ Find conflict-free sections for these courses", key=f"repair_sections_{sid}_{term}"):
            repair = schedule.build_schedule(sid, term, list(draft))
            if repair.get("success"):
                draft.clear()
                draft.update({x["course_code"]: int(x["section_id"]) for x in repair["assigned_sections"]})
                st.session_state[dkey] = draft
                flash("success", "Replaced the section choices with a conflict-free, seat-available combination. Review it before saving.")
                st.rerun()
            else:
                st.warning(repair.get("error") or "No conflict-free section combination was found for these courses.")
        if "MAX_HOURS" in error_codes or "MIN_HOURS" in error_codes:
            st.caption("A credit-load exception under Art. 15-ج must be requested in Advisor chat and approved by the authorized reviewer. "
                       "Being close to graduation does not automatically waive the minimum load.")
        if "MIN_PROGRAM_COURSES" in error_codes:
            st.caption("Add enough eligible program courses to meet the minimum program-course count; a load exception does not waive this separate rule.")
        if val["valid"]:
            st.success("All bylaw checks pass.")
            with st.expander("Weekly timetable"):
                st.dataframe(timetable_df(val["courses"]), hide_index=True, use_container_width=True)

    save_label = "💾 Save changes" if editing else "💾 Save registration"
    b1, b2, _ = st.columns([1, 1, 3])
    if b1.button(save_label, type="primary", disabled=not (val and val["valid"])):
        res = (registration.update_registration if editing else registration.create_registration)(sid, term, dict(draft))
        if res["ok"]:
            st.session_state.pop(dkey, None)
            st.session_state[ekey] = False
            flash("success", f"Registration {'updated' if editing else 'saved'} for {term}: {res['total_hours']} credit hours.")
        else:
            flash("error", " ".join(e["message"] for e in res["errors"]))
        st.rerun()
    if editing and b2.button("Cancel editing"):
        st.session_state[ekey] = False
        st.session_state.pop(dkey, None)
        st.rerun()
    if draft and not editing and b2.button("Clear list"):
        st.session_state.pop(dkey, None)
        st.rerun()

    if options["blocked"]:
        with st.expander(f"Courses you cannot take in {term} ({len(options['blocked'])}) and why"):
            st.dataframe(pd.DataFrame([{"Course": c["code"], "Name": c["name"], "Why not": "; ".join(c.get("blocked_because", []))}
                                       for c in options["blocked"]]), hide_index=True, use_container_width=True)
    st.caption("Section times and seat counts are synthetic demo data, not an official timetable.")


# ---------------------------------------------------------------------------------------------
# page: my requests
# ---------------------------------------------------------------------------------------------
STATUS_ICON = {"DRAFT": "📝", "PENDING": "⏳", "APPROVED": "✅", "REJECTED": "❌", "CANCELLED": "⚪"}


def page_requests(sid: int) -> None:
    st.header("📨 طلبات الاستثناء والموافقة")
    show_flash()
    st.caption("Create requests in the Advisor chat. A request is only sent to the reviewer after you confirm the draft. "
               "An approved request never skips the final registration checks.")
    reqs = X.get_status(sid)["requests"]
    if not reqs:
        st.info("You have no requests yet.")
        return
    for r in reqs:
        with st.expander(f"{STATUS_ICON.get(r['status'], '')} {r['request_no']} · {r['title']} · {r['status']}"):
            st.write(f"**Term:** {r['term']}  \n**Courses:** {', '.join(r['course_codes']) or '—'}  \n"
                     f"**Bylaw reference:** {r['bylaw_ref']}  \n**Goes to:** {r['approver'] or '—'}")
            st.write(f"**Your justification:** {r['justification']}")
            if r["params"]:
                st.write("**Details:** " + ", ".join(f"{k}: {v}" for k, v in r["params"].items()))
            if r["submitted_at"]:
                st.write(f"**Submitted:** {r['submitted_at'][:16]}")
            if r["decided_by"]:
                st.write(f"**Decision by {r['decided_by']}:** {r['status']} ({(r['decided_at'] or '')[:16]})"
                         + (f" — {r['decision_note']}" if r["decision_note"] else ""))
            if r["status"] == "APPROVED":
                st.info("Approved. If it is a credit-load exception, use it on the Registration page; every other rule still applies.")
            if r["status"] in ("DRAFT", "PENDING") and st.button("Cancel this request", key=f"cx_{r['request_no']}"):
                out = X.cancel_request(sid, r["request_no"])
                flash("success" if out["ok"] else "error", f"{r['request_no']} cancelled." if out["ok"] else out["error"])
                st.rerun()


# ---------------------------------------------------------------------------------------------
# page: advisor desk (demo human authority)
# ---------------------------------------------------------------------------------------------
def page_desk() -> None:
    st.header("🧑‍💼 لوحة المرشد الأكاديمي (تجريبية)")
    st.warning("This page stands in for the human advisor / College Council that decides requests. "
               "Only an authenticated admin account can open it, and the chat agents cannot approve anything.")
    show_flash()
    approver = st.text_input("Reviewer account", value="advisor_admin", help="Must be a user with role 'admin' in the database.")
    pending = X.pending_requests()
    if not pending:
        st.info("No pending requests.")
    for r in pending:
        with st.container(border=True):
            st.markdown(f"**{r['request_no']}** · {r['title']} · {r['student_number']} {r['full_name']}")
            st.write(f"Term {r['term']} · courses: {', '.join(r['course_codes']) or '—'} · goes to: {r['approver_role']}")
            st.write(f"Justification: {r['justification']}")
            if r["params"]:
                st.caption(str(r["params"]))
            note = st.text_input("Decision note (optional)", key=f"note_{r['request_no']}")
            c1, c2, _ = st.columns([1, 1, 4])
            for col, decision, label in ((c1, "APPROVED", "Approve"), (c2, "REJECTED", "Reject")):
                if col.button(label, key=f"{decision}_{r['request_no']}"):
                    try:
                        out = X.decide_request(r["request_no"], decision, approver, note or None)
                        flash("success" if out["ok"] else "error", f"{r['request_no']} {decision.lower()}." if out["ok"] else out["error"])
                    except PermissionError:
                        LOGGER.exception("Advisor desk permission check failed for request %s", r["request_no"])
                        flash("error", "This reviewer account is not authorized to decide the request.")
                    st.rerun()
    with st.expander("Recent audit log"):
        rows = db.fetch_all("SELECT created_at, action, details FROM audit_logs ORDER BY id DESC LIMIT 15")
        st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True) if rows else st.caption("Empty.")


# ---------------------------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------------------------
def main() -> None:
    problem = check_database()
    if problem:
        st.title("🎓 Academic Advisor")
        st.error(problem)
        st.stop()

    user = st.session_state.get("auth_user")
    if not user:
        login_screen()
        st.stop()

    if user["role"] != "student" or user["student_id"] is None:
        with st.sidebar:
            st.title("🎓 المرشد الأكاديمي")
            st.success(f"تم تسجيل الدخول باسم {user['username']}")
            if st.button("تسجيل الخروج", use_container_width=True):
                st.session_state.clear()
                st.rerun()
            page = st.radio("الصفحة", ["🧑‍💼 لوحة المرشد (تجريبية)"], label_visibility="collapsed")
        page_desk()
        return

    sid = int(user["student_id"])
    label = f"{user['student_number']} — {user['full_name']}"
    with st.sidebar:
        st.title("🎓 المرشد الأكاديمي")
        st.success(f"Signed in as\n\n**{label}**")
        if st.button("تسجيل الخروج", use_container_width=True):
            st.session_state.clear()
            st.rerun()
        prof = get_student_profile_cached(sid)
        if "error" not in prof:
            c1, c2 = st.columns(2)
            c1.metric("CGPA", prof["cumulative_gpa"] if prof["cumulative_gpa"] is not None else "—")
            c2.metric("Earned h", prof["earned_hours"])
            st.caption(f"{prof['program']['code']} · {prof['level_name']} · next term {prof['next_term']}")
        page = st.radio("الصفحة", ["💬 المحادثة", "📝 التسجيل", "📨 طلباتي"], label_visibility="collapsed")
        st.divider()

    if page.startswith("💬"):
        page_chat(sid, label)
    elif page.startswith("📝"):
        page_registration(sid)
    elif page.startswith("📨"):
        page_requests(sid)
    else:
        page_requests(sid)


main()
