"use client";
import { useEffect, useState } from "react";
import { ShieldCheck } from "lucide-react";
import { api, ExceptionRequest } from "../lib/api";
import { Card, Empty } from "./Shell";

const ICON: Record<string, string> = { DRAFT: "📝", PENDING: "⏳", APPROVED: "✅", REJECTED: "❌", CANCELLED: "⚪" };
const STATUS_AR: Record<string, string> = { DRAFT: "مسودة", PENDING: "قيد المراجعة", APPROVED: "مقبول", REJECTED: "مرفوض", CANCELLED: "ملغي" };

export function RequestsView({ token, notify, refreshKey, onAsk }: { token: string; notify: (k: "ok" | "error", t: string) => void; refreshKey: number; onAsk: (q: string) => void }) {
  const [items, setItems] = useState<ExceptionRequest[] | null>(null);
  const load = () => api.exceptions(token).then((r) => setItems(r.requests)).catch((e) => notify("error", e.message));
  useEffect(() => { load(); }, [refreshKey]); // eslint-disable-line react-hooks/exhaustive-deps

  async function cancel(no: string) {
    try { await api.cancelException(token, no); notify("ok", `تم إلغاء الطلب ${no}.`); load(); }
    catch (e) { notify("error", e instanceof Error ? e.message : "تعذر الإلغاء"); }
  }
  return (
    <Card title="طلبات الاستثناء والموافقة" icon={<ShieldCheck size={19} />}>
      <p className="muted">تُنشأ الطلبات من المحادثة، ولا تُرسل للمراجع إلا بعد تأكيدك للمسودة. الموافقة لا تتجاوز فحوصات التسجيل النهائية.</p>
      <button className="secondary" onClick={() => onAsk("عاوز أقدم طلب استثناء")}>بدء طلب جديد في المحادثة</button>
      {items === null ? <p className="muted">جاري التحميل...</p> : items.length === 0 ? <Empty>ليس لديك طلبات بعد.</Empty> : items.map((r) => (
        <details key={r.request_no} className="request">
          <summary>{ICON[r.status]} <b>{r.request_no}</b> · {r.title} · {STATUS_AR[r.status] || r.status}</summary>
          <div className="request-body">
            <div><b>الفصل:</b> {r.term} · <b>المقررات:</b> {r.course_codes.join("، ") || "—"}</div>
            <div><b>مرجع اللائحة:</b> {r.bylaw_ref} · <b>جهة الاعتماد:</b> {r.approver || "—"}</div>
            <div><b>سببك:</b> {r.justification}</div>
            {r.submitted_at && <div><b>أُرسل:</b> {r.submitted_at.slice(0, 16).replace("T", " ")}</div>}
            {r.decided_by && <div><b>القرار من {r.decided_by}:</b> {STATUS_AR[r.status]} {r.decision_note ? `— ${r.decision_note}` : ""}</div>}
            {r.status === "APPROVED" && <div className="info-box">مقبول. لو كان استثناء ساعات استخدمه في صفحة التسجيل؛ باقي القواعد ما زالت مطبقة.</div>}
            {(r.status === "DRAFT" || r.status === "PENDING") && <button className="danger" onClick={() => cancel(r.request_no)}>إلغاء الطلب</button>}
          </div>
        </details>
      ))}
    </Card>
  );
}
