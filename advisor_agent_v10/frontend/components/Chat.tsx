"use client";
import { FormEvent, useEffect, useRef, useState } from "react";
import { MessageCircle, Send, RotateCcw, UserRound } from "lucide-react";
import { api, ApiError } from "../lib/api";
import { Markdown } from "./Markdown";

export type ChatItem = { role: "student" | "advisor"; text: string; trace?: string[]; intent?: string | null };

export const SAMPLE_PROMPTS = [
  "إيه معدلي التراكمي وفاضلي كام ساعة؟",
  "اعمل لي خطة للترم الجاي من غير محاضرات يوم الخميس وحل أي تعارض.",
  "هل ممكن أتخرج خلال 3 ترمات؟ وريني خطة لكل ترم.",
  "إيه اللي يحصل لو أجلت مادة CCE331؟",
  "اللائحة بتقول إيه عن الحد الأقصى للساعات؟",
  "بلغني لو اتفتح مكان في CCE452",
  "عاوز أقدم طلب استثناء لتسجيل مادة لسه ما خلصتش متطلبها السابق.",
  "إيه حالة طلبات الاستثناء بتاعتي؟",
];

export function useChat(token: string, onExpired: () => void, onChanged: () => void) {
  const [items, setItems] = useState<ChatItem[]>([]);
  const [busy, setBusy] = useState(false);
  const [awaiting, setAwaiting] = useState(false);
  const [threadId, setThreadId] = useState(() => `web-${Math.random().toString(36).slice(2, 10)}`);

  async function ask(text: string) {
    const clean = text.trim();
    if (!clean || busy) return;
    setItems((list) => [...list, { role: "student", text: clean }]);
    setBusy(true);
    try {
      const result = await api.chat(token, clean, threadId);
      setItems((list) => [...list, { role: "advisor", text: result.answer, trace: result.trace, intent: result.intent }]);
      setAwaiting(result.awaiting_confirmation);
      if (result.intent && ["MONITOR", "EXCEPTION", "CONFIRM", "CANCEL"].includes(result.intent)) onChanged();
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) { onExpired(); return; }
      setItems((list) => [...list, { role: "advisor", text: error instanceof Error ? error.message : "حصلت مشكلة مؤقتة. جرّب مرة أخرى." }]);
    } finally { setBusy(false); }
  }

  function reset() {
    setItems([]); setAwaiting(false); setThreadId(`web-${Math.random().toString(36).slice(2, 10)}`);
  }
  return { items, busy, awaiting, ask, reset };
}

export function ChatPanel({ chat, name, compact = false }: { chat: ReturnType<typeof useChat>; name: string; compact?: boolean }) {
  const [message, setMessage] = useState("");
  const end = useRef<HTMLDivElement>(null);
  useEffect(() => { end.current?.scrollIntoView({ behavior: "smooth", block: "nearest" }); }, [chat.items.length, chat.busy]);

  function submit(event: FormEvent) {
    event.preventDefault();
    chat.ask(message); setMessage("");
  }

  return (
    <section className={`card chat-card ${compact ? "compact" : ""}`}>
      <div className="card-heading">
        <div className="heading-icon"><MessageCircle size={20} /></div>
        <div><h2>المحادثة مع المرشد</h2><span className="online"><i /> متصل</span></div>
        <div className="card-actions"><button className="ghost" onClick={chat.reset} title="محادثة جديدة"><RotateCcw size={16} /> محادثة جديدة</button></div>
      </div>
      <div className="chat-window">
        {chat.items.length === 0 && (
          <div className="chat-welcome">
            <b>أهلًا يا {name} 👋</b>
            <span>اسأل عن معدلك، اللائحة، خطة الترم الجاي، خطة التخرج، تعارضات الجدول، تنبيهات المقاعد أو طلبات الاستثناء.</span>
          </div>
        )}
        {chat.items.map((item, index) => (
          <div key={index} className={`bubble-row ${item.role}`}>
            <div className={`avatar ${item.role}`}>{item.role === "advisor" ? <UserRound size={18} /> : name.slice(0, 1)}</div>
            <div className="bubble-wrap">
              <div className={`bubble ${item.role}`}>{item.role === "advisor" ? <Markdown text={item.text} /> : item.text}</div>
              {item.trace && item.trace.length > 0 && (
                <details className="trace"><summary>مسار الوكلاء ({item.intent || "-"})</summary><ol>{item.trace.map((t, i) => <li key={i}>{t}</li>)}</ol></details>
              )}
            </div>
          </div>
        ))}
        {chat.busy && <div className="bubble-row advisor"><div className="avatar advisor"><UserRound size={18} /></div><div className="bubble advisor typing">جاري تحليل طلبك…</div></div>}
        <div ref={end} />
      </div>
      {chat.awaiting && (
        <div className="confirm-bar">
          <span>هناك مسودة طلب استثناء تنتظر قرارك. لم يُرسل شيء بعد.</span>
          <button className="primary" disabled={chat.busy} onClick={() => chat.ask("تأكيد")}>✅ تأكيد وإرسال</button>
          <button className="ghost" disabled={chat.busy} onClick={() => chat.ask("إلغاء")}>✖ إلغاء المسودة</button>
        </div>
      )}
      <div className="quick-row">
        {(compact ? SAMPLE_PROMPTS.slice(0, 3) : SAMPLE_PROMPTS).map((q) => <button key={q} disabled={chat.busy} onClick={() => chat.ask(q)}>{q}</button>)}
      </div>
      <form className="chat-input" onSubmit={submit}>
        <input value={message} onChange={(e) => setMessage(e.target.value)} placeholder="اكتب رسالتك للمرشد..." disabled={chat.busy} />
        <button aria-label="إرسال" disabled={chat.busy || !message.trim()}><Send size={19} /></button>
      </form>
    </section>
  );
}
