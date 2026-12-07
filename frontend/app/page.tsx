"use client";

import { useCallback, useEffect, useState } from "react";
import { Activity, Bell, BookOpen, Clock3, FileText, GraduationCap, Home, MessageCircle, Route, ShieldCheck } from "lucide-react";
import { api, ApiError, AuthUser, Profile, termLabelAr } from "../lib/api";
import { Login } from "../components/Login";
import { Shell, NavItem } from "../components/Shell";
import { ChatPanel, useChat } from "../components/Chat";
import { RegistrationView } from "../components/Registration";
import { RequestsView } from "../components/Requests";
import { AlertsView } from "../components/Alerts";
import { RoadmapView } from "../components/Roadmap";
import { AdminDesk, MonitoringPanel } from "../components/Admin";

const TOKEN_KEY = "academic_advisor_token";

type Notice = { kind: "ok" | "error"; text: string } | null;

export default function Page() {
  const [token, setToken] = useState<string | null>(null);
  const [user, setUser] = useState<AuthUser | null>(null);
  const [booting, setBooting] = useState(true);

  const logout = useCallback(() => {
    window.localStorage.removeItem(TOKEN_KEY);
    setToken(null); setUser(null);
  }, []);

  useEffect(() => {
    const saved = window.localStorage.getItem(TOKEN_KEY);
    if (!saved) { setBooting(false); return; }
    api.me(saved).then((u) => { setToken(saved); setUser(u); }).catch(() => logout()).finally(() => setBooting(false));
  }, [logout]);

  if (booting) return <div className="auth-page"><div className="auth-card"><p className="auth-loading">جاري تحميل حسابك...</p></div></div>;
  if (!token || !user) {
    return <Login onSuccess={(t, u) => { window.localStorage.setItem(TOKEN_KEY, t); setToken(t); setUser(u); }} />;
  }
  return user.role === "admin"
    ? <AdminApp token={token} user={user} onLogout={logout} />
    : <StudentApp token={token} user={user} onLogout={logout} />;
}

const STUDENT_NAV: NavItem[] = [
  { key: "home", label: "الرئيسية", icon: Home },
  { key: "chat", label: "المحادثة", icon: MessageCircle },
  { key: "registration", label: "التسجيل", icon: FileText },
  { key: "roadmap", label: "خطة التخرج", icon: Route },
  { key: "requests", label: "طلبات الاستثناء", icon: ShieldCheck },
  { key: "alerts", label: "التنبيهات", icon: Bell },
];

function StudentApp({ token, user, onLogout }: { token: string; user: AuthUser; onLogout: () => void }) {
  const [active, setActive] = useState("home");
  const [profile, setProfile] = useState<Profile | null>(null);
  const [notice, setNotice] = useState<Notice>(null);
  const [refreshKey, setRefreshKey] = useState(0);
  const [error, setError] = useState("");

  const notify = useCallback((kind: "ok" | "error", text: string) => {
    if (text.includes("انتهت جلسة الدخول")) { onLogout(); return; }
    setNotice({ kind, text });
  }, [onLogout]);
  const chat = useChat(token, onLogout, () => setRefreshKey((k) => k + 1));

  const loadProfile = useCallback(() => {
    api.profile(token).then(setProfile).catch((e) => {
      if (e instanceof ApiError && e.status === 401) onLogout(); else setError(e.message);
    });
  }, [token, onLogout]);
  useEffect(() => { loadProfile(); }, [loadProfile, refreshKey]);

  if (!profile) {
    return <div className="auth-page"><div className="auth-card">{error ? <><div className="auth-error">{error}</div><button className="primary" onClick={onLogout}>رجوع</button></> : <p className="auth-loading">جاري تحميل بياناتك...</p>}</div></div>;
  }
  const program = typeof profile.program === "string" ? profile.program : profile.program?.name;
  const firstName = (profile.name || user.full_name || "").split(" ")[0];
  const pctDone = profile.total_hours_required ? Math.min(100, Math.round((100 * profile.earned_hours) / profile.total_hours_required)) : 0;

  return (
    <Shell nav={STUDENT_NAV} active={active} onNavigate={setActive} title={`أهلًا يا ${firstName}`}
      subtitle={`${profile.student_number} · ${program} · ${profile.level_name} · الفصل القادم ${termLabelAr(profile.next_term_label)}`}
      onLogout={onLogout} notice={notice} onCloseNotice={() => setNotice(null)}>
      {active === "home" && (
        <div className="page-grid">
          <section className="main-column">
            <div className="stats-grid">
              <Stat icon={<BookOpen size={20} />} label="المعدل التراكمي" value={profile.cumulative_gpa != null ? profile.cumulative_gpa.toFixed(2) : "—"} suffix="من 4.00" tone="navy" pct={profile.cumulative_gpa ? (profile.cumulative_gpa / 4) * 100 : 0} />
              <Stat icon={<GraduationCap size={20} />} label="الساعات المكتسبة" value={String(profile.earned_hours)} suffix={`من ${profile.total_hours_required}`} tone="teal" pct={pctDone} />
              <Stat icon={<Clock3 size={20} />} label="الساعات المتبقية" value={String(profile.remaining_hours)} suffix="ساعة" tone="gold" pct={100 - pctDone} />
            </div>
            {profile.academic_warning && <div className="auth-error">تنبيه: سجلك يشير إلى إنذار أكاديمي (المعدل التراكمي أقل من 2.00).</div>}
            <ChatPanel chat={chat} name={firstName} compact />
          </section>
          <aside className="right-column">
            <section className="card">
              <div className="card-heading"><div className="heading-icon gold"><FileText size={19} /></div><div><h2>اختصارات</h2></div></div>
              <div className="shortcut-list">
                <button onClick={() => setActive("registration")}>📝 التسجيل لفصل {termLabelAr(profile.registration_terms[0]?.label || "")}</button>
                <button onClick={() => setActive("roadmap")}>🗺️ خطة التخرج</button>
                <button onClick={() => setActive("alerts")}>🔔 تنبيهات المقاعد</button>
                <button onClick={() => setActive("requests")}>📨 طلبات الاستثناء</button>
              </div>
              {profile.next_term_credit_limit && <p className="muted">حد الساعات للفصل القادم: {profile.next_term_credit_limit.min_hours}–{profile.next_term_credit_limit.max_hours} ساعة.</p>}
              <p className="muted small">الإيميل المسجل للتنبيهات: {profile.email || "غير موجود"}</p>
            </section>
          </aside>
        </div>
      )}
      {active === "chat" && <ChatPanel chat={chat} name={firstName} />}
      {active === "registration" && <RegistrationView token={token} profile={profile} notify={notify} />}
      {active === "roadmap" && <RoadmapView token={token} notify={notify} />}
      {active === "requests" && <RequestsView token={token} notify={notify} refreshKey={refreshKey} onAsk={(q) => { setActive("chat"); chat.ask(q); }} />}
      {active === "alerts" && <AlertsView token={token} profile={profile} notify={notify} refreshKey={refreshKey} />}
    </Shell>
  );
}

const ADMIN_NAV: NavItem[] = [
  { key: "desk", label: "لوحة المرشد", icon: ShieldCheck },
  { key: "monitoring", label: "مراقبة n8n", icon: Activity },
];

function AdminApp({ token, user, onLogout }: { token: string; user: AuthUser; onLogout: () => void }) {
  const [active, setActive] = useState("desk");
  const [notice, setNotice] = useState<Notice>(null);
  const notify = (kind: "ok" | "error", text: string) => {
    if (text.includes("انتهت جلسة الدخول")) { onLogout(); return; }
    setNotice({ kind, text });
  };
  return (
    <Shell nav={ADMIN_NAV} active={active} onNavigate={setActive} title={`المرشد الأكاديمي: ${user.username}`} subtitle="لوحة القرارات البشرية"
      onLogout={onLogout} notice={notice} onCloseNotice={() => setNotice(null)}>
      {active === "desk" && <AdminDesk token={token} notify={notify} />}
      {active === "monitoring" && <MonitoringPanel token={token} notify={notify} />}
    </Shell>
  );
}

function Stat({ icon, label, value, suffix, tone, pct }: { icon: React.ReactNode; label: string; value: string; suffix: string; tone: string; pct: number }) {
  return (
    <div className="card stat-card">
      <div className={`stat-icon ${tone}`}>{icon}</div>
      <span className="stat-label">{label}</span>
      <div className="stat-value">{value}<small>{suffix}</small></div>
      <div className={`progress ${tone}`}><span style={{ width: `${Math.max(0, Math.min(100, pct))}%` }} /></div>
    </div>
  );
}
