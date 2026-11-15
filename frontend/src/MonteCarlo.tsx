import { useEffect, useRef, useState } from "react";
import { api, Batch, BatchBody, BatchResults, Disruption, Job, MetricRow, Network, Stat, Trial, TrialSummary } from "./api";
import { jobPolling } from "./Jobs";

const isActive = (x: { status: string }) => x.status === "queued" || x.status === "running";

const LABEL = { queued: "Queued", running: "Running", completed: "Completed", failed: "Failed", cancelled: "Cancelled" } as const;
const BADGE = { queued: "draft", running: "draft", completed: "ok", failed: "bad", cancelled: "archived" } as const;
const newKey = () => (globalThis.crypto?.randomUUID?.() ?? `k${Date.now()}-${Math.random().toString(36).slice(2)}`);

type Kind = "pct" | "money" | "units";
const KIND: Record<string, Kind> = { fill_rate: "pct", service_days: "pct", service_retained: "pct", revenue: "money", gross_profit: "money", operating_profit: "money",
  lost_sales: "units", avg_inventory: "units" };
function fmt(key: string, x: number | null | undefined, signed = false): string {
  if (x == null) return "—";
  const sign = signed && x > 0 ? "+" : "";
  switch (KIND[key] ?? "units") {
    case "pct": return sign + (x * 100).toFixed(1) + (signed ? " pts" : "%");
    case "money": return sign + (x < 0 ? "-$" : "$") + Math.abs(Math.round(x)).toLocaleString();
    default: return sign + x.toFixed(1);
  }
}
const ci = (key: string, s: Stat | { ci: Stat["ci"] }, signed = false) =>
  s.ci.low == null || s.ci.high == null ? "—" : `[${fmt(key, s.ci.low, signed)}, ${fmt(key, s.ci.high, signed)}]`;
const CI_NOTE: Record<string, string> = { insufficient_samples: "needs at least 2 trials", few_samples: "fewer than 10 trials: unreliable", degenerate: "all values identical" };

const METRIC_ORDER = ["fill_rate", "service_days", "lost_sales", "revenue", "gross_profit", "operating_profit", "avg_inventory", "service_retained"];

export function ResultsTables({ results, batch }: { results: BatchResults; batch: Batch }) {
  const paired = results.mode === "paired";
  const rows = METRIC_ORDER.filter((k) => results.metrics[k]).map((k) => [k, results.metrics[k]] as [string, MetricRow]);
  const level = `${Math.round(results.confidence * 100)}%`;
  return (
    <div>
      {results.warnings.length > 0 && <ul className="warn" aria-label="Notes on these results">{results.warnings.map((w) => <li key={w}>{w}</li>)}</ul>}
      <p className="muted">
        {results.trials_completed} of {results.trials_total} trials completed{results.trials_failed ? `, ${results.trials_failed} failed` : ""}
        {results.trials_cancelled ? `, ${results.trials_cancelled} cancelled` : ""}. These are statistics of simulated trials, not proof that one configuration is better:
        the {level} interval describes the sampling variability of the mean (Student t, assuming roughly normal means).
      </p>
      <h3>{paired ? "Treatment (distribution over trials)" : "Distribution over trials"}</h3>
      <div className="tablewrap"><table aria-label="Treatment summary">
        <thead><tr><th>Metric</th><th>n</th><th>Mean</th><th>Median</th><th>SD</th><th>Min</th><th>P5</th><th>P25</th><th>P75</th><th>P95</th><th>Max</th><th>{level} CI of mean</th></tr></thead>
        <tbody>{rows.map(([k, r]) => {
          const t = r.treatment;
          return <tr key={k}><td>{r.label}</td><td>{t.n}</td><td>{fmt(k, t.mean)}</td><td>{fmt(k, t.median)}</td><td>{fmt(k, t.sd)}</td><td>{fmt(k, t.min)}</td>
            <td>{fmt(k, t.p5)}</td><td>{fmt(k, t.p25)}</td><td>{fmt(k, t.p75)}</td><td>{fmt(k, t.p95)}</td><td>{fmt(k, t.max)}</td>
            <td>{ci(k, t)}{t.ci.status !== "ok" && CI_NOTE[t.ci.status] ? <span className="muted"> ({CI_NOTE[t.ci.status]})</span> : null}</td></tr>;
        })}</tbody>
      </table></div>
      {paired && (
        <>
          <h3>Paired difference (treatment − baseline), same seed in both arms</h3>
          {results.pairing_check && <p className="muted">
            Demand matching: {results.pairing_check.identical_total_demand} of {results.pairing_check.pairs} pairs have identical total demand
            {results.pairing_check.engines_differ ? " (the arms use different engines: their demand streams are not matched)" : ""}.
          </p>}
          <div className="tablewrap"><table aria-label="Paired differences">
            <thead><tr><th>Metric</th><th>n pairs</th><th>Baseline mean</th><th>Treatment mean</th><th>Mean difference</th><th>Median difference</th><th>SD of differences</th>
              <th>{level} CI of mean difference</th><th>Treatment better</th></tr></thead>
            <tbody>{rows.filter(([k, r]) => r.paired && k !== "service_retained").map(([k, r]) => {
              const p = r.paired!;
              return <tr key={k}><td>{r.label}</td><td>{p.n}</td><td>{fmt(k, p.mean_baseline)}</td><td>{fmt(k, p.mean_treatment)}</td>
                <td>{fmt(k, p.diff.mean, true)}</td><td>{fmt(k, p.diff.median, true)}</td><td>{fmt(k, p.diff.sd)}</td>
                <td>{ci(k, p.diff, true)}{p.diff.ci.status !== "ok" && CI_NOTE[p.diff.ci.status] ? <span className="muted"> ({CI_NOTE[p.diff.ci.status]})</span> : null}</td>
                <td>{p.fraction_better == null ? "—" : `${(p.fraction_better * 100).toFixed(0)}% (${p.better} better, ${p.worse} worse, ${p.ties} equal)`}</td></tr>;
            })}</tbody>
          </table></div>
        </>
      )}
      <h3>Resilience of the treatment</h3>
      <p className="muted">
        {Object.entries(results.resilience.treatment_outcomes).map(([k, v]) => `${k.replace(/_/g, " ")}: ${v}`).join(" · ") || "no completed trials"}
        {results.resilience.recovery_days.n ? ` · recovery time (recovered trials only): mean ${results.resilience.recovery_days.mean!.toFixed(1)} days, n=${results.resilience.recovery_days.n}` : ""}
      </p>
      <p className="muted">{results.resilience.note}</p>
      {batch.mode === "paired" && batch.engines.baseline !== batch.engines.treatment && (
        <p className="warn" role="note">Baseline engine: {batch.engines.baseline}; treatment engine: {batch.engines.treatment}.</p>
      )}
    </div>
  );
}

function TrialsTable({ batch, trials, onRerun }: { batch: Batch; trials: Trial[]; onRerun: (t: Trial, arm: "treatment" | "baseline") => void }) {
  const paired = batch.mode === "paired";
  return (
    <div className="tablewrap"><table aria-label="Trials">
      <thead><tr><th>Trial</th><th>Seed</th><th>Status</th>{paired && <th>Baseline fill rate</th>}<th>Treatment fill rate</th>{paired && <th>Difference</th>}<th>Attempts</th><th><span className="sr-only">Actions</span></th></tr></thead>
      <tbody>{trials.map((t) => {
        const tr: TrialSummary | undefined = t.result?.treatment, ba = t.result?.baseline ?? undefined;
        return (
          <tr key={t.idx}>
            <td>#{t.idx}</td><td>{t.seed}</td>
            <td><span className={`badge ${BADGE[t.status]}`}>{LABEL[t.status]}</span>{t.error && <div className={t.status === "failed" ? "error-text" : "muted"}>{t.error.message}</div>}</td>
            {paired && <td>{fmt("fill_rate", ba?.fill_rate)}</td>}<td>{fmt("fill_rate", tr?.fill_rate)}</td>
            {paired && <td>{ba?.fill_rate != null && tr?.fill_rate != null ? fmt("fill_rate", tr.fill_rate - ba.fill_rate, true) : "—"}</td>}
            <td>{t.attempts}</td>
            <td>{t.status === "completed" && <>
              <button className="ghost" onClick={() => onRerun(t, "treatment")} aria-label={`Re-run as job, trial ${t.idx}`}>Re-run as job</button>
              {paired && <button className="ghost" onClick={() => onRerun(t, "baseline")} aria-label={`Baseline as job, trial ${t.idx}`}>Baseline as job</button>}
            </>}</td>
          </tr>
        );
      })}</tbody>
    </table></div>
  );
}

/** Configure, submit, monitor and read Monte-Carlo and paired-baseline experiments (PC-08). */
export default function MonteCarloCard({ net, scenarioDisruptions, makeScenario, formError, onJob }: {
  net: Network; scenarioDisruptions: Disruption[]; makeScenario: () => Promise<{ id: number }>; formError: string; onJob: (j: Job) => void;
}) {
  const [mode, setMode] = useState<"monte_carlo" | "paired">("paired");
  const [trials, setTrials] = useState(30);
  const [seedStrategy, setSeedStrategy] = useState<"sequential" | "explicit">("sequential");
  const [baseSeed, setBaseSeed] = useState(1);
  const [explicit, setExplicit] = useState("");
  const [confidence, setConfidence] = useState(0.95);
  const [baseDis, setBaseDis] = useState<"none" | "same">("none");
  const [baseEngine, setBaseEngine] = useState<"same" | "agent" | "legacy">("same");
  const [baseReroute, setBaseReroute] = useState<"same" | "on" | "off">("same");
  const [batches, setBatches] = useState<Batch[]>([]);
  const [selected, setSelected] = useState<number | null>(null);
  const [detail, setDetail] = useState<Batch | null>(null);
  const [trialRows, setTrialRows] = useState<Trial[]>([]);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [pollErr, setPollErr] = useState("");
  const [loadingDetail, setLoadingDetail] = useState(false);
  const submitting = useRef(false);
  const netRef = useRef(net.id);
  netRef.current = net.id;

  useEffect(() => {
    setBatches([]); setSelected(null); setDetail(null); setTrialRows([]); setErr(""); setPollErr("");
    let cancelled = false;
    api.batches(net.id).then((l) => { if (!cancelled) setBatches(l); }).catch((e) => { if (!cancelled) setPollErr(String((e as Error).message)); });
    return () => { cancelled = true; };
  }, [net.id]);

  const loadDetail = async (id: number, quiet = false) => {
    if (!quiet) setLoadingDetail(true);
    try {
      const [b, t] = await Promise.all([api.batch(id), api.batchTrials(id)]);
      if (netRef.current === net.id) { setDetail(b); setTrialRows(t); }
      setPollErr("");
    } catch (e) { setPollErr(String((e as Error).message)); }
    finally { if (!quiet) setLoadingDetail(false); }
  };
  useEffect(() => { if (selected != null) void loadDetail(selected); else { setDetail(null); setTrialRows([]); } }, [selected]);

  const anyActive = batches.some(isActive);
  useEffect(() => {
    if (!anyActive) return;
    let stopped = false;
    const timer = setInterval(async () => {
      try {
        const l = await api.batches(net.id);
        if (stopped) return;
        setBatches(l); setPollErr("");
        if (selected != null) await loadDetail(selected, true);
      } catch (e) { if (!stopped) setPollErr(String((e as Error).message)); }
    }, jobPolling.ms);
    return () => { stopped = true; clearInterval(timer); };
  }, [net.id, anyActive, selected]);

  const upsert = (b: Batch) => setBatches((l) => (l.some((x) => x.id === b.id) ? l.map((x) => (x.id === b.id ? { ...x, ...b, results: undefined } : x)) : [b, ...l]));

  const seedsError = (() => {
    if (!Number.isInteger(trials) || trials < 1 || trials > 500) return "Trials must be a whole number from 1 to 500";
    if (seedStrategy === "sequential") return Number.isInteger(baseSeed) ? "" : "The first seed must be a whole number";
    const parts = explicit.split(/[\s,;]+/).filter(Boolean).map(Number);
    if (parts.length !== trials || parts.some((x) => !Number.isInteger(x))) return `Enter exactly ${trials} whole-number seeds (one per trial), separated by commas`;
    return new Set(parts).size !== parts.length ? "Seeds must all be different: a repeated seed repeats the same random conditions" : "";
  })();

  const submit = async () => {
    if (submitting.current) return;
    submitting.current = true; setBusy(true); setErr("");
    try {
      const sc = await makeScenario();
      const body: BatchBody = { mode, trials, seed_strategy: seedStrategy, confidence };
      if (seedStrategy === "sequential") body.base_seed = baseSeed; else body.seeds = explicit.split(/[\s,;]+/).filter(Boolean).map(Number);
      if (mode === "paired") {
        const policy: Record<string, any> = {};
        if (baseEngine !== "same") policy.engine = baseEngine;
        if (baseReroute !== "same") policy.rerouting = baseReroute === "on";
        body.baseline = { disruptions: baseDis === "same" ? scenarioDisruptions : [], policy };
      }
      const b = await api.submitBatch(sc.id, body, newKey());
      upsert(b); setSelected(b.id);
    } catch (e) { setErr(String((e as Error).message)); }
    finally { submitting.current = false; setBusy(false); }
  };

  const act = async (fn: () => Promise<Batch>) => {
    try { const b = await fn(); upsert(b); if (selected === b.id) await loadDetail(b.id, true); } catch (e) { setErr(String((e as Error).message)); }
  };
  const rerun = async (t: Trial, arm: "treatment" | "baseline") => {
    try { onJob(await api.trialAsJob(detail!.id, t.idx, arm)); } catch (e) { setErr(String((e as Error).message)); }
  };

  return (
    <section className="card" aria-label="Monte Carlo experiments">
      <h2>Monte Carlo experiments</h2>
      <p className="muted">
        Run this scenario over many random seeds to see the spread of outcomes, or pair every seed with a baseline to measure an effect. Each trial uses its own seed;
        paired arms share it. Results are simulated statistics with their uncertainty, not proofs.
      </p>
      {err && <div className="error" role="alert">{err} <button className="ghost" onClick={() => setErr("")} aria-label="Dismiss Monte Carlo error">✕</button></div>}
      <div className="form">
        <label>Experiment
          <select value={mode} onChange={(e) => setMode(e.target.value as "monte_carlo" | "paired")} aria-label="Experiment type">
            <option value="paired">Paired: this scenario vs a baseline (same seeds)</option>
            <option value="monte_carlo">Monte Carlo: this scenario only</option>
          </select></label>
        <label>Trials<input type="number" min={1} max={500} step={1} value={trials} onChange={(e) => setTrials(Number(e.target.value))} aria-label="Number of trials" /></label>
        <label>Seeds
          <select value={seedStrategy} onChange={(e) => setSeedStrategy(e.target.value as "sequential" | "explicit")} aria-label="Seed strategy">
            <option value="sequential">Sequential from a first seed</option>
            <option value="explicit">Explicit list</option>
          </select></label>
        {seedStrategy === "sequential"
          ? <label>First seed<input type="number" step={1} value={baseSeed} onChange={(e) => setBaseSeed(Number(e.target.value))} aria-label="First seed" /></label>
          : <label>Seed list<input value={explicit} onChange={(e) => setExplicit(e.target.value)} placeholder="1, 2, 3, …" aria-label="Seed list" /></label>}
        <label>Confidence level
          <select value={confidence} onChange={(e) => setConfidence(Number(e.target.value))} aria-label="Confidence level">
            <option value={0.9}>90%</option><option value={0.95}>95%</option><option value={0.99}>99%</option>
          </select></label>
      </div>
      {mode === "paired" && (
        <div className="form policy">
          <label>Baseline disruptions
            <select value={baseDis} onChange={(e) => setBaseDis(e.target.value as "none" | "same")} aria-label="Baseline disruptions">
              <option value="none">None (the treatment is this scenario with its disruptions)</option>
              <option value="same">Same as this scenario (compare strategies)</option>
            </select></label>
          <label>Baseline simulator
            <select value={baseEngine} onChange={(e) => setBaseEngine(e.target.value as "same" | "agent" | "legacy")} aria-label="Baseline simulator">
              <option value="same">Same as this scenario</option><option value="agent">Agent</option><option value="legacy">Legacy (different assumptions)</option>
            </select></label>
          <label>Baseline rerouting
            <select value={baseReroute} onChange={(e) => setBaseReroute(e.target.value as "same" | "on" | "off")} aria-label="Baseline rerouting">
              <option value="same">Same as this scenario</option><option value="on">On</option><option value="off">Off</option>
            </select></label>
        </div>
      )}
      {mode === "paired" && baseEngine !== "same" && <p className="warn" role="note">Comparing different engines compares their operating assumptions, not only decision quality, and their random demand streams are not matched.</p>}
      <div className="row">
        <button className="primary" onClick={submit} disabled={busy || !!formError || !!seedsError || !net.ready}>{busy ? "Submitting…" : "▶ Run experiment"}</button>
        {(formError || seedsError) && <span className="muted">{formError || seedsError}</span>}
      </div>

      {pollErr && <p className="warn" role="status">Could not refresh Monte Carlo status ({pollErr}). Trying again…</p>}
      {batches.length > 0 && (
        <div className="tablewrap"><table aria-label="Monte Carlo batches">
          <thead><tr><th>Batch</th><th>Type</th><th>Scenario</th><th>Engine</th><th>Status</th><th>Progress</th><th><span className="sr-only">Actions</span></th></tr></thead>
          <tbody>{batches.slice(0, 8).map((b) => (
            <tr key={b.id} aria-selected={b.id === selected}>
              <td>#{b.id}</td><td>{b.mode === "paired" ? "Paired" : "Monte Carlo"}</td><td>{b.name || b.scenario_name}</td>
              <td>{b.engines.baseline && b.engines.baseline !== b.engines.treatment ? `${b.engines.baseline} vs ${b.engines.treatment}` : b.engines.treatment}</td>
              <td><span className={`badge ${BADGE[b.status]}`}>{LABEL[b.status]}</span>{b.status === "running" && b.cancel_requested && <span className="muted"> cancelling…</span>}</td>
              <td><progress aria-label={`Batch ${b.id} progress`} value={b.progress.finished} max={Math.max(1, b.progress.total)} />{" "}
                <span className="muted">{b.progress.completed} of {b.progress.total} trials{b.progress.failed ? `, ${b.progress.failed} failed` : ""}{b.progress.cancelled ? `, ${b.progress.cancelled} cancelled` : ""}</span></td>
              <td>
                <button className="ghost" onClick={() => setSelected(b.id)}>View batch {b.id}</button>
                {isActive(b) && <button className="ghost" onClick={() => act(() => api.cancelBatch(b.id))} disabled={b.cancel_requested}>Cancel batch {b.id}</button>}
                {b.progress.failed > 0 && !b.cancel_requested &&
                  <button className="ghost" onClick={() => act(() => api.retryFailedTrials(b.id))}>Retry failed trials of batch {b.id}</button>}
              </td>
            </tr>
          ))}</tbody>
        </table></div>
      )}

      {selected != null && loadingDetail && !detail && <p className="muted">Loading batch #{selected}…</p>}
      {detail && detail.id === selected && (
        <div>
          <h3>Batch #{detail.id} — {detail.name || detail.scenario_name}</h3>
          <p className="muted">
            {detail.mode === "paired" ? "Paired experiment" : "Monte Carlo"} · {detail.n_trials} trials · seeds {detail.seed_strategy === "sequential" ? `${detail.base_seed}…${(detail.base_seed ?? 0) + detail.n_trials - 1}` : "explicit"}
            {" · "}status {LABEL[detail.status].toLowerCase()}
          </p>
          {detail.error && <div className="error-text" role="status">{detail.error.message}</div>}
          {detail.results && detail.results.trials_completed > 0 && <ResultsTables results={detail.results} batch={detail} />}
          {detail.results && detail.results.trials_completed === 0 && (
            <p className="muted">No trial has completed yet: {detail.progress.completed} of {detail.progress.total} trials completed, so there are no statistics to show.</p>
          )}
          <h3>Trials</h3>
          <TrialsTable batch={detail} trials={trialRows} onRerun={rerun} />
        </div>
      )}
    </section>
  );
}
