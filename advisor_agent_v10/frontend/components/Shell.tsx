"use client";
import { ReactNode } from "react";
import { GraduationCap, LogOut, X, Sparkles, LucideIcon } from "lucide-react";

export type NavItem = { key: string; label: string; icon: LucideIcon };

export function Shell({ nav, active, onNavigate, title, subtitle, onLogout, notice, onCloseNotice, children }: {
  nav: NavItem[]; active: string; onNavigate: (key: string) => void; title: string; subtitle?: string;
  onLogout: () => void; notice?: { kind: "ok" | "error"; text: string } | null; onCloseNotice: () => void; children: ReactNode;
}) {
  return (
    <main className="app-shell">
      <aside className="sidebar">
        <div className="brand"><div className="brand-mark"><GraduationCap size={27} /></div><div><b>المرشد</b><strong>الأكاديمي</strong></div></div>
        <nav>
          {nav.map(({ key, label, icon: Icon }) => (
            <button key={key} className={`nav-item ${active === key ? "active" : ""}`} onClick={() => onNavigate(key)}>
              <Icon size={19} /><span>{label}</span>
            </button>
          ))}
        </nav>
        <div className="sidebar-bottom"><button className="logout-button" onClick={onLogout}><LogOut size={16} /> خروج</button></div>
      </aside>
      <section className="workspace">
        <header className="topbar">
          <div className="top-title"><b>{title}</b>{subtitle && <span>{subtitle}</span>}</div>
          <nav className="mobile-nav">
            {nav.map(({ key, label }) => <button key={key} className={active === key ? "active" : ""} onClick={() => onNavigate(key)}>{label}</button>)}
          </nav>
        </header>
        <div className="content">
          {notice && (
            <div className={`notice ${notice.kind === "error" ? "error" : ""}`}>
              <Sparkles size={17} /><span>{notice.text}</span><button onClick={onCloseNotice} aria-label="إغلاق"><X size={16} /></button>
            </div>
          )}
          {children}
        </div>
      </section>
    </main>
  );
}

export function Card({ title, icon, actions, children, className = "" }: { title: string; icon?: ReactNode; actions?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <section className={`card ${className}`}>
      <div className="card-heading">
        {icon && <div className="heading-icon">{icon}</div>}
        <div><h2>{title}</h2></div>
        {actions && <div className="card-actions">{actions}</div>}
      </div>
      {children}
    </section>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="empty">{children}</div>;
}
