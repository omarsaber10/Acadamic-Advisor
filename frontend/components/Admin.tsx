"use client";
import { useEffect, useState } from "react";
import { Activity, ShieldCheck } from "lucide-react";
import { api, MonitoringStatus, PendingRequest } from "../lib/api";
import { Card, Empty } from "./Shell";

export function AdminDesk({ token, notify }: { token: string; notify: (k: "ok" | "error", t: string) => void }) {
  const [pending, setPending] = useState<PendingRequest[] | null>(null);
  const [notes, setNotes] = useState<Record<string, string>>({});
  const load = () => api.pending(token).then((r) => setPending(r.requests)).catch((e) => notify("error", e.message));
  useEffect(() => { load(); }, []); // eslint-disable-line react-hooks/exhaustive-deps

  async function decide(no: string, decision: "APPROVED" | "REJECTED") {
    try { await api.decide(token, no, decision, notes[no] || ""); notify("ok", `${no}: ${decision === "APPROVED" ? "تمت الموافقة" : "تم الرفض"}.`); load(); }
    catch (e) { notify("error", e instanceof Error ? e.message : "تعذر تسجيل القرار"); }
  }
  return (
    <Card title="طلبات بانتظار القرار" icon={<ShieldCheck size={19} />}>
      <p className="muted">هذه الصفحة تمثل المرشد/مجلس الكلية. وكلاء المحادثة لا يمكنهم الموافقة على أي طلب.</p>
      {pending === null ? <p className="muted">جاري التحميل...</p> : pending.length === 0 ? <Empty>لا توجد طلبات معلقة.</Empty> : pending.map((r) => (
        <div className="request open" key={r.request_no}>
          <div><b>{r.request_no}</b> · {r.title} · {r.student_number} {r.full_name}</div>
          <div className="muted">الفصل {r.term} · المقررات: {r.course_codes.join("، ") || "—"} · الجهة: {r.approver_role}</div>
          <div>السبب: {r.justification}</div>
          <input placeholder="ملاحظة القرار (اختياري)" value={notes[r.request_no] || ""} onChange={(e) => setNotes({ ...notes, [r.request_no]: e.target.value })} />
          <div className="button-row"><button className="primary" onClick={() => decide(r.request_no, "APPROVED")}>موافقة</button><button className="danger" onClick={() => decide(r.request_no, "REJECTED")}>رفض</button></div>
        </div>
      ))}
    </Card>
  );
}

export function MonitoringPanel({ token, notify }: { token: string; notify: (k: "ok" | "error", t: string) => void }) {
  const [st, setSt] = useState<MonitoringStatus | null>(null);
  const load = () => api.monitoringStatus(token).then(setSt).catch((e) => notify("error", e.message));
  useEffect(() => { load(); const t = setInterval(load, 15000); return () => clearInterval(t); }, []); // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <Card title="مراقبة n8n" icon={<Activity size={19} />} actions={<button className="ghost" onClick={load}>تحديث</button>}>
      {!st ? <p className="muted">جاري التحميل...</p> : (
        <>
          <div className={st.scheduler_healthy ? "success-box" : "auth-error"}>
            {st.scheduler_healthy ? `✅ n8n شغال: آخر فحص منذ ${st.seconds_since_last_poll} ثانية (${st.polls_last_hour} فحص في آخر ساعة)` :
              `❌ لا يوجد فحص حديث من n8n${st.seconds_since_last_poll != null ? ` (آخر فحص منذ ${st.seconds_since_last_poll} ثانية)` : ""}. ${st.hint || ""}`}
          </div>
          <div className="metrics">{Object.entries(st.watches_by_status).map(([k, v]) => <span key={k}>{k}: <b>{v}</b></span>)}</div>
          {st.recent_notifications.length === 0 ? <Empty>لا توجد إشعارات بعد.</Empty> : (
            <table className="table"><thead><tr><th>#</th><th>الوقت</th><th>الطالب</th><th>القناة</th><th>إلى</th><th>الحالة</th></tr></thead>
              <tbody>{st.recent_notifications.map((n) => <tr key={n.id}><td>{n.id}</td><td>{n.created_at.slice(0, 19).replace("T", " ")}</td><td>{n.student_number}</td><td>{n.channel}</td><td>{n.recipient}</td>
                <td className={n.status === "SENT" ? "ok-text" : "err-text"}>{n.status}{n.error ? `: ${n.error}` : ""}</td></tr>)}</tbody></table>
          )}
        </>
      )}
    </Card>
  );
}
