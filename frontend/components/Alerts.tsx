"use client";
import { useEffect, useState } from "react";
import { Bell, Mail, Send } from "lucide-react";
import { api, Profile, SeatAlert, NotificationLog, termLabelAr } from "../lib/api";
import { Card, Empty } from "./Shell";

const STATUS_AR: Record<string, string> = { ACTIVE: "نشط", CANCELLED: "ملغي", EXPIRED: "منتهي" };

export function AlertsView({ token, profile, notify, refreshKey }: { token: string; profile: Profile; notify: (k: "ok" | "error", t: string) => void; refreshKey: number }) {
  const [alerts, setAlerts] = useState<SeatAlert[]>([]);
  const [log, setLog] = useState<NotificationLog[]>([]);
  const [courses, setCourses] = useState<{ code: string; name: string; seats: number }[]>([]);
  const [term, setTerm] = useState(profile.registration_terms[0]?.code || "");
  const [course, setCourse] = useState("");
  const [channel, setChannel] = useState<SeatAlert["channel"]>("EMAIL");
  const [tgLink, setTgLink] = useState<{ token: string; link_url?: string } | null>(null);

  const load = () => {
    api.alerts(token).then((r) => setAlerts(r.requests)).catch((e) => notify("error", e.message));
    api.notifications(token).then((r) => setLog(r.notifications)).catch(() => undefined);
  };
  useEffect(() => { load(); }, [refreshKey]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (!term) return;
    api.options(token, term).then((o) => setCourses(o.courses.map((c) => ({
      code: c.code, name: c.name, seats: c.sections.reduce((m, s) => Math.max(m, s.status === "OPEN" ? s.seats_available : 0), 0),
    })))).catch((e) => notify("error", e.message));
  }, [term, token]); // eslint-disable-line react-hooks/exhaustive-deps

  async function create() {
    try {
      const out = await api.createAlert(token, course, term, channel);
      notify("ok", out.open_seats_now > 0
        ? `تم تفعيل التنبيه لـ ${out.course_code}. ملحوظة: في ${out.open_seats_now} مقعد متاح دلوقتي، هيوصلك تنبيه في أول دورة فحص لو المقرر مناسب لجدولك.`
        : `تم تفعيل التنبيه لـ ${out.course_code}. هيوصلك ${channel === "EMAIL" ? "إيميل" : channel === "TELEGRAM" ? "رسالة Telegram" : "إيميل ورسالة Telegram"} أول ما يتفتح مكان مناسب.`);
      setCourse(""); load();
    } catch (e) { notify("error", e instanceof Error ? e.message : "تعذر إنشاء التنبيه"); }
  }
  async function cancel(id: number) {
    try { await api.cancelAlert(token, id); load(); } catch (e) { notify("error", e instanceof Error ? e.message : "تعذر الإلغاء"); }
  }
  async function linkTelegram() {
    try { setTgLink(await api.telegramLink(token)); } catch (e) { notify("error", e instanceof Error ? e.message : "تعذر إنشاء رابط Telegram"); }
  }

  return (
    <div className="stack">
      <Card title="تنبيهات المقاعد" icon={<Bell size={19} />}>
        <p className="muted">اختار مادة شعبها ممتلئة، وهنبعتلك أول ما يتفتح مكان <b>مناسب لجدولك الحالي وحد ساعاتك ومتطلباتك</b>. مش هيتم تسجيلك تلقائيًا. التنبيه بينتهي بعد فترة التسجيل.</p>
        <div className="contact-row">
          <span><Mail size={15} /> الإيميل: <b>{profile.email || "غير مسجل"}</b></span>
          <span><Send size={15} /> Telegram: <b>{profile.telegram_linked ? `مربوط ${profile.telegram_username ? "@" + profile.telegram_username : ""}` : "غير مربوط"}</b></span>
          {!profile.telegram_linked && <button className="ghost" onClick={linkTelegram}>ربط Telegram</button>}
        </div>
        {tgLink && <div className="info-box">{tgLink.link_url ? <a href={tgLink.link_url} target="_blank" rel="noreferrer">افتح رابط Telegram واضغط Start</a> : <>أرسل للبوت: <code>/start {tgLink.token}</code> (أضف TELEGRAM_BOT_USERNAME لعرض رابط مباشر)</>}</div>}
        <div className="picker">
          <label>الفصل<select value={term} onChange={(e) => setTerm(e.target.value)}>{profile.registration_terms.map((t) => <option key={t.code} value={t.code}>{termLabelAr(t.label)}</option>)}</select></label>
          <label>المادة<select value={course} onChange={(e) => setCourse(e.target.value)}><option value="">اختر مادة</option>
            {courses.map((c) => <option key={c.code} value={c.code}>{c.code} - {c.name} {c.seats > 0 ? `(${c.seats} متاح)` : "(ممتلئة)"}</option>)}</select></label>
          <label>القناة<select value={channel} onChange={(e) => setChannel(e.target.value as SeatAlert["channel"])}>
            <option value="EMAIL">Email</option><option value="TELEGRAM" disabled={!profile.telegram_linked}>Telegram</option><option value="BOTH" disabled={!profile.telegram_linked}>Email + Telegram</option></select></label>
        </div>
        <button className="primary" onClick={create} disabled={!course}>تفعيل التنبيه</button>
        <p className="muted small">أو اكتب في المحادثة: «بلغني لو اتفتح مكان في CCE452».</p>
        {alerts.length === 0 ? <Empty>لا توجد تنبيهات.</Empty> : (
          <table className="table"><thead><tr><th>المادة</th><th>الفصل</th><th>القناة</th><th>الحالة</th><th>آخر تنبيه</th><th>ينتهي</th><th></th></tr></thead>
            <tbody>{alerts.map((a) => (
              <tr key={a.id}><td>{a.course_code}</td><td>{a.term}</td><td>{a.channel}</td><td>{STATUS_AR[a.status]}</td>
                <td>{a.notified_at ? a.notified_at.slice(0, 16).replace("T", " ") : "—"}</td><td>{a.expires_at?.slice(0, 10) || "—"}</td>
                <td>{a.status === "ACTIVE" && <button className="ghost" onClick={() => cancel(a.id)}>إلغاء</button>}</td></tr>))}</tbody></table>
        )}
      </Card>
      <Card title="سجل الإشعارات المرسلة" icon={<Mail size={19} />}>
        {log.length === 0 ? <Empty>لم يُرسل أي إشعار بعد.</Empty> : (
          <table className="table"><thead><tr><th>الوقت</th><th>القناة</th><th>إلى</th><th>الحالة</th><th>العنوان</th></tr></thead>
            <tbody>{log.map((n) => <tr key={n.id}><td>{n.created_at.slice(0, 16).replace("T", " ")}</td><td>{n.channel}</td><td>{n.recipient}</td>
              <td className={n.status === "SENT" ? "ok-text" : "err-text"}>{n.status === "SENT" ? "تم الإرسال" : `فشل: ${n.error || ""}`}</td><td>{n.subject}</td></tr>)}</tbody></table>
        )}
      </Card>
    </div>
  );
}
