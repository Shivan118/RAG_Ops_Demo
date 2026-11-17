// Pipeline "trace studio": a product-style view of one RAG run.
// It shows the SAME runs as the chat; questions asked here go into the current chat.
import { useEffect, useState } from "react";
import { emptySteps } from "../pipelineSteps.js";
import { Funnel } from "./PipelineView.jsx";
import { DetailPanel, FlowCanvas, Kpis, LatencyBreakdown, defaultStep } from "./StudioParts.jsx";
import { downloadReport } from "../reportHtml.jsx";

export default function PipelinePage({
  activeRun, onAsk, busy, hasDocuments, slowMo, onToggleSlowMo, llmName, docCount, chunkCount,
}) {
  const [question, setQuestion] = useState("");
  const [pinned, setPinned] = useState(null); // step the user clicked; null = follow the run
  const steps = activeRun?.steps || emptySteps();

  useEffect(() => {
    setPinned(null); // each new run starts in "follow" mode
  }, [activeRun?.id]);

  const selected = pinned || (activeRun ? defaultStep(steps) : null);

  const canDownload = !!activeRun && !activeRun.running && !!(activeRun.result || activeRun.error);

  function submit(e) {
    e.preventDefault();
    const q = question.trim();
    if (!q || busy) return;
    setQuestion("");
    onAsk(q);
  }

  return (
    <div className="studio">
      <header className="appbar">
        <div className="appbar-brand">
          <span className="logo">R</span>
          <span className="appbar-name">PDF RAG Chatbot</span>
        </div>
        <nav className="tabs">
          <a href="#/">Chat</a>
          <a href="#/pipeline" className="active">Pipeline</a>
        </nav>
        <div className="appbar-status">
          <span className="online"><span className="status-dot" /> Online</span>
          {llmName && <span className="chip">{llmName}</span>}
          <span className="chip">{docCount} docs Â· {chunkCount} chunks</span>
        </div>
      </header>

      <main className="studio-main">
        <form className="querybar" onSubmit={submit}>
          <span className="q-icon">âŒ•</span>
          <input
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            placeholder={hasDocuments ? "Ask a question to trace it through the pipelineâ€¦" : "Upload a PDF in Chat first"}
            disabled={!hasDocuments}
          />
          <label className="switch" title="Pause briefly after each step so the flow is easy to follow">
            <input type="checkbox" checked={slowMo} onChange={onToggleSlowMo} />
            <span className="switch-track"><span /></span>
            Slow motion
          </label>
          <button type="submit" className="btn-primary" disabled={busy || !question.trim() || !hasDocuments}>
            {busy ? "Runningâ€¦" : "Run query"}
          </button>
          <button
            type="button"
            className="btn-outline btn-download"
            disabled={!canDownload}
            title={canDownload ? "Download a shareable HTML report of this trace" : "Run a query first"}
            onClick={() => downloadReport(activeRun, { llmName, docCount, chunkCount })}
          >
            â¬‡ Download report
          </button>
        </form>

        <Kpis run={activeRun} />

        <section className="card flow-card">
          <div className="card-head">
            <div>
              <div className="card-title">Execution flow</div>
              <div className="card-sub">
                {activeRun ? (
                  <>
                    Tracing <span className="q-chip">{activeRun.question}</span>
                    {activeRun.result?.rewritten_query && <> searched as <span className="q-chip alt">{activeRun.result.rewritten_query}</span></>}
                  </>
                ) : "12 steps across 6 stages. Click a node to inspect it."}
              </div>
            </div>
            <div className="legend-inline">
              <span><i className="lg done" /> Done</span>
              <span><i className="lg running" /> Running</span>
              <span><i className="lg skipped" /> Skipped</span>
              <span><i className="lg pending" /> Pending</span>
            </div>
          </div>
          <FlowCanvas steps={steps} selected={selected} onSelect={setPinned} />
          {activeRun?.error && <div className="flow-error">âš  {activeRun.error}</div>}
        </section>

        <div className="studio-grid">
          <DetailPanel steps={steps} selected={selected} onSelect={setPinned} />
          <div className="side-col">
            <LatencyBreakdown steps={steps} />
            <Funnel steps={steps} />
          </div>
        </div>
      </main>
    </div>
  );
}
