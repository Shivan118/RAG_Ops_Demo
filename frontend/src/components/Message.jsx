import { useState } from "react";

// Turn "[S1]" markers into citation chips and "**text**" into bold.
function renderWithCitations(text) {
  return text.split(/(\[S\d+\]|\*\*[^*\n]+\*\*)/g).map((part, i) => {
    if (/^\[S\d+\]$/.test(part)) return <sup key={i} className="cite">{part.slice(1, -1)}</sup>;
    if (/^\*\*[^*\n]+\*\*$/.test(part)) return <strong key={i}>{part.slice(2, -2)}</strong>;
    return <span key={i}>{part}</span>;
  });
}

export default function Message({ message, onViewPipeline }) {
  const [open, setOpen] = useState(false);
  const { role, content, sources, cache_hit, rewritten_query, latency_ms, runId } = message;

  if (role === "error") return <div className="msg error">⚠ {content}</div>;
  if (role === "user") return <div className="msg user">{content}</div>;

  return (
    <div className="msg assistant">
      <div className="answer">{renderWithCitations(content)}</div>

      <div className="msg-meta">
        {cache_hit && <span className="badge cache">cached ({cache_hit})</span>}
        {rewritten_query && <span title="Follow-up rewritten using chat history">↻ {rewritten_query}</span>}
        {latency_ms != null && <span>{latency_ms} ms</span>}
        {runId && onViewPipeline && (
          <button className="link" onClick={() => onViewPipeline(runId)}>🔍 Pipeline</button>
        )}
      </div>

      {sources?.length > 0 && (
        <div className="sources">
          <button className="link" onClick={() => setOpen(!open)}>
            {open ? "Hide" : "Show"} {sources.length} sources
          </button>
          {!open && (
            <div className="chips">
              {sources.map((s) => (
                <span key={s.label} className="chip">
                  {s.label}: {s.filename} p.{s.page}
                </span>
              ))}
            </div>
          )}
          {open &&
            sources.map((s) => (
              <div key={s.label} className="source">
                <div className="source-head">
                  <strong>{s.label}</strong> {s.filename} — page {s.page}
                  <span className="meta">score {s.score}</span>
                </div>
                <p>{s.text}</p>
              </div>
            ))}
        </div>
      )}
    </div>
  );
}
