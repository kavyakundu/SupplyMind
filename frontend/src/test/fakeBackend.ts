/**
 * A fake of the SupplyMind HTTP API for tests. It serves the real-contract fixtures and implements the same
 * filtering/paging semantics as the backend's decisions and events endpoints (verified by the backend tests).
 * Tests can override any route, delay a response with a gate, or simulate failures.
 */
import { vi } from "vitest";
import type { Batch, Decision, Job, Network, Trial, Run, RunSummary, Scenario, ValidateResult } from "../api";
import { fx } from "./fixtures";

export interface Call { method: string; path: string; query: URLSearchParams; body: any; headers?: Record<string, string> }
export interface Reply { status?: number; json?: unknown; text?: string; networkError?: string }
type Handler = (c: Call) => Reply | Promise<Reply>;

export class FakeBackend {
  calls: Call[] = [];
  networks: Network[] = [];
  scenarios: Scenario[] = [];
  runs: Run[] = [];
  /** Background jobs. With `autoAdvance` (default) every GET /api/jobs moves each unfinished job one step:
   *  queued -> running (half way) -> completed (its run is created like POST .../run does). Tests that need to hold a state set it false. */
  jobs: Job[] = [];
  autoAdvance = true;
  private keys = new Map<string, number>();
  /** Monte-Carlo batches (PC-08). A submitted batch takes the shape (trial count, statistics) of the matching fixture batch and, with
   *  `autoAdvance`, becomes running and then completed on successive polls of GET /api/batches. */
  batches: Batch[] = [];
  batchTrials = new Map<number, Trial[]>();
  private batchFinal = new Map<number, { results: NonNullable<Batch["results"]>; trials: Trial[]; progress: Batch["progress"] }>();
  /** What the validator answers for any network body (the real rules live in the backend, which has its own tests). */
  validation: ValidateResult = structuredClone(fx.validateOk);
  private overrides: { method: string; re: RegExp; fn: Handler }[] = [];

  /** Start with the saved history of the fixtures (network #1, scenarios/runs 1..5). */
  withHistory(): this {
    this.networks = [structuredClone(fx.network)];
    this.scenarios = structuredClone(fx.scenarios).sort((a, b) => a.id - b.id);
    this.runs = [fx.runs.outage, fx.runs.baseline, fx.runs.legacy, fx.runs.other_seed, fx.runs.long].map((r) => structuredClone(r));
    return this;
  }

  /** Override a route. The newest override wins. Return a Reply, or a Promise to control timing. */
  on(method: string, re: RegExp, fn: Handler | Reply): this {
    this.overrides.unshift({ method, re, fn: typeof fn === "function" ? fn : () => fn });
    return this;
  }

  install(): this {
    vi.stubGlobal("fetch", (url: string, init?: RequestInit) => this.handle(url, init));
    return this;
  }

  callsTo(method: string, re: RegExp): Call[] { return this.calls.filter((c) => c.method === method && re.test(c.path)); }

  private async handle(url: string, init?: RequestInit): Promise<Response> {
    const u = new URL(url, "http://localhost");
    const call: Call = { method: (init?.method ?? "GET").toUpperCase(), path: u.pathname, query: u.searchParams,
                         body: init?.body ? JSON.parse(String(init.body)) : undefined, headers: (init?.headers ?? {}) as Record<string, string> };
    this.calls.push(call);
    const ov = this.overrides.find((o) => o.method === call.method && o.re.test(call.path));
    const reply = ov ? await ov.fn(call) : this.route(call);
    if (reply.networkError) throw new TypeError(reply.networkError);
    const status = reply.status ?? 200;
    const body = reply.text !== undefined ? reply.text : status === 204 ? null : JSON.stringify(reply.json ?? null);
    return new Response(body, { status, headers: { "Content-Type": "application/json" } });
  }

  private runSummary(r: Run): RunSummary {
    const { timeseries: _ts, network: _n, ...rest } = r;
    return rest;
  }

  /** Usage counts are derived from the state, like the backend does, so they can never disagree with the runs. */
  private withCounts(n: Network): Network {
    return { ...n, run_count: this.runCountOf(n.id), scenario_count: this.scenarios.filter((s) => s.network_id === n.id).length };
  }

  private runCountOf(networkId: number): number {
    const ids = new Set(this.scenarios.filter((s) => s.network_id === networkId).map((s) => s.id));
    return this.runs.filter((r) => ids.has(r.scenario_id)).length;
  }

  /** Create (existing = null) or update. Mirrors the backend: errors -> 422 unless drafts are allowed and only completeness is missing. */
  private save(existing: Network | null, body: any, okStatus: number): Reply {
    const v = this.validation;
    if (!(v.can_save || (body?.allow_incomplete && v.can_save_draft))) {
      return { status: 422, json: { detail: { errors: v.issues.filter((i) => i.severity === "error").map((i) => i.message), issues: v.issues } } };
    }
    const saved: Network = {
      ...(existing ?? { id: Math.max(0, ...this.networks.map((x) => x.id)) + 1, created_at: "2026-01-01T00:00:00", scenario_count: 0, run_count: 0,
                        archived: false, archived_at: null }),
      name: body.name, description: body.description ?? "", nodes: structuredClone(body.nodes), lanes: structuredClone(body.lanes),
      issues: v.issues, ready: v.ready, updated_at: "2026-01-02T00:00:00",
    };
    if (existing) Object.assign(existing, saved); else this.networks.unshift(saved);
    return { status: okStatus, json: saved };
  }

  /** The default (stateful, contract-faithful) behaviour; overrides can delegate to it. */
  route(c: Call): Reply {
    const { method, path, query } = c;
    let m: RegExpMatchArray | null;
    if (method === "GET" && path === "/api/networks") {
      const status = query.get("status") ?? "active";
      return { json: this.networks.filter((n) => status === "all" || (status === "archived") === n.archived).map((n) => this.withCounts(n)) };
    }
    if (method === "POST" && path === "/api/networks/validate") return { json: this.validation };
    if (method === "POST" && path === "/api/networks") return this.save(null, c.body, 201);
    if (method === "POST" && (m = path.match(/^\/api\/networks\/from-template\/(.+)$/))) {
      const n = { ...structuredClone(fx.network), id: Math.max(0, ...this.networks.map((x) => x.id)) + 1, run_count: 0, scenario_count: 0 };
      this.networks.unshift(n);
      return { status: 201, json: n };
    }
    if ((m = path.match(/^\/api\/networks\/(\d+)$/))) {
      const n = this.networks.find((x) => x.id === Number(m![1]));
      if (!n) return { status: 404, json: { detail: `Network ${m[1]} not found` } };
      if (method === "GET") return { json: this.withCounts(n) };
      if (method === "PUT") return n.archived ? { status: 409, json: fx.networkArchived409 } : this.save(n, c.body, 200);
      if (method === "DELETE") {
        const runCount = this.runCountOf(n.id);
        if (runCount > 0) {
          n.archived = true;
          n.archived_at ??= "2026-01-01T00:00:00";
          return { json: this.withCounts(n) };
        }
        this.networks = this.networks.filter((x) => x.id !== n.id);
        this.scenarios = this.scenarios.filter((s) => s.network_id !== n.id);
        return { status: 204 };
      }
    }
    if (method === "GET" && path === "/api/scenarios") {
      const nid = Number(query.get("network_id"));
      return { json: this.scenarios.filter((s) => s.network_id === nid).sort((a, b) => b.id - a.id) };
    }
    if (method === "POST" && path === "/api/scenarios") {
      if (this.networks.find((x) => x.id === c.body?.network_id)?.archived) return { status: 409, json: fx.networkArchived409 };
      const s: Scenario = { id: Math.max(0, ...this.scenarios.map((x) => x.id)) + 1, policy: {}, disruptions: [], seed: 0, horizon: 90, ...c.body };
      this.scenarios.push(s);
      return { status: 201, json: s };
    }
    if (method === "POST" && (m = path.match(/^\/api\/scenarios\/(\d+)\/batches$/))) return this.submitBatch(Number(m[1]), c);
    if (method === "GET" && path === "/api/batches") {
      if (this.autoAdvance) this.batches.filter((b) => b.status === "queued" || b.status === "running").forEach((b) => this.advanceBatch(b.id));
      const nid = query.get("network_id");
      return { json: [...this.batches].filter((b) => nid === null || b.network_id === Number(nid)).sort((a, b) => b.id - a.id)
        .map((b) => { const { results: _x, ...x } = b; return x; }) };
    }
    if ((m = path.match(/^\/api\/batches\/(\d+)(\/trials|\/cancel|\/retry-failed)?$/))) {
      const b = this.batches.find((x) => x.id === Number(m![1]));
      if (!b) return { status: 404, json: { detail: `Batch ${m[1]} not found` } };
      if (method === "GET" && !m[2]) return { json: { ...b, results: b.results ?? structuredClone(fx.batches.queued_detail.results) } };
      if (method === "GET" && m[2] === "/trials") return { json: this.batchTrials.get(b.id) ?? [] };
      if (method === "POST" && m[2] === "/cancel") {
        if (b.status === "completed" || b.status === "failed" || b.status === "cancelled") return { status: 409, json: { detail: { errors: [`batch ${b.id} is already ${b.status}`] } } };
        b.cancel_requested = true;
        if (b.status === "queued") {
          b.status = "cancelled"; b.finished_at = "2026-01-01T00:00:00";
          b.progress = { ...b.progress, queued: 0, cancelled: b.progress.total, finished: b.progress.total, fraction: 1 };
          this.batchTrials.set(b.id, (this.batchTrials.get(b.id) ?? []).map((t) => ({ ...t, status: "cancelled", error: { code: "cancelled", message: "cancelled before it started" } })));
        }
        return { json: b };
      }
      if (method === "POST" && m[2] === "/retry-failed") {
        const failed = (this.batchTrials.get(b.id) ?? []).filter((t) => t.status === "failed");
        if (!failed.length) return { status: 409, json: { detail: { errors: [`batch ${b.id} has no failed trials`] } } };
        this.batchTrials.set(b.id, (this.batchTrials.get(b.id) ?? []).map((t) => (t.status === "failed" ? { ...t, status: "queued", error: null } : t)));
        b.status = "running"; b.error = null; b.finished_at = null;
        b.progress = { ...b.progress, failed: 0, queued: failed.length, finished: b.progress.finished - failed.length };
        return { json: b };
      }
    }
    if (method === "POST" && (m = path.match(/^\/api\/batches\/(\d+)\/trials\/(\d+)\/jobs$/))) {
      const b = this.batches.find((x) => x.id === Number(m![1]));
      const sc = this.scenarios.find((s) => s.id === b?.scenario_id);
      if (!b || !sc) return { status: 404, json: { detail: "not found" } };
      return { status: 201, json: this.newJob(sc, {}) };
    }
    if (method === "POST" && (m = path.match(/^\/api\/scenarios\/(\d+)\/jobs$/))) return this.submit(Number(m[1]), c);
    if (method === "GET" && path === "/api/jobs") {
      if (this.autoAdvance) this.jobs.filter((j) => j.status === "queued" || j.status === "running").forEach((j) => this.advance(j.id));
      const nid = query.get("network_id");
      const mine = this.jobs.filter((j) => nid === null || j.network_id === Number(nid));
      return { json: [...mine].sort((a, b) => b.id - a.id).slice(0, Number(query.get("limit") ?? 1000)) };
    }
    if ((m = path.match(/^\/api\/jobs\/(\d+)(\/cancel|\/retry)?$/))) {
      const j = this.jobs.find((x) => x.id === Number(m![1]));
      if (!j) return { status: 404, json: { detail: `Job ${m[1]} not found` } };
      if (method === "GET" && !m[2]) return { json: j };
      if (method === "POST" && m[2] === "/cancel") {
        if (j.status === "completed" || j.status === "failed" || j.status === "cancelled") return { status: 409, json: { detail: { errors: [`job ${j.id} is already ${j.status}`] } } };
        if (j.status === "queued") Object.assign(j, { status: "cancelled", finished_at: "2026-01-01T00:00:00", cancel_requested: true, error: { code: "cancelled", message: "cancelled before it started" } });
        else j.cancel_requested = true;
        return { json: j };
      }
      if (method === "POST" && m[2] === "/retry") {
        if (j.status !== "failed" && j.status !== "cancelled") return { status: 409, json: { detail: { errors: [`only a failed or cancelled job can be retried; job ${j.id} is ${j.status}`] } } };
        return { status: 201, json: this.newJob(this.scenarios.find((s) => s.id === j.scenario_id)!, { retry_of: j.id }) };
      }
    }
    if (method === "POST" && (m = path.match(/^\/api\/scenarios\/(\d+)\/run$/))) {
      const sc = this.scenarios.find((s) => s.id === Number(m![1]));
      if (!sc) return { status: 404, json: { detail: `Scenario ${m[1]} not found` } };
      if (this.networks.find((x) => x.id === sc.network_id)?.archived) return { status: 409, json: fx.networkArchived409 };
      return { status: 201, json: this.makeRun(sc) };
    }
    if (method === "GET" && path === "/api/runs") {
      const nid = query.get("network_id");
      const mine = nid === null ? this.runs : this.runs.filter((r) => this.scenarios.find((s) => s.id === r.scenario_id)?.network_id === Number(nid));
      return { json: [...mine].sort((a, b) => b.id - a.id).map((r) => this.runSummary(r)) };
    }
    if (method === "GET" && (m = path.match(/^\/api\/runs\/(\d+)$/))) {
      const r = this.runs.find((x) => x.id === Number(m![1]));
      return r ? { json: r } : { status: 404, json: { detail: `Run ${m[1]} not found` } };
    }
    if (method === "GET" && (m = path.match(/^\/api\/runs\/(\d+)\/events$/))) {
      const type = query.get("type"), node = query.get("node");
      const base = type === "STOCKOUT" ? fx.eventsStockout : fx.events;
      const rows = base.filter((e) => (!type || e.type === type) && (!node || e.node === node || e.target === node));
      return { json: rows.slice(Number(query.get("offset") ?? 0), Number(query.get("offset") ?? 0) + Number(query.get("limit") ?? 500)) };
    }
    if (method === "GET" && (m = path.match(/^\/api\/runs\/(\d+)\/decisions$/))) return { json: this.decisions(query) };
    if (method === "POST" && path === "/api/compare") return this.compare(c.body?.run_ids ?? []);
    return { status: 404, json: { detail: "Not Found" } };
  }

  /** What a finished run of this scenario looks like (a fixture run re-labelled with the scenario and the live network, like the backend freezes it). */
  makeRun(sc: Scenario): Run {
    {
      const template = sc.policy?.engine !== "agent" ? fx.runs.legacy : sc.disruptions.length ? fx.runs.outage : fx.runs.baseline;
      // like the real backend: the run freezes the network and scenario it executed with
      const live = this.networks.find((x) => x.id === sc.network_id);
      const scenario = { id: sc.id, name: sc.name, horizon: sc.horizon, seed: sc.seed, disruptions: structuredClone(sc.disruptions), policy: structuredClone(sc.policy) };
      const network = { ...structuredClone(template.network!), network_id: sc.network_id, name: live?.name ?? template.network!.name,
                        nodes: structuredClone(live?.nodes ?? template.network!.nodes), lanes: structuredClone(live?.lanes ?? template.network!.lanes), scenario };
      const run: Run = { ...structuredClone(template), id: Math.max(0, ...this.runs.map((r) => r.id)) + 1, scenario_id: sc.id, scenario, network };
      this.runs.push(run);
      return run;
    }
  }

  private submit(sid: number, c: Call): Reply {
    const sc = this.scenarios.find((s) => s.id === sid);
    if (!sc) return { status: 404, json: { detail: `Scenario ${sid} not found` } };
    if (this.networks.find((x) => x.id === sc.network_id)?.archived) return { status: 409, json: fx.networkArchived409 };
    const key = (c.headers?.["Idempotency-Key"] as string | undefined) ?? "";
    const prior = key ? this.keys.get(key) : undefined;
    if (prior !== undefined) return { status: 200, json: this.jobs.find((j) => j.id === prior) };
    const job = this.newJob(sc, {});
    if (key) this.keys.set(key, job.id);
    return { status: 201, json: job };
  }

  private submitBatch(sid: number, c: Call): Reply {
    const sc = this.scenarios.find((s) => s.id === sid);
    if (!sc) return { status: 404, json: { detail: `Scenario ${sid} not found` } };
    if (this.networks.find((x) => x.id === sc.network_id)?.archived) return { status: 409, json: fx.networkArchived409 };
    const key = (c.headers?.["Idempotency-Key"] as string | undefined) ?? "";
    const prior = key ? this.keys.get("b:" + key) : undefined;
    if (prior !== undefined) return { status: 200, json: this.batches.find((b) => b.id === prior) };
    const paired = c.body?.mode === "paired";
    const tpl = paired ? fx.batches.paired_completed : fx.batches.monte_carlo_completed;
    const tplTrials = paired ? fx.batches.paired_trials : fx.batches.monte_carlo_trials;
    const id = Math.max(0, ...this.batches.map((b) => b.id)) + 1;
    const b: Batch = { ...structuredClone(fx.batches.queued), id, scenario_id: sc.id, scenario_name: sc.name, network_id: sc.network_id, mode: tpl.mode,
      n_trials: tpl.n_trials, name: c.body?.name || sc.name, confidence: tpl.confidence, engines: structuredClone(tpl.engines),
      progress: { queued: tpl.n_trials, running: 0, completed: 0, failed: 0, cancelled: 0, total: tpl.n_trials, finished: 0, fraction: 0 } };
    delete (b as { results?: unknown }).results;
    this.batches.push(b);
    this.batchTrials.set(id, structuredClone(tplTrials).map((t) => ({ ...t, status: "queued" as const, result: null, error: null, attempts: 0, duration_ms: null, started_at: null, finished_at: null })));
    this.batchFinal.set(id, { results: structuredClone(tpl.results!), trials: structuredClone(tplTrials), progress: structuredClone(tpl.progress) });
    if (key) this.keys.set("b:" + key, id);
    return { status: 201, json: b };
  }

  /** queued -> running (half the trials done) -> completed (the fixture's real statistics). */
  advanceBatch(id: number): Batch {
    const b = this.batches.find((x) => x.id === id)!;
    const fin = this.batchFinal.get(id);
    if (b.status === "queued") {
      b.status = "running"; b.started_at = "2026-01-01T00:00:00";
      const done = Math.floor(b.n_trials / 2);
      b.progress = { queued: b.n_trials - done - 1, running: 1, completed: done, failed: 0, cancelled: 0, total: b.n_trials, finished: done, fraction: done / b.n_trials };
    } else if (b.status === "running" && fin) {
      if (b.cancel_requested) Object.assign(b, { status: "cancelled" });
      else { Object.assign(b, { status: "completed", finished_at: "2026-01-01T00:00:00", results: fin.results, progress: fin.progress }); this.batchTrials.set(id, fin.trials); }
    }
    return b;
  }

  /** A queued job (as POST .../jobs returns it). */
  newJob(sc: Scenario, extra: Partial<Job>): Job {
    const net = this.networks.find((x) => x.id === sc.network_id);
    const job: Job = { id: Math.max(0, ...this.jobs.map((j) => j.id)) + 1, scenario_id: sc.id, scenario_name: sc.name, network_id: sc.network_id,
      network_name: net?.name ?? null, network_hash: "0".repeat(32), engine: sc.policy?.engine === "agent" ? "agent" : "legacy", status: "queued",
      horizon: sc.horizon, seed: sc.seed, work: 9 * sc.horizon, progress: { day: 0, total: sc.horizon, fraction: 0 }, created_at: "2026-01-01T00:00:00",
      started_at: null, finished_at: null, cancel_requested: false, attempts: 0, error: null, run_id: null, retry_of: null, ...extra };
    this.jobs.push(job);
    return job;
  }

  /** Move one job one step along its life (what the server's worker does over time). */
  advance(id: number, outcome: "completed" | "failed" = "completed"): Job {
    const j = this.jobs.find((x) => x.id === id)!;
    const sc = this.scenarios.find((s) => s.id === j.scenario_id)!;
    if (j.cancel_requested && j.status === "running") {
      Object.assign(j, { status: "cancelled", finished_at: "2026-01-01T00:00:00", error: { code: "cancelled", message: "cancelled by the user while running" } });
    } else if (j.status === "queued") {
      Object.assign(j, { status: "running", started_at: "2026-01-01T00:00:00", attempts: j.attempts + 1, progress: { day: Math.floor(j.progress.total / 2), total: j.progress.total, fraction: 0.5 } });
    } else if (j.status === "running" && outcome === "failed") {
      Object.assign(j, { status: "failed", finished_at: "2026-01-01T00:00:00", error: { code: "interrupted", message: "the server stopped while this job was running; retry it" } });
    } else if (j.status === "running") {
      const run = this.makeRun(sc);
      Object.assign(j, { status: "completed", finished_at: "2026-01-01T00:00:00", run_id: run.id, progress: { day: j.progress.total, total: j.progress.total, fraction: 1 } });
    }
    return j;
  }

  /**
   * Compare is fixture-driven (the real response is a large computed table): the fixture runs form three known pairs.
   * [baseline, outage] -> compatible; [outage, other_seed] -> compatible with a seed warning;
   * [outage, long] -> the backend's 422 for different horizons. Anything else is a 404 like an unknown run id.
   */
  compare(ids: number[]): Reply {
    const key = ids.join(",");
    if (key === "2,1") return { json: fx.compareOk };
    if (key === "1,4") return { json: fx.compareSeedWarning };
    if (ids.includes(5) && ids.some((i) => i !== 5 && this.runs.find((r) => r.id === i))) return { status: 422, json: fx.compareHorizon422 };
    const missing = ids.find((i) => !this.runs.some((r) => r.id === i));
    return missing !== undefined ? { status: 404, json: { detail: `Run ${missing} not found` } } : { status: 422, json: { detail: { errors: ["no fixture for this combination"] } } };
  }

  /** Mirrors backend `run_decisions`: `total` honours every filter, `kinds` honours only `agent`, ordered by day. */
  decisions(q: URLSearchParams) {
    const agent = q.get("agent"), kind = q.get("kind");
    const from = q.get("day_from"), to = q.get("day_to");
    const all: Decision[] = agent ? fx.decisions[agent] ?? [] : Object.values(fx.decisions).flat();
    const kinds: Record<string, number> = {};
    for (const d of all) kinds[d.kind] = (kinds[d.kind] ?? 0) + 1;
    const filtered = all.filter((d) => (!kind || d.kind === kind) && (from === null || d.day >= Number(from)) && (to === null || d.day <= Number(to)));
    const off = Number(q.get("offset") ?? 0), lim = Number(q.get("limit") ?? 200);
    return { total: filtered.length, kinds, items: filtered.slice(off, off + lim) };
  }
}

/** A promise you resolve by hand, for asserting loading states without timers. */
export function gate<T = void>() {
  let resolve!: (v: T) => void;
  const promise = new Promise<T>((r) => { resolve = r; });
  return { promise, resolve };
}

export const newBackend = () => new FakeBackend().install();
