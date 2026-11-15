# SupplyMind — Technical Architecture

## 1. Stack selection (and why)
| Layer | Choice | Rationale / alternatives rejected |
|-------|--------|-----------------------------------|
| Engine + API | **Python 3.12+, FastAPI, Pydantic v2** | Best ecosystem for simulation/analytics; solo-dev speed. Node/TS engine rejected (weaker numeric tooling); Go rejected (slower iteration). |
| Persistence | **SQLite via SQLAlchemy 2.0** | Zero-ops for a solo dev; same models port to Postgres by changing the URL. |
| Frontend | **React + TypeScript + Vite**, Recharts, plain CSS | Mainstream, fast HMR; read-only network graphs are plain SVG; the interactive editor uses **React Flow** (`@xyflow/react`), lazy-loaded. |
| Tests | pytest + FastAPI TestClient; Vitest later | |
| Agents | Plain Python classes, rule-based | Deterministic, explainable; no LLM dependency. Mesa/SimPy rejected: the custom tick loop is small and gives full control of event logging. |

## 2. Layout
```
SupplyMind/
  docs/                 PRD, architecture, methodology and benchmark documents
  backend/
    supplymind/
      engine/           pure-Python simulation core (no web/DB imports)
        models.py       dataclasses: NodeSpec, LaneSpec, Disruption, ScenarioSpec
        agents.py       agent classes + decision rules
        simulation.py   tick loop, event bus, metrics
        metrics.py
        templates.py    sample networks
      db.py, orm.py     SQLAlchemy engine + tables
      schemas.py        Pydantic API schemas
      api/              FastAPI routers
      main.py
    tests/
  frontend/             Vite React app
```
Rule: `engine/` has no dependency on FastAPI or SQLAlchemy, so it is unit-testable and reusable.

## 3. Engine design
- **Clock:** integer day ticks. `random.Random(seed)` is the only randomness source; sub-streams per agent derived from `seed` + node id so adding nodes does not perturb others.
- **Agents:** each node → agent with `inventory`, `on_order`, `backlog`, `inbox` of orders. Common interface `decide(day, world) -> list[Order]` and `fulfil(day, world)`.
  - Supplier: infinite raw material, capacity-limited shipping, reliability (probability to ship on time), can be disabled by disruption.
  - Manufacturer: converts inputs 1:1 (bill-of-materials ratio configurable) up to daily capacity.
  - Warehouse/Distributor: (s,S) policy with inventory position = on-hand + on-order − backlog; supplier ranking score.
  - Retailer: demand realization, lost-sales on stockout, (s,S) replenishment.
- **Supplier selection (explainable):** score = w_r·reliability + w_l·(1/lead_time_norm) + w_c·(1/cost_norm); disabled/failed suppliers excluded; reason string records the ranking.
- **Shipments:** in-transit queue keyed by arrival day; transport delay disruption adds days to lanes.
- **Events:** append-only list of `Event(day, type, node, target, qty, reason)`; types: ORDER_PLACED, SHIPMENT_SENT, SHIPMENT_RECEIVED, STOCKOUT, DISRUPTION_START/END, SUPPLIER_SWITCH, PRODUCTION.
- **Metrics:** fill rate, stockout days, average inventory, costs (holding, ordering/transport, stockout penalty, purchase), on-time delivery per supplier, daily timeseries, resilience score.

## 4. Persistence schema
- `networks(id, name, description, created_at)`
- `nodes(id, network_id, key, name, type, config JSON)`
- `lanes(id, network_id, source_key, target_key, lead_time, unit_cost, capacity)`
- `scenarios(id, network_id, name, horizon, seed, disruptions JSON, overrides JSON, created_at)`
- `runs(id, scenario_id, status, metrics JSON, timeseries JSON, created_at, duration_ms)`
- `events(id, run_id, day, type, node, target, qty, reason)` (indexed on run_id, day)

## 5. API (REST, JSON)
`GET/POST /api/networks` (`?status=active|archived|all`, default `active`), `GET/PUT/DELETE /api/networks/{id}`, `POST /api/networks/from-template/{name}`, `GET /api/templates`,
`GET/POST /api/scenarios`, `POST /api/scenarios/{id}/run`, `GET /api/runs` (`?scenario_id=&network_id=`), `GET /api/runs/{id}`, `GET /api/runs/{id}/events?type=&node=&limit=`, `POST /api/compare {run_ids}`, `GET /api/health`.
Runs may execute synchronously (small runs) or as background jobs (PC-07, §16).

## 6. Frontend
Pages (hash routes, see §12): Simulate (scenario builder, run history, run view with KPI cards, charts, event feed, agent panels and decision trace, compare), Networks (list), Network designer (Forms and Canvas views), Archived networks (read-only, with history), Run page. API client in `src/api.ts` with typed responses; Vite dev proxy to :8001.

## 7. Testing strategy
Engine unit tests (conservation of units, determinism, disruption effects, policy behaviour), API integration tests on in-memory SQLite, later frontend smoke tests and browser verification.


---

## 8. Update 2026-11-15 — two engines, agent architecture

### 8.1 Layout (engine package)
```
engine/
  models.py        NodeSpec / LaneSpec / Disruption (+ severity, ramp) / validation
  stats.py         poisson_ppf (pure)
  metrics.py       compute_resilience (shared by both engines)
  simulation.py    LEGACY engine: central scheduler, omniscient (frozen, 90 regression tests)
  messages.py      Message, Shipment
  agents.py        Supplier, Manufacturer, Warehouse, Distributor, Retailer, Logistics, AgentEnv, policy defaults
  agent_sim.py     AgentSimulation (the world), validate_policy, metrics, invariants
  templates.py
```
Rule: `agents.py` must not import `agent_sim.py` / `simulation.py` and must not hold references to other agents (enforced by tests).

### 8.2 Engine selection
`scenarios.policy.engine`: `"agent"` -> `AgentSimulation`; anything else/absent -> legacy `Simulation`. The API validates policy keys and ranges (`validate_policy`) and disruptions (`validate_disruptions`) with HTTP 422. Both engines return the same top-level shape `{metrics, timeseries, events}`; agent metrics add `engine, revenue, gross_profit, bullwhip, information, messages, logistics, agents, policy`.

### 8.3 Schema / API changes (no migration needed: JSON columns)
* Node config: `storage_capacity, unit_price, advertised_reliability, service_level_z`; Disruption: `ramp`.
* `POST /api/compare` rows now include `disruptions`, `policy`, `seed`, and `gross_profit`/`operating_cost` metrics.
* `runs.metrics` for agent runs includes per-agent summaries (beliefs, ledgers, 5 most recent decisions) and detection records; full event log stays in `events` (agent engine writes ~0.75 events per node-day plus message-level events; 51,679 rows for 50 nodes x 365 days).

### 8.4 Frontend changes
Builder: engine, replenishment, failure signalling, status lag, supplier trust, expedite, disruption `ramp` and outage severity. Runs table / run header / compare: setup (disruptions + policy) visible. Run view: profit and detection-lag KPIs, "what the agents knew and when", beliefs vs truth, bullwhip, logistics/messages.

### 8.5 Known architectural debts
* No Alembic migrations, SQLite foreign keys not enforced, no auth (unchanged).
* Agent decision history is capped at 1000 per agent; it is persisted in the `decisions` table (`GET /api/runs/{id}/decisions`) and summarised in `runs.metrics`. Older decisions of very long runs are dropped.
* Both engines share one `NodeSpec`; legacy ignores the new fields.


---

## 9. Frontend testing and CI (added 2026-11-15)

### 9.1 Test pyramid
| Layer | Tool | Where | What it proves | Needs a server? |
|---|---|---|---|---|
| API contract | pytest | `backend/tests/test_frontend_contract.py` | committed fixtures still match what the real API returns (shape **and** values) | no |
| Client logic | Vitest | `src/api.test.ts` | every failure mode (network down, 4xx/5xx, empty body, bad JSON, wrong shape) becomes a readable `ApiError` | no |
| Components | Vitest + React Testing Library (jsdom) | `src/Graph.test.tsx`, `AgentPanels.test.tsx`, `DecisionTrace.test.tsx` | rendering, selection, filters, paging, loading/error/empty states, races | no |
| App workflows | same | `App.workflow.test.tsx`, `App.runview.test.tsx`, `App.history.test.tsx` | create/validate/run scenarios, graph ↔ trace ↔ scrubber, history, comparison, reload | no (fake backend) |
| Accessibility (static) | axe-core in jsdom | `src/a11y.test.tsx` | names/labels/ARIA/table semantics in 7 UI states; keyboard operation; focus-style rules | no |
| Browser end-to-end | Playwright (Chromium) | `e2e/workflows.spec.ts`, `e2e/responsive-a11y.spec.ts` | the three workflows against the **real** backend; real-browser axe (incl. colour contrast); focus rings; overflow at 375/320 px | starts its own (temp DB, ports 8101/5273) |

### 9.2 Design decisions
* **Fixtures come from the real API.** `backend/tests/frontend_fixtures.py` runs deterministic scenarios (fixed seeds) through the FastAPI app and writes `frontend/src/test/fixtures/*.json` (timestamps/durations normalised). `FakeBackend` (`src/test/fakeBackend.ts`) serves them and mirrors the backend's `events` and `decisions` filtering/paging semantics, so UI tests exercise real payloads instead of invented ones.
* **No hand-rolled timing.** Tests use `findBy*`/`waitFor`; held responses use `gate()`; Playwright auto-waits.
* **Browser tests don't hard-code simulation outcomes.** They compare the UI with the API for the same run and assert invariants (unit conservation; the buyer detects a failure after it happens; silent failures are discovered later than announced ones).
* **Dev ports are isolated:** `VITE_API_PROXY` lets Playwright point Vite at the e2e backend; the e2e DB is deleted on every start.
* **Charts are stubbed in jsdom** (recharts cannot measure layout there); the data feeding them is asserted via KPIs/tables.

### 9.3 CI (`.github/workflows/ci.yml`)
Triggers: `pull_request`, `push` to `main`/`master`, `workflow_dispatch`. Jobs: **backend** (pip from `backend/requirements.txt`, `pytest`), **frontend** (`npm ci`, `typecheck`, `npm test`, `build`), **e2e** (after both; installs Chromium, runs Playwright; uploads report/traces on failure). Dependency caching for pip and npm (lockfile-keyed). No secrets, no external services; databases are in-memory or temp files.

### 9.4 Source changes made for testability/accessibility (no behaviour change to simulation)
`api.ts` runtime response guards + `ApiError`; exports of `RunView/DecisionTrace/AgentPanels/CompareView/Setup`; graph nodes are keyboard-operable buttons named by their visible text and described via `aria-describedby`; trace "Retry" button; race/duplicate-page protection for "Load more"; `<main>` landmark, labelled scrollable feeds, accessible table headers; higher-contrast palette; `VITE_API_PROXY`.

---

## 10. Network validation, drafts and immutable run history (added 2026-11-15, Phase 0)
* **Validation** lives in `engine/models.py`: `validate_network_issues()` returns `Issue(severity, code, message, stage, node, lane, field)`; `validate_network()` remains the string API both engines call (structure + completeness errors only). Stages: `structure` (never saveable), `completeness` (saveable only as a draft), `readiness` (saveable, never runnable: no supplier / no demand). The API layer (`main.py`) enforces readiness on scenario creation and on every run.
* **API additions** (all additive): `POST /api/networks/validate` (dry run), `allow_incomplete` on create/update, `issues`/`ready`/`updated_at`/`scenario_count`/`run_count` on network responses, optional node `x`/`y`, `network` (snapshot) on `GET /api/runs/{id}`, `network_hash` on run lists and compare rows, topology guard on compare.
* **Run snapshots** (`supplymind/snapshots.py`): `runs.network_snapshot` is written once when a run is created and never updated. It holds normalised nodes/lanes, the scenario configuration and a topology hash that ignores display-only data (names, layout). Network edits cannot change history; compare refuses runs with different hashes.
* **Schema evolution:** `db.ensure_schema()` runs at startup: `create_all`, idempotent `ALTER TABLE … ADD COLUMN` for `networks.updated_at` and `runs.network_snapshot`, then a backfill that freezes runs predating snapshots (`reconstructed: true`). Not a general migration framework (Alembic remains planned).
* Details, deviations from the proposal and known limitations: `docs/NETWORK_DESIGNER.md` §14.

## 11. Network deletion and archiving (added 2026-11-15)
**Rule: deleting a network never deletes simulation history.**
* `DELETE /api/networks/{id}`: no runs -> hard delete (its never-run scenarios go too), **204**. Has runs -> `networks.archived_at` is set and the archived network is returned with **200** (idempotent; the first timestamp is kept). The 204/200 split keeps existing clients working: they only ever received 204 for networks without runs, and the old cascade is gone.
* Archived networks are read-only: `PUT`, scenario creation and running a scenario return **409** `{"detail": {"errors": [...]}}` (checked before body validation, so an invalid body cannot reveal anything either).
* `GET /api/networks` hides archived networks unless `?status=archived|all`; every network response carries `archived` and `archived_at`. `GET /api/runs?network_id=` and `GET /api/scenarios?network_id=` list an archived network's history; `GET /api/runs/{id}` (with events, decisions, time series) never depends on the network's status.
* Comparisons read each run's scenario configuration from its immutable `network_snapshot` (`scenario_info`), not from the live scenario row, so they are unaffected by archiving or by later changes to scenarios. Runs without a snapshot (should not exist after the migration) fall back to the scenario row.
* Foreign keys `scenarios.network_id` and `runs.scenario_id` are now declared `ON DELETE RESTRICT` (new databases; SQLite still does not enforce foreign keys, so the application code above is the real guard). The only deletion code path is the no-history branch of `delete_network`; there is no API route to delete runs or scenarios.
* `ensure_schema()` adds `networks.archived_at` to existing databases (covered by the migration test).
* **Not implemented:** un-archive/restore, permanent deletion of networks with history, archiving a network from the UI (ND-31).

## 12. Frontend structure after Phase 2 (2026-11-15)
`main.tsx` -> `Root.tsx` (hash router, nav, flash message, unsaved-changes guard; pages call `useShell()`). `App.tsx` is the simulation page (`<App shell />` inside the shell; standalone for tests). `designer/pages.tsx` (+ `NetworkDesigner`, `NodeEditor`, `LanesPanel`, `IssuesPanel`, `ArchivedNetworkView`) is one lazy chunk. State: `designerReducer.ts` (pure); server state via `api.ts`; validation is the backend dry run. Run views take a `Topology` (`{nodes, lanes}`) from the run's snapshot, so they are independent of the editable network. Run lists (`GET /api/runs`) additionally carry `scenario` from the snapshot. Details: `NETWORK_DESIGNER.md` §14 (Phase 2).

## 13. Canvas (Phase 3, 2026-11-15)
`designer/canvas/` = `Canvas.tsx` (React Flow wrapper + toolbar), `SupplyNode.tsx`, `LaneEdge.tsx`; loaded with `React.lazy` from `NetworkDesigner` only for the Canvas tab (own chunk with its CSS). Data flow: `DesignerState` -> derived nodes/edges -> library; library callbacks -> `dispatch(Action)` -> same state (no second model; sizes of nodes are a view cache). Validation requests are keyed on the structure (positions stripped), so moves do not call the backend. Topology hash: numbers are canonicalised (`10 == 10.0`) and the hash of a run is computed from its snapshot's own nodes/lanes (`snapshots.snapshot_hash`), never from a stored string, so history written before the canonicalisation stays comparable. Testing: `src/test/mockReactFlow.tsx` replaces the library in jsdom; Playwright uses the real one.

## 14. Bundle and loading (2026-11-15)
Entry bundle `index` (582 kB, 168 kB gzip) holds React, Recharts and the simulation page; `pages` (41.7 kB) is the designer, loaded on the first designer route; `Canvas` (181.9 kB, 58 kB gzip + CSS) is loaded only when the Canvas tab opens. A browser test asserts this. Four runtime dependencies, all used. Recharts is the largest avoidable cost on first load and is intentionally not split yet (ND-36).

## 15. Engine default, legacy warning and input bounds (2026-11-16)
**Engine selection.** `POST /api/scenarios` stores `{"engine": "agent", ...policy}` when the client names no engine (`engine/__init__.DEFAULT_ENGINE`). `main.engine_of(policy)` decides what a *stored* scenario runs on: `agent` only when its policy says so, otherwise `legacy` — so scenarios stored before the change are never reinterpreted, and the run snapshot keeps the policy that was used. Responses carry `engine` and `warnings`.
**PC-36 warning.** `engine.models.legacy_engine_warnings(nodes, lanes)` reports, per tier, parallel sellers that some buyer can choose between (the case where the legacy engine's single-source, capacity-blind, lowest-key rule collapses the tier to one node). It appears as `legacy_engine_warnings` on every network response, as `warnings` on legacy scenarios and on their run responses, and as a notice in the scenario builder when the legacy engine is selected. It never blocks a run.
**Input bounds (PC-05).** All limits are constants in `supplymind/limits.py`, published at `GET /api/limits` and enforced in the API layer only (engines untouched): seed −2³¹…2³¹−1; ≤ 300 nodes, ≤ 1,500 lanes, ≤ 50 disruptions per scenario; horizon ≤ 1,000; disruption start/duration/ramp ≤ 1,000, demand-spike multiplier ≤ 20, transport delay ≤ 365 days, outage/capacity fractions in 0…1; disruptions that cannot have an effect are refused (start on or after the horizon, `capacity_loss` on a retailer); names ≤ 200, descriptions ≤ 5,000 characters; node units ≤ 10⁷, demand ≤ 10⁵/day, money values ≤ 10⁶, bom ≤ 100; lane lead time ≤ 365; every float must be finite; ids beyond 2⁶³−1 are 404; paging bounds on events/decisions/runs/scenarios (default page 1,000 for lists); compare ≤ 20 runs; request bodies ≤ 2 MB (413). **Work budget:** a *synchronous* run is limited to lanes × horizon ≤ 100,000 (env `SUPPLYMIND_MAX_LANE_DAYS`; a measured request took 32 s for 166,000 lane-days) and refused with a pointer to the job endpoint; a scenario (and so a background job) may be up to 1,000,000 lane-days and at most 50 jobs may be active — see §16. Errors: 422 bodies no longer echo the offending value (an echoed `NaN` used to crash the error response itself), and any unexpected exception returns a structured 500 `{detail: {errors, error_id}}` with the traceback only in the server log; a failed run leaves no partial rows.

## 16. Background simulation runs (PC-07, 2026-11-16)

**Status: implemented and tested.** `supplymind/jobs.py`, table `jobs`, endpoints below, the *Background jobs* card in the simulate page.

**Choice: a database-backed job queue executed by worker threads inside the API process.** SupplyMind is a single-process SQLite application; the job table gives persistence (status survives a page reload and a restart), atomic claiming and cancellation without Redis, Celery or a second process. A process pool was considered and rejected for now: it would need its own result transport and crash handling for little gain at this scale. Consequences, stated plainly: workers share the GIL with the API (see *Performance*), and the design assumes **one API process** (`uvicorn --workers N>1` is not supported: start-up recovery would fail another process's running jobs).

**Lifecycle.** `queued → running → completed | failed | cancelled` (and `queued → cancelled`). A terminal job never changes again.

| Endpoint | Behaviour |
|---|---|
| `POST /api/scenarios/{id}/jobs` | Freezes the network and scenario **now** (`jobs.snapshot`, the same structure as `runs.network_snapshot`), checks readiness, the job work budget and that the engine accepts the configuration (422 otherwise, before queueing), and queues the job. 201 = new job. 200 = an equivalent job is returned instead: same `Idempotency-Key` header, or an identical frozen configuration that is still queued/running (`deduplicated: true`). 429 when 50 jobs are already active. |
| `GET /api/jobs?status=&scenario_id=&network_id=&limit=&offset=` | Newest first; `status` may be a state, `active` or `all`. Compact bodies (no snapshot). |
| `GET /api/jobs/{id}` | `status`, `progress {day,total,fraction}`, `created_at/started_at/finished_at`, `attempts`, `cancel_requested`, `error {code,message,error_id?}`, `run_id`, `retry_of`, engine, scenario/network names and hash. |
| `GET /api/jobs/{id}/run` | The completed job's run (same body as `GET /api/runs/{id}`); 409 otherwise. The run is also in `GET /api/runs` and openable, compared and traced like any run. |
| `POST /api/jobs/{id}/cancel` | Queued: cancelled immediately. Running: `cancel_requested` is set and the worker stops at its next progress check (≤ 1 s); 409 once finished. |
| `POST /api/jobs/{id}/retry` | New job from the **stored snapshot** of a failed or cancelled job (never the current network); 409 otherwise. |

The synchronous `POST /api/scenarios/{id}/run` is unchanged for small runs (lanes × horizon ≤ 100,000, `SUPPLYMIND_MAX_LANE_DAYS`); larger ones are refused with a message pointing at the job endpoint. A scenario can be created up to **1,000,000 lane-days** (`SUPPLYMIND_MAX_JOB_LANE_DAYS`), which is the largest run at all; at most 50 jobs may be queued or running (`SUPPLYMIND_MAX_ACTIVE_JOBS`). Both are published at `GET /api/limits`.

**Reliability rules (each has tests in `tests/test_jobs.py`).**
* *Snapshot, not the live network:* the worker builds its engine from `jobs.snapshot`; the resulting `Run.network_snapshot` is that same object. Editing, archiving or deleting-by-archiving the network after submission changes nothing. A network with queued/running jobs cannot be deleted (409); retry of a job whose scenario was deleted is refused.
* *No duplicate execution:* claiming is one conditional `UPDATE … WHERE status='queued'`; two threads racing for the same job cannot both get `rowcount 1` (tested with real threads on a file database). Submissions are de-duplicated by idempotency key and by identical active configuration.
* *Atomic result:* the Run, its events and decisions and the job's `completed` status are written in **one transaction**, guarded by `WHERE status='running' AND worker_id=<me> AND cancel_requested=false`. A job that was cancelled, swept or taken over meanwhile writes nothing; a storage error rolls back and the job is `failed` (`storage_error`). Failed/cancelled jobs never leave runs, events or decisions behind.
* *Failures are visible, never successes:* an engine `ValueError` → `failed/invalid_configuration` (message shown); any other exception → `failed/internal_error` with a reference id (traceback only in the server log).
* *Restart:* at start-up every job still `running` belongs to a dead process and is marked `failed/interrupted` (never completed, never silently re-run); queued jobs are picked up by the new workers; the user retries interrupted jobs explicitly. While running, workers heartbeat (`heartbeat_at`, ≥ 1 per second); a sweeper fails jobs whose heartbeat is older than 60 s (`stalled`), and a worker that wakes up after being swept cannot write anything.
* *Engines:* `Simulation.run` and `AgentSimulation.run` gained an optional `progress(days_done, horizon)` callback called after each simulated day; it does not touch any decision logic (a job's run is identical to the synchronous run of the same scenario: tested for both engines on metrics, time series, events and decision traces).

**Frontend.** "Run simulation" now creates the scenario and queues a job (button busy only while submitting, protected against double clicks, one idempotency key per click). The *Background jobs* card lists the network's jobs (loaded from the server, so they are there after a reload or after leaving the page) with a status badge, a progress bar, error text, *Cancel*, *Retry* and *Open run*; unfinished jobs are polled every second (stops when none is unfinished; a failed poll shows a message and retries). A job submitted from the page opens its run automatically when it finishes; others appear in the run history.

**Performance (measured 2026-11-16, real uvicorn, 2 workers, Windows, template-derived networks).**
| Network, horizon | Engine | Run time | Submit | API latency during the job (median / max) |
|---|---|---|---|---|
| template, 13 lanes × 1,000 d | legacy / agent | 0.10 s / 0.56 s | 27 / 12 ms | 19 / 22 ms ; 30 / 229 ms |
| 74 lanes × 365 d (27,010 lane-days) | legacy / agent | 0.28 s / 1.7 s | 22 / 26 ms | 31 / 90 ms ; 68 / 538 ms |
| 456 lanes × 365 d (166,440 lane-days; refused synchronously) | legacy / agent | 0.9 s / 7.0 s | 59 / 91 ms | 33 / 896 ms ; 295 / 1,016 ms |

Submission always returns in ≈ 10–100 ms regardless of run size. During a long *agent* job the API stays available but slows (median ≈ 0.3 s, worst ≈ 1 s, from GIL sharing), which is the price of staying in-process.

**Limitations (honest list).** One API process only; CPU-bound workers share the GIL with request handling; there is no run-time limit for a single job other than the work budget (a hung engine is only detected by heartbeat loss if the worker thread itself stops, a runaway loop still heartbeats); no priorities or fairness between users (there are no users); interrupted jobs are failed, not resumed; progress is per simulated day and written about once a second; cancelling a running job takes effect within ~1 s, not instantly; finished jobs are never deleted (the list shows the newest 20 per network, 8 in the UI); the Monte-Carlo batch of PC-08 is not built.

## 17. Monte-Carlo batches (PC-08, 2026-11-16)

**Status: implemented and tested.** `supplymind/montecarlo.py` (execution, state), `supplymind/mcstats.py` (statistics), tables `batches` and `batch_trials`, endpoints below, the *Monte Carlo experiments* card in the simulate page. Methodology and statistics: `METRICS_METHODOLOGY.md` §9.

**Reuse, not a second job system.** Batch trials are executed by the *same worker threads* as ordinary jobs (`jobs.Workers._loop`): a worker takes an ordinary job first and only when none is queued claims a trial. The claim is the same atomic conditional `UPDATE`; the finish is the same guarded write (`status='running' AND worker_id=<me>`); heartbeats, the stale sweeper and the start-up recovery (running → `failed/interrupted`, never completed) are shared. Trial concurrency is bounded by `trial_slots()` (`SUPPLYMIND_MC_SLOTS`, default *workers − 1*, at least 1): with the default two workers one worker is always free for ordinary jobs. With a single worker a running trial (typically < 2 s, up to a few seconds on large networks) can delay an ordinary job by at most that long.

**Lifecycle.** Trial: `queued → running → completed | failed | cancelled`. Batch (derived from its trials by `refresh_batch`, never set independently): `queued` (nothing started) → `running` → `completed` (all trials completed) | `failed` (finished with failed trials: partial results are still reported and flagged) | `cancelled`. Cancel: queued trials are cancelled at once, running trials stop at their next progress check (≤ 1 s), completed trials and their statistics are kept. Retry: `POST /api/batches/{id}/retry-failed` re-queues only failed trials (same seed, same frozen configuration; completed trials are never re-run; refused for a cancelled batch).

| Endpoint | Behaviour |
|---|---|
| `POST /api/scenarios/{id}/batches` | `{mode: monte_carlo|paired, trials ≤ 500, seed_strategy: sequential|explicit, base_seed | seeds, confidence, baseline?, treatment?}`. Validates policy, disruptions, seeds, engine acceptance and the work budget (trials × arms × lanes × horizon ≤ 10,000,000 lane-days, `SUPPLYMIND_MAX_BATCH_LANE_DAYS`; ≤ 5 active batches) before queueing (422/429). `Idempotency-Key` supported (200 = same batch). |
| `GET /api/batches`, `GET /api/batches/{id}` | List (compact) / one batch with progress counts and `results` (statistics of the completed trials, computed on read from the stored per-trial summaries, never stored). |
| `GET /api/batches/{id}/trials[/{n}]` | Trials with seed, status, attempts, duration, error and per-arm KPI summary. |
| `POST /api/batches/{id}/cancel`, `/retry-failed` | As above. |
| `POST /api/batches/{id}/trials/{n}/jobs?arm=` | Reproduce one arm of one trial as an ordinary job (full detail). |

Deleting a network with an active batch is refused (409); batch results count as history, so a network with batches is archived, not deleted. Engines are unchanged (no code in either engine was modified for PC-08).

**Performance (measured 2026-11-16, real server, 2 workers, 1 trial slot, Windows).** Paired experiments with an all-supplier 120-day outage, 365-day horizon: **legacy**, template, 100 pairs (949,000 lane-days): 33 s (3.0 trials/s); **agent**, template, 100 pairs: 175 s (0.57 trials/s, ≈ 1.6 s per pair: outage runs are far slower in the agent engine than undisturbed ones); agent, 74 lanes, 30 pairs (1.6 M lane-days): 251 s (≈ 8 s per pair); agent Monte Carlo, 456 lanes, 10 trials (1.7 M lane-days): 172 s (≈ 17 s per trial). Submission 30–130 ms. While a batch runs, API requests take a median 0.3–0.8 s (max 1.0–1.8 s) because trials share the GIL; reading the full results costs 25–55 ms. An ordinary job submitted during a batch completed in 3.5 s versus 1.5 s alone (jobs are served first but slowed by the shared interpreter; they are not starved). **The original performance target (100 seeds of a 45-node network in < 60 s with 4 workers) is not met for the agent engine**: one trial slot, one interpreter. Raising workers does not help CPU-bound threads; a process pool would, and is the first thing to do if batch throughput matters.

**Limitations.** Single API process (as §16); trials are CPU-bound Python sharing the GIL with the API, so polling the results of a large batch while it runs is slow; only 1 trial runs at a time with the default two workers (raise `SUPPLYMIND_WORKERS`/`SUPPLYMIND_MC_SLOTS` for throughput, which slows the API further); a single trial is not interruptible faster than ≈ 1 s; aggregates are recomputed on each read (cheap up to 500 trials); full event logs of trials are not stored (re-run as a job); no batch-level resume of interrupted trials other than the explicit retry; no cross-batch comparison view; no statistical test beyond the paired t-interval.

## 18. Order-flow ledger and benchmark v1.1 (PC-48/PC-49, 2026-11-16)
`AgentSimulation` keeps a world-level ledger of order flows per (seller, buyer) updated where messages and goods pass (order bus, carrier hand-off, arrival); `sourcing.flows` in the run metrics reports ordered / accepted / rejected / ignored / cancelled / queued / shipped / in transit / received / unfulfilled with reconciliation checks (`METRICS_METHODOLOGY.md` §10). Monte-Carlo trial summaries add `supplier_ordered`, `supplier_received`, `supplier_rejected`, `max_supplier_share`, `flows_reconciled`; stored runs without them stay valid (None). `mcstats` gains `paired_t_test` and `holm_adjust`. The v1.1 benchmark runs through the same batch machinery (`ms_experiments.py`, `tools/run_ms_benchmark.py --benchmark v1.1`); no API route or schema changed.

## 19. Concentration metrics (PC-51, 2026-11-16)
`engine/concentration.py` holds the pure definitions (share statistics, buyer / tier / window blocks); `AgentSimulation._concentration()` feeds it from `_pair_flows()` (the PC-49 ledger) and from a per-day record of the same ledger events (`_flow_day`, recording only). The result is `metrics.sourcing.concentration` (own version 1; `sourcing.version` stays 2), exposed unchanged by the run API; `montecarlo.summarize` adds nine scalar fields (`conc_hhi_*`, `conc_shift_hhi`, `conc_top1/top2/active_accepted`, `rejection_rate`, `unserved_rate`), `None` for runs stored before PC-49/PC-51 and for the legacy engine. No route or schema changed; the run fixtures were regenerated from the real API. `tools/run_concentration_study.py` is the pre-specified descriptive study (frozen v1.2.0 definition, seeds 9000–9029).

## 20. Recovery reporting (PC-52, 2026-11-16)
`engine/recovery.py` holds pure functions: `report(resilience, horizon)` classifies PC-42's stored per-episode recovery (it adds no rule), `aggregate(reports)` summarises one arm per episode index, `compare(a, b)` compares two arms of the same engine on the same seeds. Both engines add `metrics.recovery` next to `metrics.resilience`; `montecarlo.summarize` stores it per trial (derived on the fly from a stored PC-42 v3 block for runs stored earlier) and `aggregate()` returns `results.resilience.recovery`. No route or schema changed; the run fixtures were regenerated from the real API. `tools/run_recovery_study.py` is the pre-specified descriptive study (frozen v1.2.0 definition, seeds 10000–10029).

## 21. Procurement intent and attempts (PC-55, 2026-11-16)
`engine/intent.py` (pure, agent-local) holds `IntentBook`: requirements, per-order slices, the unmet pool and the dealing order that apportions an order's outcomes to its slices. `Buyer` (agents.py) owns one book and updates it from what the buyer itself sees (placing orders, `ORDER_ACK`, `CANCEL_ACK`, write-offs, deliveries); no decision reads it, and a test replaces the whole attribution by a trivial one without changing any event. The ORDER body carries `serves` (the slices; sellers ignore it); `AgentSimulation._send` counts them as `intended` / `retried` / `reallocated` in the PC-49 ledger (per pair and per day) and `_intent()` reconciles the buyers' books against that ledger, allowing for answers still travelling at the horizon (`metrics.sourcing.intent`, own version 1; `sourcing.version` 2 and `concentration.version` 1 unchanged). `engine/concentration.py` adds the `intended` basis, `shift_intended_to_accepted`, `shift_requested_vs_intended` and the `intent` block; `montecarlo.summarize` adds `conc_hhi_intended`, `conc_shift_intended_to_accepted`, `reorder_share`. No route or schema changed; the run fixtures were regenerated from the real API. `tools/run_intent_study.py` is the pre-specified follow-up study (frozen v1.2.0 definition, seeds 11000–11029).

## 22. Attribution conventions for intent (PC-59, 2026-11-17)
`IntentBook(buyer, convention)` (engine/intent.py) supports `reference` (production, PC-55), `pending_aware`, `fifo_any` and `proportional`. `Buyer` keeps the reference book in `intents` and, only when `AgentSimulation(intent_conventions=...)` asks (default off), read-only alternative books in `alt_intents`, fed by the same acknowledgements, cancel-acks, write-offs, deliveries and decisions; `pending_aware` additionally calls `Buyer._shortfall_part` (a read-only recomputation of the buyer's own plan with the confirmed-unmet units counted as inbound; the position is shadowed for one call and always restored). No decision, event, ledger field or default output changes; when requested, `metrics.sourcing.intent_sensitivity` holds the supplier-tier concentration block of every convention, built by the unchanged `concentration.tier_block` from ledger rows whose intent fields come from that convention's book, plus a reconciliation of every book against the ledger. No route, schema or fixture changed. `tools/run_intent_sensitivity_study.py` is the pre-specified study (frozen v1.2.0, seeds 12000-12029).

## 23. Recovery stock-threshold calibration instrument (PC-57, 2026-11-17)
`engine/recovery_calibration.py` is a pure, read-only **analysis instrument**: from the stored daily series (`inventory`, `demand`, `served`) and the disruption windows it re-evaluates PC-42's recovery for a different stock fraction (or a supplied common reference) and separates the service-only, stock-only and combined recovery days. It is a separate implementation of PC-42's rule (the module constants are pinned to the production ones; at 0.5 it equals `compute_resilience` and PC-52's classification on every study run). It is not wired into any engine, route, schema, stored output or frontend, and it is not a second recovery definition: the definition stays `engine/metrics.py` v3. `tools/run_recovery_calibration_study.py` is the pre-specified study (frozen v1.2.0, seeds 13000-13029).
