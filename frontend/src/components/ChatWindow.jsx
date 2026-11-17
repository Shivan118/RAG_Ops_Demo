import { useEffect, useRef, useState } from "react";
import Message from "./Message.jsx";

export default function ChatWindow({
  messages, busy, error, llmName, hasDocuments, onAsk, onViewPipeline, panelOpen, onTogglePanel,
}) {
  const [question, setQuestion] = useState("");
  const bottomRef = useRef(null);

  // Braces matter: an effect may only return a cleanup function. Newer browsers make
  // scrollIntoView() return a Promise, which React would wrongly treat as a cleanup.
  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, busy]);

  function submit(e) {
    e.preventDefault();
    const q = question.trim();
    if (!q || busy) return;
    setQuestion("");
    onAsk(q);
  }

  return (
    <main className="chat">
      <header className="chat-header">
        <span>Ask questions about your PDFs</span>
        <span className="header-actions">
          {llmName && <span className="badge">{llmName}</span>}
          <button className={`btn-ghost ${panelOpen ? "on" : ""}`} onClick={onTogglePanel}>
            🔍 {panelOpen ? "Hide pipeline" : "Show pipeline"}
          </button>
        </span>
      </header>

      {error && <div className="banner error">{error}</div>}

      <div className="messages">
        {messages.length === 0 && (
          <div className="empty">
            {hasDocuments
              ? "Ask anything about your documents. Answers cite the source page."
              : "Upload a PDF on the left to get started."}
          </div>
        )}
        {messages.map((m, i) => (
          <Message key={m.id ?? i} message={m} onViewPipeline={onViewPipeline} />
        ))}
        {busy && <div className="msg assistant thinking">Searching documents…</div>}
        <div ref={bottomRef} />
      </div>

      <form className="composer" onSubmit={submit}>
        <textarea
          value={question}
          placeholder={hasDocuments ? "Type your question…" : "Upload a PDF first"}
          disabled={!hasDocuments}
          rows={2}
          onChange={(e) => setQuestion(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) submit(e); // Shift+Enter = new line
          }}
        />
        <button type="submit" disabled={busy || !question.trim() || !hasDocuments}>
          Send
        </button>
      </form>
    </main>
  );
}
