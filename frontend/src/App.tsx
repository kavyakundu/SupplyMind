import { useEffect, useMemo, useRef, useState } from "react";
import { CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { api, CompareResult, Decision, Disruption, EventT, Job, LaneT, Metrics, Network, NodeT, Run, RunScenario, RunSummary } from "./api";
import Graph from "./Graph";
import { isActive, JobsCard, jobPolling } from "./Jobs";
import MonteCarloCard from "./MonteCarlo";

const DIS_TYPES: Record<string, { label: string; unit: string; def: number; targets: string[] | null; allLabel: string }> = {
  supplier_outage: { label: "Supplier outage", unit: "", def: 1, targets: ["supplier"], allLabel: "All suppliers" },
  demand_spike: { label: "Demand spike", unit: "× demand", def: 2, targets: ["retailer"], allLabel: "All retailers" },
  transport_delay: { label: "Transport delay", unit: "extra days", def: 3, targets: null, allLabel: "All lanes" },
  capacity_loss: { label: "Capacity loss", unit: "fraction remaining (0–1)", def: 0.4, targets: null, allLabel: "All nodes" },
};
const EVENT_TYPES = ["", "ORDER_PLACED", "ORDER_ACCEPTED", "ORDER_PARTIAL", "ORDER_REJECTED", "STATUS_UPDATE", "OUTAGE_DETECTED",
  "ORDER_WRITTEN_OFF", "EXPEDITED", "DELIVERY_REFUSED", "ORDER_CANCELLED", "ORDER_BLOCKED", "SHIPMENT_SENT", "SHIPMENT_RECEIVED",
  "PRODUCTION", "STOCKOUT", "SUPPLIER_SWITCH", "DISRUPTION_START", "DISRUPTION_END"];
const EVENT_LIMIT = 500;

const pct = (x: number | null | undefined) => (x == null ? "—" : (x * 100).toFixed(1) + "%");
const money = (x: number) => "$" + Math.round(x).toLocaleString();

export function describeDisruption(d: Disruption): string {
  const t = DIS_TYPES[d.type]?.label ?? d.type;
  const mag = d.type === "supplier_outage" ? (d.magnitude < 1 ? ` (${Math.round(d.magnitude * 100)}% capacity lost)` : "")
    : d.type === "demand_spike" ? ` ×${d.magnitude}` : d.type === "transport_delay" ? ` +${d.magnitude}d` : ` (${Math.round(d.magnitude * 100)}% left)`;
  return `${t} ${d.target ?? "all"} · day ${d.start}–${d.start + d.duration}${mag}${d.ramp ? ` · ramp ${d.ramp}d` : ""}`;
}
export function describePolicy(p: Record<string, any>): string {
  if (p.engine !== "agent") return `legacy engine (omniscient)${p.rerouting === false ? " · no rerouting" : ""}`;
  return [`agent engine`, p.replenishment ?? "base_stock", `failure signals: ${p.outage_signalling ?? "explicit"}${(p.outage_signalling ?? "explicit") === "explicit" ? ` (${p.status_delay ?? 2}d lag)` : ""}`,
    `trust: ${p.learning ?? "observed"}`, p.rerouting === false ? "no rerouting" : "reroutes", p.expedite === false ? "no expedite" : "expedite"].join(" · ");
}
export function Setup({ scenario }: { scenario: { disruptions: Disruption[]; policy: Record<string, any> } }) {
  return (
    <div className="setup">
      <div><b>Disruptions:</b> {scenario.disruptions.length ? scenario.disruptions.map(describeDisruption).join(" · ") : "none (baseline)"}</div>
      <div><b>Policy:</b> {describePolicy(scenario.policy ?? {})}</div>
    </div>
  );
}

/** One idempotency key per click: a repeated request (a retry after a network error) cannot queue the same run twice. */
const newKey = () => (globalThis.crypto?.randomUUID?.() ?? `k${Date.now()}-${Math.random().toString(36).slice(2)}`);

export interface RunRec { run: RunSummary; scenario: RunScenario }
/** What the run view needs to draw a network: nodes and lanes (a live Network or a run's frozen snapshot). */
export type Topology = { nodes: NodeT[]; lanes: LaneT[] };

export default function App({ shell = false, networkId = null }: { shell?: boolean; networkId?: number | null } = {}) {
  const [networks, setNetworks] = useState<Network[]>([]);
  const [netId, setNetId] = useState<number | null>(null);
  const [loadingNets, setLoadingNets] = useState(true);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [runs, setRuns] = useState<RunRec[]>([]);
  const [activeRun, setActiveRun] = useState<number | null>(null);
  const [fullRuns, setFullRuns] = useState<Record<number, Run>>({});
  const [loadingRun, setLoadingRun] = useState(false);
  const [compare, setCompare] = useState<CompareResult | null>(null);
  const [picked, setPicked] = useState<number[]>([]);
  const [jobs, setJobs] = useState<Job[]>([]);
  const [jobsError, setJobsError] = useState("");
  const watched = useRef<Set<number>>(new Set());          // jobs submitted from this screen: their run opens when they finish
  const adopting = useRef<Set<number>>(new Set());
  const live = useRef({ netId: null as number | null, runIds: new Set<number>() });

  // scenario form
  const [name, setName] = useState("Scenario 1");
  const [horizon, setHorizon] = useState(120);
  const [seed, setSeed] = useState(1);
  const [rerouting, setRerouting] = useState(true);
  const [engine, setEngine] = useState<"agent" | "legacy">("agent");
  const [replen, setReplen] = useState("base_stock");
  const [signalling, setSignalling] = useState("explicit");
  const [statusDelay, setStatusDelay] = useState(2);
  const [learning, setLearning] = useState("observed");
  const [expedite, setExpedite] = useState(true);
  const [dis, setDis] = useState<Disruption[]>([]);

  const net = networks.find((n) => n.id === netId) ?? null;
  live.current.netId = netId;
  live.current.runIds = new Set(runs.map((r) => r.run.id));
  const rec = runs.find((r) => r.run.id === activeRun) ?? null;
  const full = activeRun != null ? fullRuns[activeRun] : undefined;

  const guard = async (fn: () => Promise<void>) => {
    setBusy(true); setError("");
    try { await fn(); } catch (e) { setError(String((e as Error).message)); } finally { setBusy(false); }
  };

  useEffect(() => {
    (async () => {
      try {
        const list = await api.networks();
        setNetworks(list);
        if (list.length) setNetId(list.some((n) => n.id === networkId) ? networkId : list[0].id);
      } catch (e) { setError("Could not load networks: " + (e as Error).message); }
      finally { setLoadingNets(false); }
    })();
  }, []);

  // load persisted run history whenever the network changes (runs survive page reloads)
  useEffect(() => {
    setRuns([]); setActiveRun(null); setCompare(null); setPicked([]); setDis([]);
    if (netId == null) return;
    let cancelled = false;
    (async () => {
      try {
        const rs = await api.networkRuns(netId);
        // each run carries the scenario it ran with (immutable snapshot); live scenario rows are only a fallback for runs without one
        const fallback = rs.some((r) => !r.scenario) ? new Map((await api.scenarios(netId)).map((s) => [s.id, s] as const)) : new Map();
        if (cancelled) return;
        const recs = rs.flatMap((r) => { const sc = r.scenario ?? fallback.get(r.scenario_id); return sc ? [{ run: r, scenario: sc }] : []; });
        setRuns(recs);
        if (recs.length) setName(`Scenario ${recs.length + 1}`);
      } catch (e) { if (!cancelled) setError("Could not load run history: " + (e as Error).message); }
    })();
    return () => { cancelled = true; };
  }, [netId]);

  // background jobs of this network: loaded from the server, so they are still here after a reload or after leaving the page
  useEffect(() => {
    setJobs([]); setJobsError("");
    if (netId == null) return;
    let cancelled = false;
    api.jobs(netId).then((l) => { if (!cancelled) setJobs(l); }).catch((e) => { if (!cancelled) setJobsError(String((e as Error).message)); });
    return () => { cancelled = true; };
  }, [netId]);

  /** A job that finished while we were watching: show its run like any other run. */
  const adoptRun = (job: Job) => {
    if (job.run_id == null || live.current.runIds.has(job.run_id) || adopting.current.has(job.run_id)) return;
    const rid = job.run_id;
    adopting.current.add(rid);
    api.run(rid).then((run) => {
      adopting.current.delete(rid);
      if (!run.scenario || live.current.netId !== job.network_id) return;
      setFullRuns((m) => ({ ...m, [run.id]: run }));
      setRuns((r) => (r.some((x) => x.run.id === run.id) ? r : [{ run, scenario: run.scenario! }, ...r]));
      if (watched.current.has(job.id)) setActiveRun(run.id);
    }).catch((e) => { adopting.current.delete(rid); setError("Could not load the result of job #" + job.id + ": " + (e as Error).message); });
  };

  const anyActive = jobs.some(isActive);
  useEffect(() => {
    if (netId == null || !anyActive) return;
    let stopped = false;
    const timer = setInterval(async () => {
      try {
        const list = await api.jobs(netId);
        if (stopped) return;
        setJobs(list); setJobsError("");
        list.filter((j) => j.status === "completed").forEach(adoptRun);
      } catch (e) { if (!stopped) setJobsError(String((e as Error).message)); }
    }, jobPolling.ms);
    return () => { stopped = true; clearInterval(timer); };
  }, [netId, anyActive]);

  const upsertJob = (j: Job) => setJobs((l) => (l.some((x) => x.id === j.id) ? l.map((x) => (x.id === j.id ? j : x)) : [j, ...l]));
  const cancelJob = async (j: Job) => { try { upsertJob(await api.cancelJob(j.id)); } catch (e) { setError(String((e as Error).message)); } };
  const retryJob = async (j: Job) => {
    try { const n = await api.retryJob(j.id); watched.current.add(n.id); upsertJob(n); } catch (e) { setError(String((e as Error).message)); }
  };

  // fetch the full run (with time series) for the active run
  useEffect(() => {
    if (activeRun == null || fullRuns[activeRun]) return;
    let cancelled = false;
    setLoadingRun(true);
    api.run(activeRun)
      .then((r) => { if (!cancelled) setFullRuns((m) => ({ ...m, [r.id]: r })); })
      .catch((e) => { if (!cancelled) setError("Could not load run: " + (e as Error).message); })
      .finally(() => { if (!cancelled) setLoadingRun(false); });
    return () => { cancelled = true; };
  }, [activeRun, fullRuns]);

  const loadTemplate = () => guard(async () => {
    const n = await api.fromTemplate("four_tier");
    setNetworks((l) => [n, ...l]); setNetId(n.id);
  });

  const addDisruption = () => setDis((d) => [...d, { type: "supplier_outage", start: 20, duration: 30, target: net?.nodes.find((n) => n.type === "supplier")?.key ?? null, magnitude: 1, ramp: 0 }]);
  const updDis = (i: number, patch: Partial<Disruption>) => setDis((d) => d.map((x, j) => (j === i ? { ...x, ...patch } : x)));

  const formError = (() => {
    if (!name.trim()) return "Scenario name is required";
    if (!Number.isInteger(horizon) || horizon < 1 || horizon > 1000) return "Horizon must be a whole number from 1 to 1000";
    if (!Number.isInteger(seed)) return "Seed must be a whole number";
    if (engine === "agent" && (!Number.isInteger(statusDelay) || statusDelay < 1 || statusDelay > 60)) return "Status delay must be a whole number of days from 1 to 60";
    for (const [i, d] of dis.entries()) {
      if (!Number.isInteger(d.start) || d.start < 0) return `Disruption ${i + 1}: start must be a whole number ≥ 0`;
      if (d.start >= horizon) return `Disruption ${i + 1}: starts on day ${d.start}, after the horizon (${horizon} days)`;
      if (!Number.isInteger(d.duration) || d.duration < 1) return `Disruption ${i + 1}: duration must be ≥ 1 day`;
      if (!Number.isFinite(d.magnitude) || d.magnitude < 0) return `Disruption ${i + 1}: magnitude must be ≥ 0`;
      if ((d.type === "capacity_loss" || d.type === "supplier_outage") && d.magnitude > 1) return `Disruption ${i + 1}: capacity fraction must be between 0 and 1`;
      if (!Number.isInteger(d.ramp ?? 0) || (d.ramp ?? 0) < 0) return `Disruption ${i + 1}: ramp must be a whole number ≥ 0`;
    }
    return "";
  })();

  const submitting = useRef(false);                          // a double click can fire twice before the button is disabled
  const runScenario = () => net && !submitting.current && guard(async () => {
    submitting.current = true;
    try { await submitJobFor(net); } finally { submitting.current = false; }
  });
  const createScenarioFromForm = (net: Network) => api.createScenario({ network_id: net.id, name, horizon, seed, disruptions: dis,
    policy: engine === "agent"
      ? { engine, rerouting, replenishment: replen, outage_signalling: signalling, status_delay: statusDelay, learning, expedite }
      : { engine, rerouting } });
  const submitJobFor = async (net: Network) => {
    const sc = await createScenarioFromForm(net);
    const job = await api.submitJob(sc.id, newKey());          // queued on the server; the run appears when the job completes
    watched.current.add(job.id);
    upsertJob(job);
    setName(`Scenario ${runs.length + jobs.length + 2}`);
  };

  const doCompare = () => guard(async () => { setCompare(null); setCompare(await api.compare(picked)); });
  const togglePick = (id: number) => { setCompare(null); setPicked((p) => (p.includes(id) ? p.filter((x) => x !== id) : [...p, id])); };

  const Wrap = shell ? "div" : "main";
  return (
    <Wrap className={shell ? undefined : "app"}>
      {!shell && <header>
        <h1>SupplyMind</h1>
        <span className="sub">Multi-agent supply chain simulation</span>
      </header>}
      {error && <div className="error" role="alert">{error} <button className="ghost" onClick={() => setError("")} aria-label="Dismiss error">✕</button></div>}

      <section className="card">
        <div className="row">
          <h2>Network</h2>
          <select value={netId ?? ""} onChange={(e) => setNetId(Number(e.target.value))} aria-label="Select network" disabled={loadingNets}>
            {loadingNets && <option value="">Loading…</option>}
            {!loadingNets && networks.length === 0 && <option value="">No networks yet</option>}
            {networks.map((n) => <option key={n.id} value={n.id}>{n.name} (#{n.id})</option>)}
          </select>
          <button onClick={loadTemplate} disabled={busy}>+ Load sample network</button>
        </div>
        {net ? <Graph nodes={net.nodes} lanes={net.lanes} /> : <p className="muted">{loadingNets ? "Loading networks…" : "Load the sample network to begin."}</p>}
        {net && <p className="muted">{net.description}</p>}
      </section>

      {net && (
        <section className="card">
          <h2>Scenario builder</h2>
          <div className="form">
            <label>Name<input value={name} onChange={(e) => setName(e.target.value)} /></label>
            <label>Horizon (days)<input type="number" min={1} max={1000} step={1} value={horizon} onChange={(e) => setHorizon(Number(e.target.value))} /></label>
            <label>Seed<input type="number" step={1} value={seed} onChange={(e) => setSeed(Number(e.target.value))} /></label>
            <label className="check"><input type="checkbox" checked={rerouting} onChange={(e) => setRerouting(e.target.checked)} /> Re-source around failed suppliers</label>
          </div>
          <div className="form policy">
            <label>Engine
              <select value={engine} onChange={(e) => setEngine(e.target.value as "agent" | "legacy")} aria-label="Engine">
                <option value="agent">Agent (independent agents, messages)</option>
                <option value="legacy">Legacy (reference: central rules, single source)</option>
              </select></label>
            {engine === "agent" && <>
              <label>Replenishment
                <select value={replen} onChange={(e) => setReplen(e.target.value)} aria-label="Replenishment policy">
                  <option value="base_stock">Forecast base-stock (smoothed)</option>
                  <option value="s_S">(s,S) reorder point</option>
                </select></label>
              <label>Supplier failure signalling
                <select value={signalling} onChange={(e) => setSignalling(e.target.value)} aria-label="Failure signalling">
                  <option value="explicit">Explicit (rejections + status updates)</option>
                  <option value="silent">Silent (buyers must infer from time-outs)</option>
                </select></label>
              <label>Status update lag (days)<input type="number" min={1} max={60} step={1} value={statusDelay} disabled={signalling === "silent"} onChange={(e) => setStatusDelay(Number(e.target.value))} /></label>
              <label>Supplier trust
                <select value={learning} onChange={(e) => setLearning(e.target.value)} aria-label="Supplier trust">
                  <option value="observed">Learn from observed performance</option>
                  <option value="advertised">Trust advertised reliability</option>
                </select></label>
              <label className="check"><input type="checkbox" checked={expedite} onChange={(e) => setExpedite(e.target.checked)} /> Logistics may expedite late shipments</label>
            </>}
          </div>
          {dis.map((d, i) => {
            const meta = DIS_TYPES[d.type];
            const targets = net.nodes.filter((n) => !meta.targets || meta.targets.includes(n.type));
            return (
              <div className="dis" key={i}>
                <select value={d.type} onChange={(e) => updDis(i, { type: e.target.value, magnitude: DIS_TYPES[e.target.value].def, target: null })} aria-label="Disruption type">
                  {Object.entries(DIS_TYPES).map(([k, v]) => <option key={k} value={k}>{v.label}</option>)}
                </select>
                <select value={d.target ?? ""} onChange={(e) => updDis(i, { target: e.target.value || null })} aria-label="Target node">
                  <option value="">{meta.allLabel}</option>
                  {targets.map((n) => <option key={n.key} value={n.key}>{n.key} · {n.name}</option>)}
                </select>
                <label>start day<input type="number" min={0} step={1} value={d.start} onChange={(e) => updDis(i, { start: Number(e.target.value) })} /></label>
                <label>days<input type="number" min={1} step={1} value={d.duration} onChange={(e) => updDis(i, { duration: Number(e.target.value) })} /></label>
                {(d.type !== "supplier_outage" || engine === "agent") && (
                  <label>{d.type === "supplier_outage" ? "capacity lost (0–1)" : meta.unit}<input type="number" step="0.1" min={0} max={d.type === "capacity_loss" || d.type === "supplier_outage" ? 1 : undefined} value={d.magnitude} onChange={(e) => updDis(i, { magnitude: Number(e.target.value) })} /></label>
                )}
                {engine === "agent" && <label>ramp (days)<input type="number" min={0} step={1} value={d.ramp ?? 0} onChange={(e) => updDis(i, { ramp: Number(e.target.value) })} /></label>}
                <button className="ghost" onClick={() => setDis((x) => x.filter((_, j) => j !== i))} aria-label="Remove disruption">✕</button>
              </div>
            );
          })}
          {formError && <p className="warn" role="status">{formError}</p>}
          {engine === "legacy" && (net.legacy_engine_warnings?.length ?? 0) > 0 && (
            <div className="warn legacy-warning" role="note" aria-label="Legacy engine limitation">
              <b>The legacy engine is a reference model and is limited on this network.</b>
              <ul>{net.legacy_engine_warnings!.map((w) => <li key={w.tier}>{w.message}</li>)}</ul>
            </div>
          )}
          {!net.ready && (
            <p className="warn" role="status">
              This network is not ready to simulate: {net.issues.filter((i) => i.severity === "error").map((i) => i.message).join("; ") || "it has unresolved problems"}.
              {shell && <> <a href={`#/networks/${net.id}`}>Fix it in the designer</a>.</>}
            </p>
          )}
          <div className="row">
            <button className="ghost" onClick={addDisruption}>+ Add disruption</button>
            <button className="primary" onClick={runScenario} disabled={busy || !!formError || !net.ready}>{busy ? "Starting…" : "▶ Run simulation"}</button>
          </div>
        </section>
      )}

      {jobs.length > 0 && <JobsCard jobs={jobs.slice(0, 8)} refreshError={jobsError} onCancel={cancelJob} onRetry={retryJob}
        onOpen={setActiveRun} runIds={live.current.runIds} />}

      {net && <MonteCarloCard net={net} scenarioDisruptions={dis} formError={formError}
        makeScenario={() => createScenarioFromForm(net)} onJob={(j) => { watched.current.add(j.id); upsertJob(j); }} />}

      {runs.length > 0 && <RunsCard runs={runs} activeRun={activeRun} picked={picked} onToggle={togglePick} onView={setActiveRun}
        onCompare={doCompare} compare={compare} busy={busy} />}

      {rec && loadingRun && !full && <section className="card"><p className="muted">Loading run #{rec.run.id}…</p></section>}
      {rec && full && <RunView key={full.id} run={full} scenario={full.network?.scenario ?? rec.scenario} net={full.network ?? net ?? { nodes: [], lanes: [] }} />}
    </Wrap>
  );
}

export function RunsCard({ runs, activeRun, picked, onToggle, onView, onCompare, compare, busy }: {
  runs: RunRec[]; activeRun: number | null; picked: number[]; onToggle: (id: number) => void; onView: (id: number) => void;
  onCompare: () => void; compare: CompareResult | null; busy: boolean;
}) {
  return (
    <section className="card">
      <div className="row">
        <h2>Runs</h2>
        <button onClick={onCompare} disabled={picked.length < 2 || busy}>Compare selected ({picked.length})</button>
      </div>
      <div className="tablewrap"><table>
        <thead><tr><th><span className="sr-only">Select for comparison</span></th><th>Run</th><th>Scenario</th><th>Setup</th><th>Seed</th><th>Fill rate</th><th>Lost sales</th><th>Operating cost</th><th>Resilience</th><th><span className="sr-only">Open</span></th></tr></thead>
        <tbody>
          {runs.map(({ run, scenario }) => (
            <tr key={run.id} className={run.id === activeRun ? "sel" : ""}>
              <td><input type="checkbox" checked={picked.includes(run.id)} onChange={() => onToggle(run.id)} aria-label={`Select run ${run.id}`} /></td>
              <td>#{run.id}</td><td>{scenario.name}</td><td className="setup-cell"><Setup scenario={scenario} /></td><td>{scenario.seed}</td>
              <td>{pct(run.metrics.fill_rate)}</td><td>{run.metrics.lost_sales}</td>
              <td>{money(run.metrics.costs.operating)}</td><td>{run.metrics.resilience.score.toFixed(2)}</td>
              <td><button className="ghost" onClick={() => onView(run.id)}>View</button></td>
            </tr>
          ))}
        </tbody>
      </table></div>
      {compare && <CompareView result={compare} />}
    </section>
  );
}

function Kpi({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return <div className="kpi"><div className="kv">{value}</div><div className="kl">{label}</div>{hint && <div className="kh">{hint}</div>}</div>;
}

export function RunView({ run, scenario, net }: { run: Run; scenario: RunScenario; net: Topology }) {
  const m = run.metrics;
  const [day, setDay] = useState(0);
  const [selected, setSelected] = useState<string | null>(null);
  const [etype, setEtype] = useState("");
  const [events, setEvents] = useState<EventT[]>([]);
  const [evLoading, setEvLoading] = useState(true);
  const [evError, setEvError] = useState("");

  useEffect(() => {
    const q: Record<string, string> = {};
    if (etype) q.type = etype;
    if (selected) q.node = selected;
    let cancelled = false;
    setEvLoading(true); setEvError("");
    api.events(run.id, q)
      .then((e) => { if (!cancelled) setEvents(e); })
      .catch((e) => { if (!cancelled) { setEvents([]); setEvError(String(e.message)); } })
      .finally(() => { if (!cancelled) setEvLoading(false); });
    return () => { cancelled = true; };
  }, [run.id, etype, selected]);

  const down = useMemo(() => {
    const s = new Set<string>();
    scenario.disruptions.forEach((d) => {
      if (d.type !== "supplier_outage" || day < d.start || day >= d.start + d.duration) return;
      if (d.target) s.add(d.target);
      else net.nodes.filter((n) => n.type === "supplier").forEach((n) => s.add(n.key));
    });
    return s;
  }, [scenario, day, net]);

  const row = run.timeseries[Math.min(day, run.timeseries.length - 1)];
  const c = m.costs;
  const res = m.resilience;

  return (
    <section className="card">
      <h2>Run #{run.id} — {scenario.name} <span className="muted">(seed {scenario.seed}, {scenario.horizon} days, {run.duration_ms} ms)</span></h2>
      <Setup scenario={scenario} />
      {run.network && (
        <p className="muted snapshot-note">
          Network “{run.network.name}” as it was when this run executed ({new Date(run.network.captured_at).toLocaleString()}).
          Later edits to the network do not change this run.
          {run.network.reconstructed && " This run predates stored snapshots; its network was reconstructed when history was first frozen."}
        </p>
      )}
      <div className="kpis">
        <Kpi label="Fill rate" value={pct(m.fill_rate)} hint={`${m.lost_sales} of ${m.total_demand} units lost`} />
        <Kpi label="Stockout events" value={String(m.stockout_days)} hint="retailer-days with lost sales" />
        <Kpi label="Avg inventory" value={String(m.avg_inventory)} hint="units on hand, non-supplier nodes" />
        <Kpi label="Operating cost" value={money(c.operating)} hint={`holding+transport+stockout · purchases ${money(c.purchase)}`} />
        {m.gross_profit != null && m.engine === "agent" && <Kpi label="Gross profit" value={money(m.gross_profit)} hint={`revenue ${money(m.revenue ?? 0)}`} />}
        {m.information && <Kpi label="Detection lag" value={m.information.avg_detection_lag == null ? "—" : `${m.information.avg_detection_lag}d`} hint={`${m.information.false_suspicions} false · ${m.information.never_detected} missed`} />}
        <Kpi label="Resilience" value={res.score.toFixed(2)} hint={res.recovery_days == null ? "recovery not observable in horizon" : res.recovered ? `recovered in ${res.recovery_days}d · window fill ${pct(res.impact_window_fill_rate)}` : `NOT recovered · window fill ${pct(res.impact_window_fill_rate)}`} />
      </div>

      <h3>Event propagation — day {day}</h3>
      <input type="range" min={0} max={run.timeseries.length - 1} value={day} onChange={(e) => setDay(Number(e.target.value))} aria-label="Simulation day" className="slider" />
      <Graph nodes={net.nodes} lanes={net.lanes} inventory={row.inventory_by_node} down={down} selected={selected} onSelect={setSelected} />
      <p className="muted">Node numbers show end-of-day on-hand stock; click a node to filter the event feed. Faded "DOWN" = supplier outage; red outline = down or retailer at zero stock.</p>

      <div className="charts">
        <div>
          <h3>Daily fill rate</h3>
          <ResponsiveContainer width="100%" height={220}>
            <LineChart data={run.timeseries}><CartesianGrid strokeDasharray="3 3" /><XAxis dataKey="day" /><YAxis domain={[0, 1]} /><Tooltip />
              <Line dataKey="fill_rate" stroke="#0ea5e9" dot={false} isAnimationActive={false} /></LineChart>
          </ResponsiveContainer>
        </div>
        <div>
          <h3>Network inventory & backlog</h3>
          <ResponsiveContainer width="100%" height={220}>
            <LineChart data={run.timeseries}><CartesianGrid strokeDasharray="3 3" /><XAxis dataKey="day" /><YAxis /><Tooltip /><Legend />
              <Line dataKey="inventory" stroke="#14b8a6" dot={false} isAnimationActive={false} />
              <Line dataKey="backlog" stroke="#f59e0b" dot={false} isAnimationActive={false} /></LineChart>
          </ResponsiveContainer>
        </div>
      </div>

      <h3>Supplier delivery performance</h3>
      <div className="tablewrap"><table><thead><tr><th>Supplier</th><th>Shipments</th><th>On time (units)</th><th>Orders cancelled (units)</th><th>Acceptance</th></tr></thead>
        <tbody>{Object.entries(m.supplier_reliability).map(([k, v]) => <tr key={k}><td>{k}</td><td>{v.shipments}</td><td>{pct(v.on_time_units_pct)}</td><td>{v.cancelled_orders} ({v.cancelled_units})</td><td>{pct(v.acceptance_rate)}</td></tr>)}</tbody></table></div>
      {m.engine === "agent" && <AgentPanels m={m} net={net} />}
      {m.engine === "agent" && <DecisionTrace runId={run.id} m={m} net={net} selected={selected} onSelect={setSelected} day={day} />}
      <p className="muted">On time = arrived by the supplier's promised date (queue position + capacity + lane lead time), so outages, capacity limits and transport delays all count as late.</p>

      <div className="row">
        <h3>Agent decisions & events {selected && <span className="chip">{selected}</span>}</h3>
        <select value={etype} onChange={(e) => setEtype(e.target.value)} aria-label="Event type filter">
          {EVENT_TYPES.map((t) => <option key={t} value={t}>{t || "All events"}</option>)}
        </select>
      </div>
      <div className="feed" aria-busy={evLoading} role="region" aria-label="Event feed" tabIndex={0}>
        {evLoading && <p className="muted pad">Loading events…</p>}
        {!evLoading && evError && <p className="warn pad" role="alert">Could not load events: {evError}</p>}
        {!evLoading && !evError && events.length === 0 && <p className="muted pad">No events match this filter.</p>}
        {!evLoading && events.map((e, i) => (
          <div key={i} className={`ev ev-${e.type}`}>
            <span className="d">d{e.day}</span><span className="t">{e.type}</span>
            <span className="n">{e.node}{e.target ? ` → ${e.target}` : ""}{e.qty ? ` · ${e.qty}` : ""}</span>
            <span className="r">{e.reason}</span>
          </div>
        ))}
      </div>
      {!evLoading && events.length >= EVENT_LIMIT && <p className="muted">Showing the first {EVENT_LIMIT} matching events — filter by type or node to narrow down.</p>}
    </section>
  );
}

export function CompareView({ result }: { result: CompareResult }) {
  const { rows, warnings } = result;
  const keys: [string, string, (x: number) => string, boolean][] = [
    ["fill_rate", "Fill rate", pct, true], ["lost_sales", "Lost sales", String, false], ["stockout_days", "Stockout events", String, false],
    ["avg_inventory", "Avg inventory", String, false], ["operating_cost", "Operating cost", money, false],
    ["total_cost", "Total cost (incl. purchases)", money, false], ["gross_profit", "Gross profit (agent engine)", money, false],
    ["resilience", "Resilience", (x) => x.toFixed(2), false],
  ];
  const colors = ["#0ea5e9", "#ec4899", "#14b8a6", "#f59e0b", "#8b5cf6"];
  const len = rows[0].timeseries.length;
  const data = Array.from({ length: len }, (_, i) => Object.fromEntries([["day", i], ...rows.map((r) => [`#${r.run_id}`, r.timeseries[i]?.fill_rate])]));
  const fmtDelta = (k: string, v: number) => (v > 0 ? "+" : "") + (k === "fill_rate" ? (v * 100).toFixed(1) + " pp" : Math.abs(v) >= 100 ? Math.round(v).toLocaleString() : v);
  return (
    <div>
      <h3>Scenario comparison (Δ vs first selected)</h3>
      {warnings.map((w, i) => <p key={i} className="warn" role="status">⚠ {w}</p>)}
      <div className="tablewrap"><table>
        <thead><tr><th>Metric</th>{rows.map((r) => <th key={r.run_id}>#{r.run_id} {r.scenario}</th>)}</tr></thead>
        <tbody>
          <tr className="setup-row"><td>Disruptions</td>{rows.map((r) => <td key={r.run_id}>{r.disruptions.length ? r.disruptions.map(describeDisruption).join("; ") : "none"}</td>)}</tr>
          <tr className="setup-row"><td>Policy</td>{rows.map((r) => <td key={r.run_id}>{describePolicy(r.policy ?? {})} · seed {r.seed}</td>)}</tr>
          {keys.map(([k, label, f]) => (
          <tr key={k}><td>{label}</td>{rows.map((r, i) => (
            <td key={r.run_id}>{f(r.metrics[k])}{i > 0 && <span className={r.delta_vs_first[k] === 0 ? "muted" : "delta"}> ({fmtDelta(k, r.delta_vs_first[k])})</span>}</td>
          ))}</tr>))}
        </tbody>
      </table></div>
      <h3>Daily fill rate</h3>
      <ResponsiveContainer width="100%" height={240}>
        <LineChart data={data}><CartesianGrid strokeDasharray="3 3" /><XAxis dataKey="day" /><YAxis domain={[0, 1]} /><Tooltip /><Legend />
          {rows.map((r, i) => <Line key={r.run_id} dataKey={`#${r.run_id}`} stroke={colors[i % colors.length]} dot={false} isAnimationActive={false} />)}
        </LineChart>
      </ResponsiveContainer>
    </div>
  );
}


export function AgentPanels({ m, net }: { m: Metrics; net: Topology }) {
  const info = m.information;
  const truth = Object.fromEntries(net.nodes.map((n) => [n.key, n]));
  const buyers = Object.entries(m.agents ?? {}).filter(([, a]) => a.beliefs && Object.keys(a.beliefs).length > 0);
  const multi = buyers.filter(([, a]) => Object.keys(a.beliefs!).length > 1);
  const tiers = m.bullwhip?.ratio ?? {};
  return (
    <div className="agent-panels">
      <h3>What the agents knew and when</h3>
      {info && <>
        <p className="muted">Failure signalling: <b>{info.outage_signalling}</b>{info.outage_signalling === "explicit" ? ` (status updates lag ${info.status_delay}d; rejections also reveal outages)` : " (buyers discover outages only from missing acknowledgements and late deliveries)"}.
          Average detection lag <b>{info.avg_detection_lag ?? "—"}d</b>, worst {info.max_detection_lag ?? "—"}d; {info.false_suspicions} false suspicions; {info.never_detected} buyer-outage pairs never detected.</p>
        {info.detections.length > 0 && (
          <div className="tablewrap"><table><thead><tr><th>Buyer</th><th>Believed unavailable</th><th>Day</th><th>Lag after outage start</th><th>Channel</th></tr></thead>
            <tbody>{info.detections.slice(0, 8).map((d, i) => <tr key={i}><td>{d.buyer}</td><td>{d.supplier}</td><td>{d.day}</td><td>{d.false ? "false alarm" : `${d.lag}d${d.redetection ? " (re-probe)" : ""}`}</td><td>{d.channel}</td></tr>)}</tbody></table></div>
        )}
      </>}
      {multi.length > 0 && <>
        <h3>Supplier beliefs vs. truth (end of run)</h3>
        <div className="tablewrap"><table><thead><tr><th>Buyer</th><th>Supplier</th><th>Believed reliability</th><th>Catalogue claim</th><th>True</th><th>Believed fill</th><th>Observed lead</th><th>Status belief</th></tr></thead>
          <tbody>{multi.flatMap(([bk, a]) => Object.entries(a.beliefs!).map(([sk, b]) => (
            <tr key={bk + sk}><td>{bk}</td><td>{sk}</td><td>{pct(b.reliability)}</td><td>{truth[sk]?.advertised_reliability != null ? pct(truth[sk].advertised_reliability) : "—"}</td><td>{pct(truth[sk]?.reliability)}</td><td>{pct(b.fill)}</td><td>{b.lead != null ? `${b.lead}d` : "—"}</td><td>{b.status}</td></tr>)))}</tbody></table></div>
      </>}
      <h3>Bullwhip effect (order variability ÷ consumer-demand variability)</h3>
      <div className="tablewrap"><table><thead><tr><th>Tier</th>{Object.keys(tiers).map((t) => <th key={t}>{t}</th>)}</tr></thead>
        <tbody><tr><td>ratio</td>{Object.values(tiers).map((v, i) => <td key={i}>{v == null ? "—" : `${v}×`}</td>)}</tr></tbody></table></div>
      <h3>Logistics & messaging</h3>
      <p className="muted">Shipments: {Object.entries(m.logistics?.decisions ?? {}).map(([k, v]) => `${v} ${k}`).join(", ") || "—"} · expedite premium {money(m.logistics?.costs?.expedite ?? 0)} ·
        messages: {Object.entries(m.messages ?? {}).map(([k, v]) => `${v} ${k}`).join(", ")}</p>
    </div>
  );
}


const PAGE = 200;
const STORE_CAP = 1000;     // per-agent history cap in the engine

export function DecisionTrace({ runId, m, net, selected, onSelect, day }: { runId: number; m: Metrics; net: Topology; selected: string | null; onSelect: (k: string | null) => void; day: number }) {
  const keys = [...net.nodes.map((n) => n.key), "LOGISTICS"];
  const [agent, setAgent] = useState<string>(selected && keys.includes(selected) ? selected : "M1");
  const [kind, setKind] = useState("");
  const [follow, setFollow] = useState(false);
  const [items, setItems] = useState<Decision[]>([]);
  const [total, setTotal] = useState(0);
  const [kinds, setKinds] = useState<Record<string, number>>({});
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);        // bumped by "Retry" to re-run the load effect
  const gen = useRef(0);                            // identifies the current agent/filter view; late "load more" replies for an older view are dropped
  const moreBusy = useRef(false);
  const [loadingMore, setLoadingMore] = useState(false);

  useEffect(() => { if (selected && keys.includes(selected)) { setAgent(selected); setKind(""); } }, [selected]);   // eslint-disable-line react-hooks/exhaustive-deps

  const query = () => {
    const q: Record<string, string> = { agent };
    if (kind) q.kind = kind;
    if (follow) { q.day_from = String(day); q.day_to = String(day); }
    return q;
  };
  useEffect(() => {
    let cancelled = false;
    gen.current += 1; moreBusy.current = false; setLoadingMore(false);
    setLoading(true); setError("");
    api.decisions(runId, query())
      .then((p) => { if (!cancelled) { setItems(p.items); setTotal(p.total); setKinds(p.kinds); } })
      .catch((e) => { if (!cancelled) { setItems([]); setTotal(0); setError(String(e.message)); } })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, [runId, agent, kind, follow, follow ? day : -1, attempt]);   // eslint-disable-line react-hooks/exhaustive-deps

  const more = () => {
    if (moreBusy.current) return Promise.resolve();         // a second click while a page is loading must not fetch it twice
    const mine = gen.current;
    moreBusy.current = true; setLoadingMore(true);
    return api.decisions(runId, { ...query(), offset: String(items.length) })
      .then((p) => { if (gen.current === mine) setItems((x) => [...x, ...p.items]); })
      .catch((e) => { if (gen.current === mine) setError(String(e.message)); })
      .finally(() => { if (gen.current === mine) { moreBusy.current = false; setLoadingMore(false); } });
  };

  const info = m.agents?.[agent];
  const spec = net.nodes.find((n) => n.key === agent);
  const allKinds = Object.values(kinds).reduce((x, y) => x + y, 0);
  const capped = (m.agents?.[agent]?.decisions && Object.values(m.agents[agent].decisions as Record<string, number>).reduce((x, y) => x + y, 0) > allKinds && !kind)
    || (agent === "LOGISTICS" ? false : allKinds >= STORE_CAP);

  return (
    <div className="trace">
      <h3>Agent decision trace</h3>
      <p className="muted">Each agent's own record of what it decided and why — built from what it knew at the time. Click a node in the graph above to jump to that agent.</p>
      <div className="row">
        <select value={agent} onChange={(e) => { setAgent(e.target.value); setKind(""); onSelect(e.target.value === "LOGISTICS" ? null : e.target.value); }} aria-label="Trace agent">
          {keys.map((k) => <option key={k} value={k}>{k}{spec && k === agent ? ` · ${spec.name} (${spec.type})` : k === "LOGISTICS" ? " · carrier" : ""}</option>)}
        </select>
        <select value={kind} onChange={(e) => setKind(e.target.value)} aria-label="Decision kind">
          <option value="">All decisions ({allKinds})</option>
          {Object.entries(kinds).sort((x, y) => y[1] - x[1]).map(([k, n]) => <option key={k} value={k}>{k} ({n})</option>)}
        </select>
        <label className="check"><input type="checkbox" checked={follow} onChange={(e) => setFollow(e.target.checked)} /> Only day {day} (follows the scrubber)</label>
      </div>
      {info?.beliefs && Object.keys(info.beliefs).length > 0 && (
        <p className="muted">{agent} believes: {Object.entries(info.beliefs).map(([s, b]) => `${s} reliability ${pct(b.reliability)}, ${b.status}${b.lead != null ? `, lead ${b.lead}d` : ""}`).join(" · ")}</p>
      )}
      <div className="feed trace-feed" aria-busy={loading} role="region" aria-label="Decision trace entries" tabIndex={0}>
        {loading && <p className="muted pad">Loading decisions…</p>}
        {!loading && error && (
          <p className="warn pad" role="alert">Could not load decisions: {error}{" "}
            <button className="ghost" onClick={() => setAttempt((n) => n + 1)}>Retry</button></p>
        )}
        {!loading && !error && items.length === 0 && <p className="muted pad">No decisions match this filter.</p>}
        {!loading && items.map((d, i) => (
          <div key={i} className={`ev dec dec-${d.kind}`}>
            <span className="d">d{d.day}</span><span className="t">{d.kind}</span><span className="r wide">{d.reason}</span>
          </div>
        ))}
      </div>
      {!loading && !error && total > 0 && (
        <div className="row">
          <span className="muted">Showing {items.length} of {total}{capped ? ` · history is capped at ${STORE_CAP} decisions per agent (oldest dropped)` : ""}</span>
          {items.length < total && <button className="ghost" onClick={more} disabled={loadingMore}>Load {Math.min(PAGE, total - items.length)} more</button>}
        </div>
      )}
    </div>
  );
}
