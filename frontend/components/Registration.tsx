"use client";
import { useEffect, useMemo, useState } from "react";
import { CalendarDays, Pencil, Trash2, Wand2, Wrench, Plus, X } from "lucide-react";
import { api, fmtMeetings, OptionCourse, Profile, RegistrationOptions, Section, termLabelAr, Validation, DAY_AR, DAY_ORDER, RegisteredCourse } from "../lib/api";
import { Card, Empty } from "./Shell";

type Notify = (kind: "ok" | "error", text: string) => void;

export function RegistrationView({ token, profile, notify }: { token: string; profile: Profile; notify: Notify }) {
  const termsList = profile.registration_terms;
  const [term, setTerm] = useState(termsList[0]?.code || "");
  const [options, setOptions] = useState<RegistrationOptions | null>(null);
  const [loading, setLoading] = useState(false);
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState<Record<string, number>>({});
  const [validation, setValidation] = useState<Validation | null>(null);
  const [saving, setSaving] = useState(false);
  const [group, setGroup] = useState("");
  const [pick, setPick] = useState("");
  const [pickSection, setPickSection] = useState<number | null>(null);

  async function load() {
    if (!term) return;
    setLoading(true);
    try {
      const data = await api.options(token, term);
      setOptions(data); setEditing(false); setDraft({}); setValidation(null);
    } catch (e) { notify("error", e instanceof Error ? e.message : "تعذر تحميل التسجيل"); }
    finally { setLoading(false); }
  }
  useEffect(() => { load(); }, [term]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (!Object.keys(draft).length) { setValidation(null); return; }
    const timer = setTimeout(() => {
      api.validate(token, term, draft).then(setValidation).catch((e) => notify("error", e.message));
    }, 250);
    return () => clearTimeout(timer);
  }, [draft, term, token]); // eslint-disable-line react-hooks/exhaustive-deps

  const byCode = useMemo(() => Object.fromEntries((options?.courses || []).map((c) => [c.code, c])), [options]);
  const allSections = useMemo(() => {
    const map: Record<number, Section> = {};
    (options?.courses || []).forEach((c) => c.sections.forEach((s) => { map[s.section_id] = s; }));
    return map;
  }, [options]);
  const current = options?.current_registration || null;
  const held = new Set((current?.courses || []).map((c) => c.section_id));
  const available = (options?.courses || []).filter((c) => !(c.code in draft));
  const groups = Array.from(new Set(available.flatMap((c) => c.requirement_groups))).sort();
  const pool = available.filter((c) => !group || c.requirement_groups.includes(group));
  const picked: OptionCourse | undefined = byCode[pick];

  function startEdit() {
    setDraft(Object.fromEntries((current?.courses || []).map((c) => [c.code, c.section_id])));
    setEditing(true);
  }
  function addCourse() {
    if (!picked || pickSection == null) return;
    setDraft((d) => ({ ...d, [picked.code]: pickSection })); setPick(""); setPickSection(null);
  }
  async function recommend() {
    try {
      const result = await api.recommend(token, term);
      setDraft(result.sections);
      notify("ok", "تم تحميل جدول مقترح بدون تعارضات كمسودة. راجعه ثم احفظ." + (result.excluded_for_timetable.length ? ` (استُبعد بسبب تعارض الجدول: ${result.excluded_for_timetable.join("، ")})` : ""));
    } catch (e) { notify("error", e instanceof Error ? e.message : "تعذر بناء الجدول"); }
  }
  async function repair() {
    try {
      const result = await api.repair(token, term, draft);
      setDraft(result.sections); notify("ok", "تم استبدال الشعب بتركيبة بدون تعارض ومقاعد متاحة. راجعها قبل الحفظ.");
    } catch (e) { notify("error", e instanceof Error ? e.message : "لا توجد تركيبة بدون تعارض"); }
  }
  async function save() {
    setSaving(true);
    try {
      const result = await api.saveRegistration(token, term, draft, Boolean(current));
      notify("ok", `تم ${current ? "تعديل" : "حفظ"} التسجيل: ${result.total_hours} ساعة معتمدة بعد تطبيق كل قواعد اللائحة.`);
      await load();
    } catch (e) { notify("error", e instanceof Error ? e.message : "تعذر حفظ التسجيل"); }
    finally { setSaving(false); }
  }
  async function remove() {
    if (!window.confirm("هل تريد حذف تسجيلك لهذا الفصل بالكامل وتحرير المقاعد؟")) return;
    try { await api.removeRegistration(token, term); notify("ok", "تم حذف التسجيل."); await load(); }
    catch (e) { notify("error", e instanceof Error ? e.message : "تعذر الحذف"); }
  }

  const limit = options?.credit_limit;
  const errorCodes = new Set((validation?.errors || []).map((e) => e.code));
  const showBuilder = !current || editing;

  return (
    <div className="stack">
      <Card title="التسجيل في المقررات" icon={<Pencil size={19} />} actions={
        <select value={term} onChange={(e) => setTerm(e.target.value)}>
          {termsList.map((t) => <option key={t.code} value={t.code}>{termLabelAr(t.label)} ({t.code})</option>)}
        </select>}>
        {loading && <p className="muted">جاري تحميل المقررات...</p>}
        {limit && <p className="muted">حدك في هذا الفصل: <b>{limit.min_hours}–{limit.max_hours} ساعة</b>{limit.max_courses ? `، بحد أقصى ${limit.max_courses} مقررات` : ""}{limit.min_program_courses ? `، وعلى الأقل ${limit.min_program_courses} مقررات تخصص` : ""} (أساس المعدل: {limit.gpa_basis}).</p>}

        {current && !editing && (
          <>
            <div className="success-box">لديك تسجيل في هذا الفصل بإجمالي <b>{current.total_hours}</b> ساعة. يسمح النظام بتسجيل واحد لكل فصل.</div>
            <CourseTable courses={current.courses} />
            <Timetable courses={current.courses} />
            <div className="button-row">
              <button className="primary" onClick={startEdit}><Pencil size={16} /> تعديل التسجيل</button>
              <button className="danger" onClick={remove}><Trash2 size={16} /> حذف التسجيل</button>
            </div>
          </>
        )}

        {showBuilder && options && (
          <>
            <div className="info-box">{editing ? "أنت تعدّل تسجيلك. غيّر القائمة ثم احفظ التعديلات." : "لا يوجد تسجيل في هذا الفصل بعد. ابنِ قائمتك ثم احفظ."}</div>
            {!editing && !Object.keys(draft).length && <button className="secondary" onClick={recommend}><Wand2 size={16} /> اقترح لي جدول كامل بدون تعارضات</button>}
            <div className="picker">
              <label>مجموعة المتطلبات<select value={group} onChange={(e) => { setGroup(e.target.value); setPick(""); }}>
                <option value="">كل المجموعات</option>{groups.map((g) => <option key={g} value={g}>{g}</option>)}</select></label>
              <label>المقرر<select value={pick} onChange={(e) => { setPick(e.target.value); setPickSection(null); }}>
                <option value="">اختر مقررًا</option>
                {pool.map((c) => <option key={c.code} value={c.code}>{c.code} — {c.name} ({c.credit_hours} س){c.conditional ? " · مشروط" : ""}{c.is_retake ? " · إعادة" : ""}</option>)}
              </select></label>
            </div>
            {picked && (
              <div className="section-picker">
                {picked.conditional && <p className="muted">مشروط باجتياز: {(picked.only_if_passing_current_courses || []).join("، ")}</p>}
                {picked.must_take_together_with?.length ? <p className="muted">يُدرس مع: {picked.must_take_together_with.join("، ")}</p> : null}
                {!picked.sections.length && <p className="warn">لا توجد شعب منشورة لهذا المقرر.</p>}
                {picked.sections.map((s) => (
                  <label key={s.section_id} className={`section-option ${s.seats_available <= 0 && !held.has(s.section_id) ? "full" : ""}`}>
                    <input type="radio" name="pick-section" checked={pickSection === s.section_id} onChange={() => setPickSection(s.section_id)} />
                    <b>{s.section_code}</b> · {fmtMeetings(s.meeting_times)} · المتاح {Math.max(0, s.seats_available)}/{s.capacity}
                    {held.has(s.section_id) ? " (شعبتك الحالية)" : s.status !== "OPEN" ? ` — ${s.status}` : s.seats_available <= 0 ? " — ممتلئة" : ""}
                  </label>
                ))}
                <button className="primary" disabled={pickSection == null} onClick={addCourse}><Plus size={16} /> إضافة إلى التسجيل</button>
              </div>
            )}

            <h3 className="sub">قائمتك</h3>
            {!Object.keys(draft).length ? <Empty>لم تضف أي مقرر بعد.</Empty> : (
              <div className="draft-list">
                {Object.keys(draft).sort().map((code) => {
                  const s = allSections[draft[code]];
                  return (
                    <div className="course-row" key={code}>
                      <div className="course-main"><b>{code}</b><span>{byCode[code]?.name}</span><small>{s ? `${s.section_code} · ${fmtMeetings(s.meeting_times)}` : `شعبة ${draft[code]}`}</small></div>
                      <div className="course-action"><small>{byCode[code]?.credit_hours ?? "?"} س</small>
                        <button className="icon-only" title="إزالة" onClick={() => setDraft((d) => { const n = { ...d }; delete n[code]; return n; })}><X size={16} /></button></div>
                    </div>
                  );
                })}
              </div>
            )}

            {validation && (
              <div className="validation">
                <div className="metrics">
                  <span>الساعات: <b>{validation.total_hours} / {limit?.max_hours}</b></span>
                  <span>المقررات: <b>{validation.course_count}{limit?.max_courses ? ` / ${limit.max_courses}` : ""}</b></span>
                  <span>الحد الأدنى: <b>{limit?.min_hours}</b></span>
                </div>
                {validation.errors.map((e, i) => <div key={i} className="auth-error">{e.message}</div>)}
                {validation.warnings.map((w, i) => <div key={i} className="warn">{w}</div>)}
                {errorCodes.has("TIME_CONFLICT") && <button className="secondary" onClick={repair}><Wrench size={16} /> ابحث عن شعب بدون تعارض لنفس المواد</button>}
                {(errorCodes.has("MAX_HOURS") || errorCodes.has("MIN_HOURS")) && <p className="muted">تجاوز حد الساعات يحتاج طلب استثناء (مادة 15-ج) من المحادثة وموافقة المرشد/المجلس.</p>}
                {validation.valid && <div className="success-box">كل فحوصات اللائحة ناجحة ✅</div>}
                {validation.valid && <Timetable courses={validation.courses} />}
              </div>
            )}

            <div className="button-row">
              <button className="primary" disabled={!validation?.valid || saving} onClick={save}><CalendarDays size={16} /> {saving ? "جاري الحفظ..." : editing ? "حفظ التعديلات" : "حفظ التسجيل"}</button>
              {editing && <button className="ghost" onClick={() => { setEditing(false); setDraft({}); }}>إلغاء التعديل</button>}
              {!editing && Object.keys(draft).length > 0 && <button className="ghost" onClick={() => setDraft({})}>مسح القائمة</button>}
            </div>
          </>
        )}
      </Card>

      {options && options.blocked.length > 0 && (
        <Card title={`مقررات لا يمكنك تسجيلها (${options.blocked.length}) ولماذا`}>
          <details><summary>عرض القائمة</summary>
            <table className="table"><thead><tr><th>المقرر</th><th>الاسم</th><th>السبب</th></tr></thead>
              <tbody>{options.blocked.map((b) => <tr key={b.code}><td>{b.code}</td><td>{b.name}</td><td>{(b.blocked_because || []).join("؛ ")}</td></tr>)}</tbody></table>
          </details>
        </Card>
      )}
      <p className="muted small">مواعيد الشعب وأعداد المقاعد بيانات تجريبية وليست جدولًا رسميًا.</p>
    </div>
  );
}

function CourseTable({ courses }: { courses: RegisteredCourse[] }) {
  return (
    <table className="table"><thead><tr><th>المقرر</th><th>الاسم</th><th>الشعبة</th><th>الساعات</th><th>المواعيد</th></tr></thead>
      <tbody>{courses.map((c) => <tr key={c.code}><td>{c.code}</td><td>{c.name}</td><td>{c.section_code}</td><td>{c.credit_hours}</td><td>{fmtMeetings(c.meeting_times)}{c.conditional ? " (مشروط)" : ""}</td></tr>)}</tbody></table>
  );
}

function Timetable({ courses }: { courses: RegisteredCourse[] }) {
  const rows = courses.flatMap((c) => c.meeting_times.map((m) => ({ ...m, code: c.code, section: c.section_code })))
    .sort((a, b) => DAY_ORDER.indexOf(a.day) - DAY_ORDER.indexOf(b.day) || a.start.localeCompare(b.start));
  if (!rows.length) return null;
  return (
    <details open><summary>الجدول الأسبوعي</summary>
      <table className="table"><thead><tr><th>اليوم</th><th>من</th><th>إلى</th><th>المقرر</th><th>الشعبة</th></tr></thead>
        <tbody>{rows.map((r, i) => <tr key={i}><td>{DAY_AR[r.day] || r.day}</td><td>{r.start}</td><td>{r.end}</td><td>{r.code}</td><td>{r.section}</td></tr>)}</tbody></table>
    </details>
  );
}
