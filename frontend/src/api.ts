export interface NodeT { key: string; name: string; type: string; x?: number | null; y?: number | null; [k: string]: any }
export interface LaneT { source: string; target: string; lead_time: number; unit_cost: number; capacity: number }
export type Severity = "error" | "warning";
export type Stage = "structure" | "completeness" | "readiness";
/** One located validation finding (mirrors the backend `Issue`); `node`/`lane`/`field` say where it applies. */
export interface Issue { severity: Severity; code: string; message: string; stage: Stage | null; node: string | null; lane: [string, string] | null; field: string | null }
export interface Network {
  id: number; name: string; description: string; nodes: NodeT[]; lanes: LaneT[];
  issues: Issue[]; ready: boolean; created_at: string; updated_at: string; scenario_count: number; run_count: number;
  /** Archived networks are read-only; their history stays available. */
  archived: boolean; archived_at: string | null;
  /** What the LEGACY engine would get wrong on this network (parallel nodes in a tier); empty when nothing applies. */
  legacy_engine_warnings?: EngineWarning[];
}
export interface EngineWarning { code: string; tier: string; nodes: string[]; buyers: string[]; message: string }
/** Body of create / update / validate. `allow_incomplete` saves a draft (running always needs a ready network). */
export interface NetworkBody { name: string; description?: string; nodes: NodeT[]; lanes: LaneT[]; allow_incomplete?: boolean }
export interface ValidateResult { issues: Issue[]; ready: boolean; can_save: boolean; can_save_draft: boolean }
export type NetworkStatus = "active" | "archived" | "all";
export type DeleteOutcome = { outcome: "deleted" } | { outcome: "archived"; network: Network };
export interface Disruption { type: string; start: number; duration: number; target: string | null; magnitude: number; ramp?: number }
export interface Scenario { id: number; network_id: number; name: string; horizon: number; seed: number; disruptions: Disruption[]; policy: Record<string, any> }
export interface TsRow { day: number; inventory: number; demand: number; served: number; fill_rate: number; backlog: number; in_transit: number; disruptions: number; inventory_by_node: Record<string, number> }
export interface Metrics {
  fill_rate: number; total_demand: number; total_served: number; lost_sales: number; stockout_days: number; avg_inventory: number;
  costs: Record<string, number>;
  supplier_reliability: Record<string, { shipments: number; on_time: number; on_time_pct: number | null; units: number; on_time_units_pct: number | null; cancelled_orders: number; cancelled_units: number; acceptance_rate?: number | null; units_rejected?: number }>;
  engine?: string; revenue?: number; gross_profit?: number;
  bullwhip?: { demand_cv: number | null; ratio: Record<string, number | null> };
  information?: { detections: { buyer: string; supplier: string; day: number; channel: string; lag: number | null; false: boolean; redetection?: boolean }[];
    avg_detection_lag: number | null; max_detection_lag: number | null; false_suspicions: number; redetections: number; never_detected: number;
    outage_signalling: string; status_delay: number };
  messages?: Record<string, number>;
  logistics?: { decisions: Record<string, number>; costs: Record<string, number> };
  agents?: Record<string, { type: string; decisions?: Record<string, number>; beliefs?: Record<string, { reliability: number; fill: number; lead: number | null; status: string; orders: number; late: number; rejects: number; silent: number }> }>;
  policy?: Record<string, any>;
  resilience: { score: number; impact_window_fill_rate: number; recovery_days: number | null; recovered: boolean; impact_window: [number, number] };
}
/** The scenario exactly as a run executed it (taken from the run's immutable snapshot). */
export interface RunScenario { id?: number; name: string; horizon: number; seed: number; disruptions: Disruption[]; policy: Record<string, any> }
/** The network exactly as a run executed it: later edits, archiving or deletion of the live network never change this. */
export interface RunNetwork {
  version?: number; network_id: number | null; name: string; hash: string; nodes: NodeT[]; lanes: LaneT[]; scenario: RunScenario;
  /** true: rebuilt for a run that predates snapshots (exact unless the network was edited before the migration). */
  reconstructed: boolean; captured_at: string;
}
export interface RunSummary { id: number; scenario_id: number; metrics: Metrics; duration_ms: number; created_at?: string; network_hash?: string | null; scenario?: RunScenario | null }
export interface Run extends RunSummary { timeseries: TsRow[]; network?: RunNetwork | null }
export interface EventT { day: number; type: string; node: string; target: string | null; qty: number; reason: string }
/** `detail` (PC-10): the structured trace of a sourcing decision (observations, beliefs, objective, constraints, alternatives, selection, state change); null for plain decisions and older runs. */
export interface Decision { day: number; agent: string; kind: string; reason: string; detail?: Record<string, any> | null }
export interface DecisionPage { total: number; kinds: Record<string, number>; items: Decision[] }
export interface CompareResult { rows: CompareRow[]; warnings: string[] }
export interface CompareRow { run_id: number; scenario: string | null; disruptions: Disruption[]; policy: Record<string, any>; seed: number; metrics: Record<string, number>; delta_vs_first: Record<string, number>; timeseries: { day: number; fill_rate: number; inventory: number }[] }

export class ApiError extends Error {
  constructor(message: string, readonly status?: number) { super(message); this.name = "ApiError"; }
}

type Check = (v: any) => boolean;
export type JobStatus = "queued" | "running" | "completed" | "failed" | "cancelled";
/** A background simulation run (PC-07). `run_id` is set once, when the job completes. */
export interface Job {
  id: number; scenario_id: number; scenario_name: string | null; network_id: number | null; network_name: string | null; network_hash: string | null;
  engine: "agent" | "legacy"; status: JobStatus; horizon: number | null; seed: number | null; work: number;
  progress: { day: number; total: number; fraction: number };
  created_at: string; started_at: string | null; finished_at: string | null; cancel_requested: boolean; attempts: number;
  error: { code: string; message: string; error_id?: string } | null; run_id: number | null; retry_of: number | null;
  /** submit only: an equivalent job was already queued or running, so no new one was created */
  deduplicated?: boolean;
}
/** Per-arm KPIs kept for one Monte-Carlo trial (missing or non-finite values are null, never 0). */
export interface TrialSummary {
  fill_rate: number | null; service_days: number | null; lost_sales: number | null; revenue: number | null; gross_profit: number | null;
  operating_profit: number | null; avg_inventory: number | null; min_inventory?: number | null; detection_lag?: number | null;
  purchase_cost?: number | null; transport_cost?: number | null; total_demand: number | null; total_served: number | null;
  resilience_outcome: string | null; resilience_applicable: boolean | null; recovered: boolean | null; recovery_days: number | null;
  resilience_index?: number | null; delayed_impact?: boolean | null; impact_end?: number | null; horizon_ended_before_recovery?: boolean | null; window_units?: number | null;
}
export interface Trial {
  idx: number; seed: number; status: JobStatus; attempts: number; started_at: string | null; finished_at: string | null; duration_ms: number | null;
  error: { code: string; message: string; error_id?: string } | null; result: { treatment: TrialSummary; baseline: TrialSummary | null } | null;
}
export interface Interval { level: number; method: string; low: number | null; high: number | null; status: string }
export interface Stat {
  n: number; excluded: number; mean: number | null; median: number | null; sd: number | null; min: number | null; max: number | null;
  p5: number | null; p25: number | null; p75: number | null; p95: number | null; ci: Interval;
}
export interface PairedStat {
  n: number; excluded_pairs: number; mean_baseline: number | null; mean_treatment: number | null;
  diff: Omit<Stat, "n" | "excluded">; higher_is_better: boolean | null; better: number | null; worse: number | null; ties: number; fraction_better: number | null;
}
export interface MetricRow { label: string; higher_is_better: boolean | null; treatment: Stat; baseline?: Stat; paired?: PairedStat }
export interface BatchResults {
  mode: "monte_carlo" | "paired"; confidence: number; trials_completed: number; trials_total: number; trials_failed: number; trials_cancelled: number;
  partial: boolean; metrics: Record<string, MetricRow>; warnings: string[];
  pairing_check?: { pairs: number; identical_total_demand: number; max_abs_demand_difference: number | null; demand_spike_present: boolean; engines_differ: boolean };
  resilience: { treatment_outcomes: Record<string, number>; recovery_days: Stat; note: string; delayed_impact_trials?: number;
    horizon_ended_before_recovery_trials?: number; paired_consistency?: { pairs: number; absorbed_despite_paired_loss: number; absorbed_trials: number; rule: string } | null };
}
export interface ArmConfig { horizon: number; disruptions: Disruption[]; policy: Record<string, any> }
/** A Monte-Carlo batch or paired-baseline experiment (PC-08). `results` is only present when one batch is fetched. */
export interface Batch {
  id: number; scenario_id: number; scenario_name: string | null; network_id: number | null; network_name: string | null; name: string;
  mode: "monte_carlo" | "paired"; status: JobStatus; n_trials: number; seed_strategy: "sequential" | "explicit"; base_seed: number | null;
  confidence: number; work: number; arms: { treatment: ArmConfig; baseline: ArmConfig | null }; engines: Record<string, string>; warnings: string[];
  progress: { queued: number; running: number; completed: number; failed: number; cancelled: number; total: number; finished: number; fraction: number };
  created_at: string; started_at: string | null; finished_at: string | null; cancel_requested: boolean;
  error: { code: string; message: string } | null; results?: BatchResults;
}
export interface BatchBody {
  name?: string; mode: "monte_carlo" | "paired"; trials: number; seed_strategy: "sequential" | "explicit"; base_seed?: number; seeds?: number[];
  confidence?: number; baseline?: { disruptions?: Disruption[]; policy?: Record<string, any> }; treatment?: { disruptions?: Disruption[]; policy?: Record<string, any> };
}
const JOB_STATUSES = ["queued", "running", "completed", "failed", "cancelled"];

const isArray: Check = (v) => Array.isArray(v);
const isObj: Check = (v) => v !== null && typeof v === "object" && !Array.isArray(v);
const isRun: Check = (v) => isObj(v) && isObj(v.metrics) && Array.isArray(v.timeseries);
const isJob: Check = (v) => isObj(v) && typeof v.id === "number" && typeof v.status === "string" && JOB_STATUSES.includes(v.status)
  && isObj(v.progress) && typeof v.progress.day === "number" && typeof v.progress.total === "number";
const isBatch: Check = (v) => isObj(v) && typeof v.id === "number" && typeof v.status === "string" && JOB_STATUSES.includes(v.status)
  && (v.mode === "monte_carlo" || v.mode === "paired") && isObj(v.progress) && typeof v.progress.total === "number" && isObj(v.arms);
const isBatchDetail: Check = (v) => isBatch(v) && isObj((v as any).results) && isObj((v as any).results.metrics);
const isTrial: Check = (v) => isObj(v) && typeof v.idx === "number" && typeof v.seed === "number" && typeof v.status === "string";
const isRunSummary: Check = (v) => isObj(v) && isObj(v.metrics);
const isDecisionPage: Check = (v) => isObj(v) && Array.isArray(v.items) && typeof v.total === "number" && isObj(v.kinds);
const isIssue: Check = (v) => isObj(v) && typeof v.code === "string" && typeof v.message === "string" && (v.severity === "error" || v.severity === "warning");
const isNetwork: Check = (v) => isObj(v) && typeof v.id === "number" && typeof v.name === "string" && Array.isArray(v.nodes) && Array.isArray(v.lanes)
  && Array.isArray(v.issues) && v.issues.every(isIssue) && typeof v.ready === "boolean" && typeof v.archived === "boolean";
const isValidateResult: Check = (v) => isObj(v) && Array.isArray(v.issues) && v.issues.every(isIssue) && typeof v.ready === "boolean"
  && typeof v.can_save === "boolean" && typeof v.can_save_draft === "boolean";
const isCompare: Check = (v) => isObj(v) && Array.isArray(v.rows) && v.rows.length > 0 && Array.isArray(v.warnings);

/** Fetch JSON from the API. Every failure mode becomes an ApiError with a message a user can act on. */
async function req<T>(path: string, init?: RequestInit, valid?: Check): Promise<T> {
  let r: Response;
  try {
    r = await fetch("/api" + path, { headers: { "Content-Type": "application/json" }, ...init });
  } catch (e) {
    throw new ApiError(`Cannot reach the SupplyMind API (${(e as Error).message || "network error"}). Is the backend running?`);
  }
  if (!r.ok) {
    let msg = r.statusText || `HTTP ${r.status}`;
    try {
      const j = await r.json();
      const d = j.detail ?? j;
      msg = Array.isArray(d?.errors) ? d.errors.join("; ") : typeof d === "string" ? d : JSON.stringify(d);
    } catch { /* non-JSON error body: keep the status text */ }
    throw new ApiError(msg, r.status);
  }
  if (r.status === 204) return undefined as T;
  const text = await r.text();
  if (!text.trim()) throw new ApiError("The server returned an empty response.", r.status);
  let data: unknown;
  try { data = JSON.parse(text); } catch { throw new ApiError("The server returned a response that is not valid JSON.", r.status); }
  if (valid && !valid(data)) throw new ApiError(`The server returned an unexpected response for ${path.split("?")[0]}.`, r.status);
  return data as T;
}

export const api = {
  /** Active networks by default (what older clients always got); pass "archived" or "all" for the rest. */
  networks: (status?: NetworkStatus) =>
    req<Network[]>(status ? `/networks?status=${status}` : "/networks", undefined, (v) => isArray(v) && v.every(isNetwork)),
  network: (id: number) => req<Network>(`/networks/${id}`, undefined, isNetwork),
  fromTemplate: (id: string) => req<Network>(`/networks/from-template/${id}`, { method: "POST" }, isNetwork),
  createNetwork: (body: NetworkBody) => req<Network>("/networks", { method: "POST", body: JSON.stringify(body) }, isNetwork),
  updateNetwork: (id: number, body: NetworkBody) => req<Network>(`/networks/${id}`, { method: "PUT", body: JSON.stringify(body) }, isNetwork),
  /** Dry run: nothing is saved. */
  validateNetwork: (body: Pick<NetworkBody, "nodes" | "lanes"> & Partial<NetworkBody>) =>
    req<ValidateResult>("/networks/validate", { method: "POST", body: JSON.stringify(body) }, isValidateResult),
  /** 204 -> the network was deleted (it had no runs); 200 -> it had runs, so it was archived and its history kept. */
  deleteNetwork: async (id: number): Promise<DeleteOutcome> => {
    const archived = await req<Network | undefined>(`/networks/${id}`, { method: "DELETE" }, isNetwork);
    return archived ? { outcome: "archived", network: archived } : { outcome: "deleted" };
  },
  /** One network's whole simulation history (also for archived networks). */
  networkRuns: (networkId: number) => req<RunSummary[]>(`/runs?network_id=${networkId}`, undefined, (v) => isArray(v) && v.every(isRunSummary)),
  scenarios: (networkId: number) => req<Scenario[]>(`/scenarios?network_id=${networkId}`, undefined, isArray),
  runs: () => req<RunSummary[]>("/runs", undefined, (v) => isArray(v) && v.every(isRunSummary)),
  run: (id: number) => req<Run>(`/runs/${id}`, undefined, isRun),
  createScenario: (body: object) => req<Scenario>("/scenarios", { method: "POST", body: JSON.stringify(body) }, isObj),
  runScenario: (id: number) => req<Run>(`/scenarios/${id}/run`, { method: "POST" }, isRun),
  /** Queue a background run. The network and scenario are frozen by the server now. `key` makes a repeated request return the same job. */
  submitJob: (scenarioId: number, key?: string) =>
    req<Job>(`/scenarios/${scenarioId}/jobs`, { method: "POST", headers: { "Content-Type": "application/json", ...(key ? { "Idempotency-Key": key } : {}) } }, isJob),
  jobs: (networkId: number, limit = 20) => req<Job[]>(`/jobs?network_id=${networkId}&limit=${limit}`, undefined, (v) => isArray(v) && v.every(isJob)),
  job: (id: number) => req<Job>(`/jobs/${id}`, undefined, isJob),
  cancelJob: (id: number) => req<Job>(`/jobs/${id}/cancel`, { method: "POST" }, isJob),
  retryJob: (id: number) => req<Job>(`/jobs/${id}/retry`, { method: "POST" }, isJob),
  /** Queue a Monte-Carlo batch / paired experiment of a scenario. Trial seeds come from the body, not from the scenario's own seed. */
  submitBatch: (scenarioId: number, body: BatchBody, key?: string) =>
    req<Batch>(`/scenarios/${scenarioId}/batches`, { method: "POST", body: JSON.stringify(body), headers: { "Content-Type": "application/json", ...(key ? { "Idempotency-Key": key } : {}) } }, isBatch),
  batches: (networkId: number, limit = 20) => req<Batch[]>(`/batches?network_id=${networkId}&limit=${limit}`, undefined, (v) => isArray(v) && v.every(isBatch)),
  batch: (id: number) => req<Batch>(`/batches/${id}`, undefined, isBatchDetail),
  batchTrials: (id: number) => req<Trial[]>(`/batches/${id}/trials`, undefined, (v) => isArray(v) && v.every(isTrial)),
  cancelBatch: (id: number) => req<Batch>(`/batches/${id}/cancel`, { method: "POST" }, isBatch),
  retryFailedTrials: (id: number) => req<Batch>(`/batches/${id}/retry-failed`, { method: "POST" }, isBatch),
  /** Re-run one arm of one trial as an ordinary background job (full run with time series and decision trace). */
  trialAsJob: (id: number, idx: number, arm: "treatment" | "baseline") => req<Job>(`/batches/${id}/trials/${idx}/jobs?arm=${arm}`, { method: "POST" }, isJob),
  events: (runId: number, q: Record<string, string>) =>
    req<EventT[]>(`/runs/${runId}/events?` + new URLSearchParams({ limit: "500", ...q }), undefined, isArray),
  decisions: (runId: number, q: Record<string, string>) =>
    req<DecisionPage>(`/runs/${runId}/decisions?` + new URLSearchParams({ limit: "200", ...q }), undefined, isDecisionPage),
  compare: (ids: number[]) => req<CompareResult>("/compare", { method: "POST", body: JSON.stringify({ run_ids: ids }) }, isCompare),
};
