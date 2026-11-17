// Compact, live pipeline view docked next to the chat.
import { StageRail, StepTimeline, runStats } from "./PipelineView.jsx";

export default function PipelinePanel({ run, slowMo, onToggleSlowMo, onClose }) {
  const stats = run ? runStats(run) : null;
  return (
    <aside className="panel">
      <div className="panel-head">
        <div>
          <div className="panel-title">
            {run?.running && <span className="live-dot" />} RAG pipeline
          </div>
          <div className="panel-sub">{run ? `"${run.question}"` : "Ask a question to watch it run"}</div>
        </div>
        <button className="icon" title="Hide panel" onClick={onClose}>✕</button>
      </div>

      {run ? (
        <>
          <StageRail steps={run.steps} compact />
          <div className="panel-stats">
            <span>⏱️ {stats.totalMs ? `${stats.totalMs} ms` : "…"}</span>
            <span>⚡ cache {stats.cache}</span>
            <span>🎯 {stats.sources} sources</span>
          </div>
          <div className="panel-scroll">
            <StepTimeline steps={run.steps} compact />
          </div>
          <div className="panel-foot">
            <label className="toggle">
              <input type="checkbox" checked={slowMo} onChange={onToggleSlowMo} /> Slow motion
            </label>
            <a className="btn-ghost" href="#/pipeline">Open full view →</a>
          </div>
        </>
      ) : (
        <div className="panel-empty">
          <div className="panel-empty-art">🔍</div>
          <p>Every question you ask is traced here step by step: rewrite, cache, vector search, BM25, fusion, rerank, prompt and LLM.</p>
        </div>
      )}
    </aside>
  );
}
