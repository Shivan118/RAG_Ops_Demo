// Reusable pieces that visualise one pipeline run. A "run" looks like:
// { id, question, steps: {stepId: {status, duration_ms, data}}, result, error, running }
import { useState } from "react";
import { STAGES, STAGE_COLORS, STEPS } from "../pipelineSteps.js";

// ---------------------------------------------------------------- helpers
export function stageStatus(steps, stage) {
  const list = STEPS.filter((s) => s.stage === stage).map((s) => steps[s.id]?.status || "pending");
  if (list.includes("error")) return "error";
  if (list.includes("running")) return "running";
  if (list.every((s) => s === "skipped")) return "skipped";
  if (list.every((s) => s === "done" || s === "skipped")) return "done";
  if (list.some((s) => s === "done")) return "running";
  return "pending";
}

export function runStats(run) {
  const d = (id) => run.steps[id]?.data || {};
  const sumMs = STEPS.reduce((t, s) => t + (run.steps[s.id]?.duration_ms || 0), 0);
  return {
    totalMs: run.result?.latency_ms ?? Math.round(sumMs),
    cache: d("cache").hit ? `Hit (${d("cache").hit})` : run.steps.cache?.status === "done" ? "Miss" : "–",
    candidates: d("fusion").count ?? "–",
    sources: d("prompt").sources?.length ?? (run.result ? run.result.sources.length : "–"),
    llm: run.steps.llm?.status === "done" ? "Called" : run.steps.llm?.status === "skipped" ? "Skipped" : "–",
  };
}

export function summarize(id, d) {
  if (!d) return "";
  if (d.reason) return d.reason;
  if (d.error) return d.error;
  switch (id) {
    case "history":
      return d.previous_messages ? `${d.previous_messages} previous messages loaded` : "New conversation, no history";
    case "rewrite":
      return d.changed ? `→ "${d.rewritten}"` : d.used_llm ? "Already standalone, unchanged" : "No history, used as-is";
    case "embed":
      return `${d.dimensions}-dimensional vector`;
    case "cache":
      if (!d.enabled) return "Cache disabled";
      return d.hit ? `HIT (${d.hit}): answer reused, no LLM call` : "MISS: running the full pipeline";
    case "vector_search":
    case "keyword_search":
    case "fusion": {
      const top = d.hits?.[0];
      return `${d.count} chunks${top ? ` · top: ${top.filename} p.${top.page}` : ""}`;
    }
    case "rerank":
      return `Kept best ${d.kept} of ${d.of}`;
    case "guardrail":
      return d.threshold == null ? "Off: the LLM decides relevance" : `${d.after}/${d.before} passed (≥ ${d.threshold})`;
    case "prompt":
      return `${d.sources?.length} sources · ${d.chars?.toLocaleString()} chars`;
    case "llm":
      return `Answered by ${d.model}`;
    case "save":
      return `PostgreSQL${d.stored_in_cache ? " + cache" : ""}`;
    default:
      return "";
  }
}

// ---------------------------------------------------------------- stage rail
export function StageRail({ steps, compact = false }) {
  const statuses = STAGES.map((st) => stageStatus(steps, st));
  const lastActive = statuses.reduce((acc, s, i) => (s !== "pending" ? i : acc), -1);
  const progress = lastActive <= 0 ? 0 : (lastActive / (STAGES.length - 1)) * 100;
  return (
    <div className={`rail ${compact ? "compact" : ""}`}>
      <div className="rail-line"><span style={{ width: `${progress}%` }} /></div>
      {STAGES.map((st, i) => (
        <div key={st} className={`rail-node ${statuses[i]}`} style={{ "--c": STAGE_COLORS[st] }}>
          <div className="rail-dot">{statuses[i] === "done" ? "✓" : statuses[i] === "skipped" ? "↷" : i + 1}</div>
          <span className="rail-label">{st}</span>
        </div>
      ))}
    </div>
  );
}

// ---------------------------------------------------------------- stats
export function StatCards({ run }) {
  const s = runStats(run);
  const cards = [
    { label: "Total time", value: s.totalMs ? `${s.totalMs} ms` : "–", icon: "⏱️" },
    { label: "Cache", value: s.cache, icon: "⚡" },
    { label: "Candidates", value: s.candidates, icon: "📚" },
    { label: "Sources to LLM", value: s.sources, icon: "🎯" },
    { label: "LLM", value: s.llm, icon: "🤖" },
  ];
  return (
    <div className="stats">
      {cards.map((c) => (
        <div key={c.label} className="stat">
          <span className="stat-icon">{c.icon}</span>
          <div>
            <div className="stat-value">{c.value}</div>
            <div className="stat-label">{c.label}</div>
          </div>
        </div>
      ))}
    </div>
  );
}

// ---------------------------------------------------------------- funnel
export function Funnel({ steps }) {
  const d = (id) => steps[id]?.data || {};
  const rows = [
    { label: "Vector hits", value: d("vector_search").count, color: STAGE_COLORS.Retrieve },
    { label: "BM25 hits", value: d("keyword_search").count, color: STAGE_COLORS.Retrieve },
    { label: "Fused candidates", value: d("fusion").count, color: STAGE_COLORS.Retrieve },
    { label: "After rerank", value: d("rerank").kept, color: STAGE_COLORS.Rank },
    { label: "Passed guardrail", value: d("guardrail").after, color: STAGE_COLORS.Rank },
    { label: "Sent to LLM", value: d("prompt").sources?.length, color: STAGE_COLORS.Generate },
  ];
  if (rows.every((r) => r.value == null)) return null;
  const max = Math.max(...rows.map((r) => r.value || 0), 1);
  return (
    <div className="card funnel">
      <h3>Retrieval funnel</h3>
      <p className="muted tiny">How many chunks survive each stage.</p>
      {rows.map((r) => (
        <div key={r.label} className="funnel-row">
          <span className="funnel-label">{r.label}</span>
          <div className="funnel-track">
            <span style={{ width: `${((r.value || 0) / max) * 100}%`, background: r.color }}>
              {r.value ?? "–"}
            </span>
          </div>
        </div>
      ))}
    </div>
  );
}

// ---------------------------------------------------------------- waterfall
export function Waterfall({ steps }) {
  const timed = STEPS.filter((s) => steps[s.id]?.duration_ms != null);
  const total = timed.reduce((sum, s) => sum + steps[s.id].duration_ms, 0);
  if (!total) return null;
  return (
    <div className="card waterfall">
      <h3>Where the time went</h3>
      <p className="muted tiny">{Math.round(total)} ms across {timed.length} steps.</p>
      {timed.map((s) => {
        const ms = steps[s.id].duration_ms;
        return (
          <div key={s.id} className="wf-row">
            <span className="wf-label">{s.icon} {s.title}</span>
            <div className="wf-track">
              <span style={{ width: `${Math.max(0.8, (ms / total) * 100)}%`, background: STAGE_COLORS[s.stage] }} />
            </div>
            <span className="wf-ms">{ms} ms</span>
          </div>
        );
      })}
    </div>
  );
}

// ---------------------------------------------------------------- details
function HitsTable({ hits, scoreLabel, extra = [] }) {
  if (!hits?.length) return <p className="muted">No results.</p>;
  const scores = hits.map((h) => h.score);
  const min = Math.min(...scores, 0);
  const max = Math.max(...scores);
  const width = (s) => (max === min ? 100 : Math.max(4, ((s - min) / (max - min)) * 100));
  return (
    <div className="table-wrap">
      <table className="hits">
        <thead>
          <tr>
            <th>#</th><th>Source</th><th>{scoreLabel}</th>
            {extra.map((e) => <th key={e}>{e}</th>)}
            <th>Text</th>
          </tr>
        </thead>
        <tbody>
          {hits.map((h) => (
            <tr key={h.id}>
              <td><span className="rank-pill">{h.rank}</span></td>
              <td className="nowrap">{h.filename}<br /><span className="muted">page {h.page}</span></td>
              <td className="score-cell">
                <div className="bar"><span style={{ width: `${width(h.score)}%` }} /></div>
                {h.score}
              </td>
              {extra.map((e) => <td key={e} className="num">{h[e] ?? "–"}</td>)}
              <td className="snippet">{h.text}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function StepDetails({ id, d }) {
  if (!d) return null;
  if (d.reason) return <p className="muted">{d.reason}</p>;
  if (d.error) return <p className="err">{d.error}</p>;
  switch (id) {
    case "history":
      return d.history?.length ? (
        <ul className="plain">{d.history.map((m, i) => <li key={i}><b>{m.role}:</b> {m.content}</li>)}</ul>
      ) : <p className="muted">No earlier messages in this conversation.</p>;
    case "rewrite":
      return (
        <div className="rewrite-flow">
          <div className="pill-box"><span className="muted tiny">You asked</span>{d.original}</div>
          <span className="arrow">→</span>
          <div className={`pill-box ${d.changed ? "changed" : ""}`}><span className="muted tiny">Searched for</span>{d.rewritten}</div>
          {d.note && <p className="muted tiny full">{d.note}</p>}
        </div>
      );
    case "embed":
      return (
        <div className="vector-viz">
          {d.preview.map((v, i) => (
            <span key={i} className={v >= 0 ? "pos" : "neg"} style={{ height: `${Math.min(100, Math.abs(v) * 600) + 8}%` }} title={v} />
          ))}
          <span className="muted tiny">first 8 of {d.dimensions} numbers: [{d.preview.join(", ")}, …]</span>
        </div>
      );
    case "cache":
      return (
        <div className="kv">
          <span>Result</span><b>{d.hit ? `hit (${d.hit})` : "miss"}</b>
          <span>Semantic threshold</span><span>{d.threshold}</span>
          <span>Cache stats</span><span>{d.stats.entries} entries · {d.stats.hits} hits · {d.stats.misses} misses</span>
        </div>
      );
    case "vector_search":
      return <HitsTable hits={d.hits} scoreLabel="cosine" />;
    case "keyword_search":
      return (
        <>
          <p>Keywords: {d.tokens.map((t) => <code key={t} className="tok">{t}</code>)}</p>
          <HitsTable hits={d.hits} scoreLabel="BM25" />
        </>
      );
    case "fusion":
      return <HitsTable hits={d.hits} scoreLabel="RRF" extra={["vector", "bm25"]} />;
    case "rerank":
      return <HitsTable hits={d.hits} scoreLabel="rerank" extra={["rrf"]} />;
    case "guardrail":
      return <p>{d.note || `Kept chunks with rerank score ≥ ${d.threshold}: ${d.after} of ${d.before}.`}</p>;
    case "prompt":
      return (
        <>
          <h4>System prompt</h4><pre>{d.system_prompt}</pre>
          <h4>User prompt (with retrieved context)</h4><pre>{d.user_prompt}</pre>
        </>
      );
    case "llm":
      return <pre>{d.answer}</pre>;
    case "save":
      return <p>PostgreSQL: {d.saved_to_postgres ? "saved ✓" : "–"} · Cache: {d.stored_in_cache ? "stored ✓" : "not stored"}</p>;
    default:
      return <pre>{JSON.stringify(d, null, 2)}</pre>;
  }
}

// ---------------------------------------------------------------- timeline
function StepCard({ index, step, state, compact }) {
  const [open, setOpen] = useState(false);
  const color = STAGE_COLORS[step.stage];
  const finished = ["done", "skipped", "error"].includes(state.status);
  const canOpen = !compact && finished && state.status !== "skipped";
  return (
    <li className={`step ${state.status}`} style={{ "--c": color }}>
      <div className="step-icon">
        {state.status === "running" ? <span className="spinner" /> : <span>{step.icon}</span>}
      </div>
      <div className="step-body">
        <div className="step-head">
          {!compact && <span className="stage-chip">{step.stage}</span>}
          <strong>{compact ? step.title.replace(/ \(.*\)/, "") : `${index + 1}. ${step.title}`}</strong>
          <span className="dur">
            {state.status === "running" ? "running…" : state.status === "skipped" ? "skipped" : state.duration_ms != null ? `${state.duration_ms} ms` : ""}
          </span>
        </div>
        {!compact && <p className="explain">{step.explain}</p>}
        {finished && (
          <div className="step-summary">
            <span>{summarize(step.id, state.data)}</span>
            {canOpen && (
              <button className="link" onClick={() => setOpen(!open)}>{open ? "Hide details ▲" : "Details ▼"}</button>
            )}
          </div>
        )}
        {open && <div className="step-details"><StepDetails id={step.id} d={state.data} /></div>}
      </div>
    </li>
  );
}

export function StepTimeline({ steps, compact = false }) {
  return (
    <ol className={`timeline ${compact ? "compact" : ""}`}>
      {STEPS.map((s, i) => <StepCard key={s.id} index={i} step={s} state={steps[s.id]} compact={compact} />)}
    </ol>
  );
}
