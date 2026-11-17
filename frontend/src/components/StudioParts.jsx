// Building blocks of the Pipeline "studio" page. Shared by the live page and the
// downloadable HTML report, so the report looks exactly like the UI.
import { STAGES, STAGE_COLORS, STEPS } from "../pipelineSteps.js";
import { StepDetails, runStats, stageStatus, summarize } from "./PipelineView.jsx";

// Which step the detail panel shows when the user hasn't clicked one:
// the running step, else the LLM answer, else the last finished step.
export function defaultStep(steps) {
  const running = STEPS.find((s) => steps[s.id].status === "running")?.id;
  if (running) return running;
  if (steps.llm.status === "done") return "llm";
  return [...STEPS].reverse().find((s) => ["done", "error"].includes(steps[s.id].status))?.id || null;
}

export const SHORT = {
  history: "History", rewrite: "Rewrite", embed: "Embed", cache: "Cache lookup",
  vector_search: "Vector search", keyword_search: "BM25 search", fusion: "RRF fusion",
  rerank: "Cross-encoder", guardrail: "Guardrail", prompt: "Prompt", llm: "LLM", save: "Persist",
};

// Tiny metric printed on each flow node.
function metric(id, st) {
  if (st.status === "running") return "running…";
  if (st.status === "skipped") return "skipped";
  if (st.status === "error") return "error";
  const d = st.data;
  if (st.status !== "done" || !d) return "waiting";
  switch (id) {
    case "history": return `${d.previous_messages} msgs`;
    case "rewrite": return d.changed ? "rewritten" : "as-is";
    case "embed": return `${d.dimensions}-d vector`;
    case "cache": return d.hit ? `hit · ${d.hit}` : "miss";
    case "vector_search": return `${d.count} hits`;
    case "keyword_search": return `${d.count} hits`;
    case "fusion": return `${d.count} merged`;
    case "rerank": return `top ${d.kept} of ${d.of}`;
    case "guardrail": return d.threshold == null ? "off" : `${d.after} kept`;
    case "prompt": return `${d.sources?.length} sources`;
    case "llm": return (d.model || "").replace("openai:", "");
    case "save": return d.stored_in_cache ? "db + cache" : "db";
    default: return "";
  }
}

export function Kpis({ run }) {
  const s = run ? runStats(run) : {};
  const tiles = [
    { label: "End-to-end latency", value: s.totalMs ? `${(s.totalMs / 1000).toFixed(2)} s` : "–", icon: "⏱", tone: "#4c6ef5" },
    { label: "Answer cache", value: s.cache ?? "–", icon: "⚡", tone: "#0c8599" },
    { label: "Candidate chunks", value: s.candidates ?? "–", icon: "▤", tone: "#1971c2" },
    { label: "Grounding sources", value: s.sources ?? "–", icon: "◎", tone: "#e8590c" },
    { label: "LLM call", value: s.llm ?? "–", icon: "✦", tone: "#2f9e44" },
  ];
  return (
    <div className="kpis">
      {tiles.map((t) => (
        <div key={t.label} className="kpi">
          <span className="kpi-icon" style={{ "--t": t.tone }}>{t.icon}</span>
          <div>
            <div className="kpi-label">{t.label}</div>
            <div className="kpi-value">{t.value}</div>
          </div>
        </div>
      ))}
    </div>
  );
}

export function FlowCanvas({ steps, selected, onSelect }) {
  return (
    <div className="flow">
      {STAGES.map((stage, i) => {
        const status = stageStatus(steps, stage);
        const next = STAGES[i + 1];
        const nextStatus = next ? stageStatus(steps, next) : null;
        return (
          <div key={stage} className="flow-seg">
            <div className={`flow-col ${status}`} style={{ "--c": STAGE_COLORS[stage] }}>
              <div className="flow-col-head">
                <span className="flow-col-num">{String(i + 1).padStart(2, "0")}</span>
                <span className="flow-col-name">{stage}</span>
              </div>
              {STEPS.filter((s) => s.stage === stage).map((s) => {
                const st = steps[s.id];
                return (
                  <button
                    key={s.id}
                    data-step={s.id}
                    className={`node ${st.status} ${selected === s.id ? "selected" : ""}`}
                    onClick={() => onSelect(s.id)}
                  >
                    <span className="node-icon">{st.status === "running" ? <span className="spinner" /> : s.icon}</span>
                    <span className="node-text">
                      <span className="node-title">{SHORT[s.id]}</span>
                      <span className="node-metric">{metric(s.id, st)}</span>
                    </span>
                    {st.duration_ms != null && <span className="node-ms">{Math.round(st.duration_ms)}<small>ms</small></span>}
                  </button>
                );
              })}
            </div>
            {next && (
              <div className={`flow-arrow ${nextStatus === "running" ? "flowing" : ""} ${["done", "skipped"].includes(nextStatus) ? "passed" : ""}`}>
                <span />
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}

export function LatencyBreakdown({ steps }) {
  const perStage = STAGES.map((stage) => ({
    stage,
    ms: STEPS.filter((s) => s.stage === stage).reduce((t, s) => t + (steps[s.id]?.duration_ms || 0), 0),
  }));
  const total = perStage.reduce((t, x) => t + x.ms, 0);
  const slowest = [...STEPS]
    .filter((s) => steps[s.id]?.duration_ms != null)
    .sort((a, b) => steps[b.id].duration_ms - steps[a.id].duration_ms)
    .slice(0, 3);
  return (
    <div className="card side-card">
      <div className="card-title">Latency breakdown</div>
      {total ? (
        <>
          <div className="stack">
            {perStage.filter((x) => x.ms > 0).map((x) => (
              <span key={x.stage} title={`${x.stage}: ${Math.round(x.ms)} ms`}
                style={{ width: `${(x.ms / total) * 100}%`, background: STAGE_COLORS[x.stage] }} />
            ))}
          </div>
          <ul className="legend">
            {perStage.map((x) => (
              <li key={x.stage}>
                <span className="swatch" style={{ background: STAGE_COLORS[x.stage] }} />
                <span>{x.stage}</span>
                <span className="legend-val">{Math.round(x.ms)} ms</span>
                <span className="legend-pct">{Math.round((x.ms / total) * 100)}%</span>
              </li>
            ))}
          </ul>
          <div className="card-subtitle">Slowest steps</div>
          <ol className="slowest">
            {slowest.map((s) => (
              <li key={s.id}><span>{s.icon} {SHORT[s.id]}</span><b>{Math.round(steps[s.id].duration_ms)} ms</b></li>
            ))}
          </ol>
        </>
      ) : (
        <p className="placeholder">Timings appear once a query runs.</p>
      )}
    </div>
  );
}

export function DetailPanel({ steps, selected, onSelect }) {
  if (!selected) {
    return (
      <div className="card detail-card empty">
        <div className="detail-empty-icon">◇</div>
        <h3>Select a step</h3>
        <p>Run a query, or click any node in the flow above to see what that step does and the data it produced.</p>
      </div>
    );
  }
  const idx = STEPS.findIndex((s) => s.id === selected);
  const step = STEPS[idx];
  const st = steps[selected];
  const finished = ["done", "skipped", "error"].includes(st.status);
  return (
    <div className="card detail-card" style={{ "--c": STAGE_COLORS[step.stage] }}>
      <div className="detail-head">
        <span className="detail-icon">{step.icon}</span>
        <div className="detail-title">
          <span className="detail-stage">Step {idx + 1} of {STEPS.length} · {step.stage}</span>
          <h3>{step.title}</h3>
        </div>
        <span className={`status-pill ${st.status}`}>{st.status}</span>
        {st.duration_ms != null && <span className="detail-ms">{st.duration_ms} ms</span>}
      </div>
      <p className="detail-explain">{step.explain}</p>
      {finished && <div className="detail-summary">{summarize(step.id, st.data)}</div>}
      <div className="detail-content">
        {st.status === "done" || st.status === "error" ? <StepDetails id={step.id} d={st.data} />
          : st.status === "running" ? <p className="placeholder">Running…</p>
          : st.status === "skipped" ? null
          : <p className="placeholder">Waiting for this step to run.</p>}
      </div>
      <div className="detail-nav">
        <button className="btn-outline" disabled={idx === 0} data-step-target={STEPS[idx - 1]?.id} onClick={() => onSelect(STEPS[idx - 1].id)}>← Previous</button>
        <button className="btn-outline" disabled={idx === STEPS.length - 1} data-step-target={STEPS[idx + 1]?.id} onClick={() => onSelect(STEPS[idx + 1].id)}>Next →</button>
      </div>
    </div>
  );
}
