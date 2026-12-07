"use client";
import { FormEvent, useState } from "react";
import { GraduationCap } from "lucide-react";
import { api, AuthUser } from "../lib/api";

export function Login({ onSuccess }: { onSuccess: (token: string, user: AuthUser) => void }) {
  const [identifier, setIdentifier] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!identifier.trim() || !password) { setError("اكتب الرقم الجامعي وكلمة المرور أولًا."); return; }
    setBusy(true); setError("");
    try {
      const result = await api.login(identifier.trim(), password);
      onSuccess(result.access_token, result.user);
    } catch (e) {
      setError(e instanceof Error ? e.message : "تعذر تسجيل الدخول");
    } finally { setBusy(false); }
  }

  return (
    <div className="auth-page">
      <div className="auth-card">
        <div className="brand centered"><div className="brand-mark"><GraduationCap size={27} /></div><div><b>المرشد</b><strong>الأكاديمي</strong></div></div>
        <h1>تسجيل الدخول</h1>
        <p className="auth-subtitle">الطالب يدخل بالرقم الجامعي، والمرشد بحساب الإدارة.</p>
        <form onSubmit={submit} className="login-form">
          <label>الرقم الجامعي أو اسم المستخدم<input value={identifier} onChange={(e) => setIdentifier(e.target.value)} placeholder="مثال: 20243002" autoComplete="username" /></label>
          <label>كلمة المرور<input type="password" value={password} onChange={(e) => setPassword(e.target.value)} placeholder="كلمة المرور" autoComplete="current-password" /></label>
          {error && <div className="auth-error">{error}</div>}
          <button className="primary login-button" disabled={busy}>{busy ? "جاري تسجيل الدخول..." : "دخول"}</button>
        </form>
        <p className="auth-hint">بيانات تجريبية: كلمة مرور الطالب = رقمه الجامعي، والمرشد advisor_admin / advisor123.</p>
      </div>
    </div>
  );
}
