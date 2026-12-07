"use client";
import { useEffect, useState } from "react";
import { Route } from "lucide-react";
import { api, Roadmap, termLabelAr } from "../lib/api";
import { Card } from "./Shell";

export function RoadmapView({ token, notify }: { token: string; notify: (k: "ok" | "error", t: string) => void }) {
  const [target, setTarget] = useState<number | "">("");
  const [data, setData] = useState<{ main_plan: Roadmap; alternative_plan: Roadmap } | null>(null);
  const [mode, setMode] = useState<"main" | "alt">("main");
  const load = () => api.roadmap(token, target || undefined).then(setData).catch((e) => notify("error", e.message));
  useEffect(() => { load(); }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const plan = data ? (mode === "main" ? data.main_plan : data.alternative_plan) : null;
  return (
    <Card title="خطة التخرج" icon={<Route size={19} />} actions={
      <div className="inline-form">
        <input type="number" min={1} max={14} placeholder="هدفك بالترمات" value={target} onChange={(e) => setTarget(e.target.value ? Number(e.target.value) : "")} />
        <button className="secondary" onClick={load}>احسب</button>
      </div>}>
      {!plan ? <p className="muted">جاري الحساب...</p> : (
        <>
          <div className="tabs">
            <button className={mode === "main" ? "active" : ""} onClick={() => setMode("main")}>أسرع مسار (مع الصيفي)</button>
            <button className={mode === "alt" ? "active" : ""} onClick={() => setMode("alt")}>بدون مواد صيفية</button>
          </div>
          <div className="metrics">
            <span>المتبقي بعد الترم الحالي: <b>{plan.remaining_hours_after_current_term} ساعة</b></span>
            <span>عدد الترمات: <b>{plan.terms_needed}</b></span>
            <span>التخرج المتوقع: <b>{plan.graduation_term_label ? termLabelAr(plan.graduation_term_label) : "—"}</b></span>
            {plan.meets_target !== undefined && <span className={plan.meets_target ? "ok-text" : "err-text"}>{plan.meets_target ? "✅ هدفك ممكن" : "❌ هدفك غير ممكن بالقيود الحالية"}</span>}
          </div>
          <div className="roadmap">
            {plan.terms.filter((t) => t.courses.length).map((t) => (
              <div className="roadmap-term" key={t.term}>
                <h4>{termLabelAr(t.term_label)} <small>{t.credit_hours} ساعة {t.below_minimum_load ? "⚠️ أقل من الحد الأدنى" : ""}</small></h4>
                {t.courses.map((c) => <div key={c.code} className={`roadmap-course ${c.critical ? "critical" : ""}`}><b>{c.code}</b> {c.name} <small>({c.credit_hours})</small></div>)}
              </div>
            ))}
          </div>
          {plan.critical_courses.length > 0 && <p className="muted">🔴 مواد حرجة (تأجيلها يؤخر التخرج): {plan.critical_courses.slice(0, 10).join("، ")}</p>}
          <p className="muted small">تقديرية: نفترض النجاح في كل المواد وطرحها في مواسمها المعتادة. جداول الفصول المستقبلية الرسمية غير متاحة.</p>
        </>
      )}
    </Card>
  );
}
