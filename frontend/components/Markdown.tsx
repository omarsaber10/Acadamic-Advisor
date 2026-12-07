import { ReactNode } from "react";

// Small, safe markdown renderer for the advisor's answers (no HTML injection).
export function Markdown({ text }: { text: string }) {
  return (
    <div className="answer-markdown">
      {text.split("\n").map((line, index) => {
        const heading = line.match(/^(#{1,4})\s+(.*)$/);
        if (heading) {
          const level = heading[1].length;
          return level <= 2 ? <h3 key={index}>{inline(heading[2])}</h3> : <h4 key={index}>{inline(heading[2])}</h4>;
        }
        if (!line.trim()) return <div className="markdown-spacer" key={index} />;
        if (line.startsWith("> ")) return <blockquote key={index}>{inline(line.slice(2))}</blockquote>;
        const bullet = line.match(/^(\s*)[-*•]\s+(.*)$/);
        if (bullet) return <div className={`markdown-list-line ${bullet[1].length ? "nested" : ""}`} key={index}>• {inline(bullet[2])}</div>;
        const italic = line.match(/^\*(.+)\*$/);
        if (italic && !line.startsWith("**")) return <p className="muted small" key={index}>{italic[1]}</p>;
        return <div key={index}>{inline(line)}</div>;
      })}
    </div>
  );
}

function inline(text: string): ReactNode[] {
  return text.split(/(\*\*[^*]+\*\*|`[^`]+`)/g).map((part, index) => {
    if (part.startsWith("**") && part.endsWith("**")) return <strong key={index}>{part.slice(2, -2)}</strong>;
    if (part.startsWith("`") && part.endsWith("`")) return <code key={index}>{part.slice(1, -1)}</code>;
    return <span key={index}>{part}</span>;
  });
}
