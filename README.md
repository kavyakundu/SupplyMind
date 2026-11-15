# SupplyMind

Multi-agent supply chain simulation platform: model a network of suppliers, manufacturers, warehouses, distributors and retailers, inject disruptions, watch agents decide and communicate, and compare scenarios.

Use it to compare how sourcing and replenishment policies perform when suppliers fail, capacity shrinks or demand surges.

Documentation lives in `docs/`: product requirements (`PRD.md`), architecture (`TECHNICAL_ARCHITECTURE.md`, `SIMULATION_ENGINE.md`), methodology (`METRICS_METHODOLOGY.md`, `AGENT_POLICY_METHODOLOGY.md`), benchmarks (`BENCHMARK_NETWORK.md`, `MULTI_SUPPLIER_BENCHMARK.md`, `MULTI_SUPPLIER_BENCHMARK_V1_1.md`, `MULTI_SUPPLIER_BENCHMARK_V1_2.md`), the network designer (`NETWORK_DESIGNER.md`) and the legacy-engine investigation (`LEGACY_ENGINE_INVESTIGATION.md`).

The order-flow ledger (§10), supplier concentration (§11), recovery reporting (§12), procurement intent and its sensitivity (§§13–14), recovery-threshold and horizon studies (§§15–16) and supplier-learning validation (§17) are documented in `docs/METRICS_METHODOLOGY.md`.

## Requirements
- Python 3.14 (developed and tested on 3.14; direct Python dependencies listed in `backend/requirements.txt`)
- Node.js 22 and npm (frontend dependencies are locked in `frontend/package-lock.json`)

## Install

Backend (from the repository root):
```bash
cd backend
python -m venv .venv
# Windows:  .venv\Scripts\activate        macOS/Linux:  source .venv/bin/activate (untested)
pip install -r requirements.txt
```

Frontend:
```bash
cd frontend
npm ci
npx playwright install chromium     # only needed for browser tests; on Linux use: npx playwright install --with-deps chromium
```

## Run

Backend API on http://127.0.0.1:8001 (SQLite file `supplymind.db`, override with `SUPPLYMIND_DB`):
```bash
cd backend
python -m uvicorn supplymind.main:app --port 8001
```

Frontend on http://localhost:5173 (proxies `/api` to the backend; override the target with `VITE_API_PROXY`):
```bash
cd frontend
npm run dev
```

## Network designer
Open the app and use **Networks** to create or edit a network. Two views of the same network: **Forms** (lists, per-type fields, connections table) and **Canvas** (drag nodes from the toolbar, drag from a node's right dot to another node's left dot to connect; zoom, pan, fit). Validation comes from the backend; incomplete networks can be saved as drafts but cannot be simulated. Positions are saved with the network and never affect results.
Every run stores an immutable snapshot of the network and scenario it ran with, so editing a network never changes past runs, traces or comparisons. Deleting a network that has runs **archives** it (read-only, history kept, listed under **Archived**); there is no un-archive or permanent delete yet. The designer and the canvas library are loaded only when needed.

## Engines
Scenarios choose an engine with `policy.engine`:
- `agent` — **the primary engine and the default for every new scenario that does not name an engine** (since 2026-11-16): independent agents that communicate by delayed messages, with restricted information, storage limits, supplier learning and profit metrics. Its *decision quality* (are its policies good, not merely consistent?) is still being validated; see `docs/SIMULATION_ENGINE.md` §2.2 and `docs/AGENT_POLICY_METHODOLOGY.md` before drawing strategic conclusions from it.
- `legacy` — the original central rule-based engine, kept as a **reference/comparison engine** and selectable with `policy.engine = "legacy"`. It sends every order to a single best-ranked source and ignores capacity, so on networks with parallel nodes it is limited (the API and UI warn); see `docs/LEGACY_ENGINE_INVESTIGATION.md`. Scenarios stored before 2026-11-16 without an engine keep running on it.

## Background runs
"Run simulation" queues the run as a **background job** (persistent, in the same API process: no Redis/Celery). The *Background jobs* card shows queued / running (with progress) / completed / failed / cancelled, lets you cancel or retry, and survives a page reload or leaving the page; a finished job's run appears in the run history. API: `POST /api/scenarios/{id}/jobs`, `GET /api/jobs[/{id}[/run]]`, `POST /api/jobs/{id}/cancel|retry`. The network and scenario are frozen at submission, so editing the network afterwards does not change the run. Small runs can still use the synchronous `POST /api/scenarios/{id}/run`. After a server restart, jobs that were running are reported as **failed (interrupted)** and can be retried. Run one API process only. Details and limits: `docs/TECHNICAL_ARCHITECTURE.md` §16. Set `SUPPLYMIND_WORKERS` (default 2; 0 disables the workers) to change the number of worker threads.

## Agent decision policies
By default every agent in the agent engine uses the shared supplier-selection rule. Scenarios may opt in to **role objectives** (`policy.decision_policy: "role"`), selection profiles (`cost`, `reliability`, `risk_aware`), sourcing rules (`single`, `primary_backup`, `diversified`) and per-role / per-agent overrides; sourcing decisions then carry a structured trace (observations, beliefs, objective, constraints, alternatives, selection, state change) at `GET /api/runs/{id}/decisions` (`detail`). In the original resilience benchmark, no alternative policy was detectably better than the default on service, and some cost money: see `docs/AGENT_POLICY_METHODOLOGY.md`. Reproduce: `python tools/run_policy_experiments.py --split validation` (from `backend/`).

## Resilience benchmark
`resilience_benchmark` (template, `POST /api/networks/from-template/resilience_benchmark`) is a separate 14-node network with a primary and two alternative suppliers, two factories, finite storage and six retailers of different sizes, plus experiments A, B, C, C2, D1, D2, E and F with committed results for both engines. Run it with `python tools/run_benchmark.py` from `backend/`. It is *plausible for the model, not calibrated to real data*. See `docs/BENCHMARK_NETWORK.md`.

## Multi-supplier benchmark v1.2

A synthetic, frozen scenario with tight supplier capacity and lean inventory buffers, designed so that no policy reaches full service in the disrupted experiments.

**Network (16 nodes):** 4 suppliers → 2 manufacturers → 2 warehouses → 2 distributors → 6 retailers. Mean demand is 200 units a day.

| Supplier | Capacity per day | Reliability r (stoppage model) | Advertised r | Unit price | Base lead time (days) |
|---|---|---|---|---|---|
| S1 Value | 70 | 0.94 | 0.94 | 10.0 | 4 |
| S2 Steady | 60 | 0.99 | 0.99 | 11.8 | 6 |
| S3 Express | 40 | 0.96 | 0.96 | 11.5 | 2 |
| S4 Bulk | 80 | 0.88 | **0.97** | 9.4 | 7 |

In the agent engine, a supplier's reliability *r* controls how often it stops shipping: each day it has orders waiting and is not in an outage, it starts a stoppage with probability (1 − *r*) / 2, lasting one to three days, during which nothing ships. It is not an on-time-delivery rate, and buyers cannot see it; they either learn their own estimate from deliveries or, in advertised mode, rely on the advertised figure.

Deliveries to the second plant take one day longer. Total supplier capacity is 1.25 times mean demand, and S4 overstates its reliability.

**Experiments** (120-day horizon):

| ID | Scenario |
|---|---|
| A | Healthy operations |
| B | S1, the preferred supplier, fails for 60 days |
| C | S4, the cheapest supplier, fails for 60 days |
| D | Every supplier at 50% capacity for 40 days |
| E | Overlapping failures of S1, S4 and S3 |
| F | S1 and S4 fail together for 40 days, then recover |
| G | Trust gap: observed against advertised beliefs |
| H | S1 fails while demand surges at three retailers |
| I | Control: ample capacity and generous stock buffers |

## Benchmark findings

Mean fill rate on the 30 validation seeds (8000–8029), agent engine:

| Exp. | shared | single | primary_backup | cost | reliability | diversified | risk_aware | role |
|---|---|---|---|---|---|---|---|---|
| A | 0.895 | 0.657 | 0.889 | 0.880 | 0.893 | 1.000 | 1.000 | 1.000 |
| B | 0.845 | 0.643 | 0.849 | 0.846 | 0.860 | 0.979 | 0.980 | 0.954 |
| C | 0.851 | 0.635 | 0.854 | 0.855 | 0.864 | 0.975 | 0.973 | 0.948 |
| D | 0.812 | 0.564 | 0.811 | 0.771 | 0.827 | 0.929 | 0.929 | 0.909 |
| E | 0.822 | 0.634 | 0.821 | 0.813 | 0.829 | 0.952 | 0.952 | 0.925 |
| F | 0.758 | 0.589 | 0.760 | 0.763 | 0.772 | 0.885 | 0.886 | 0.868 |
| G | 0.895 | 0.657 | 0.889 | 0.880 | 0.893 | 1.000 | 1.000 | 1.000 |
| H | 0.797 | 0.593 | 0.801 | 0.795 | 0.812 | 0.927 | 0.928 | 0.905 |
| I | 1.000 | 0.985 | 1.000 | 0.966 | 0.999 | 1.000 | 1.000 | 1.000 |

Policies were compared with `shared` using paired t-tests on fill rate and operating profit, with Holm correction across 132 tests. 76 remained significant at 0.05:

| Compared with `shared` | Tests | Significantly higher | Significantly lower |
|---|---|---|---|
| `diversified` | 18 | 16 | 0 |
| `risk_aware` | 18 | 17 | 0 |
| `role` | 18 | 16 | 0 |
| `cost` | 18 | 1 | 3 |
| `single` | 18 | 0 | 17 |
| `primary_backup` | 18 | 0 | 0 |
| `reliability` | 18 | 0 | 0 |
| Advertised-belief variants (experiment G) | 6 | 2 | 4 |
| **Total** | **132** | **52** | **24** |

How to read this:

- In experiments A–H, `diversified`, `risk_aware` and `role` each had higher mean fill and higher mean operating profit than `shared`, in every one of the 30 paired seeds; all 48 of these comparisons remained significant after Holm correction. (A and G are the same healthy simulation for these policies.)
- They did so with more stock: in experiment B, `diversified` held about 1,060 units of average inventory against 671 for `shared`.
- The pattern did not carry over to control experiment I, where capacity is ample: fill was essentially equal and profit differences were small, with only `risk_aware`'s (+6,386) significant.
- **No policy wins everywhere.** `cost` was significantly worse than `shared` on both metrics in D, yet in I it earned the highest mean profit (+21,436) with lower fill. `single` was significantly worse in 17 of its 18 comparisons.
- Means are descriptive; "significant" here means supported after correction for 132 comparisons, on 30 seeds of one synthetic network. It does not show general superiority.

## Limitations

- **Synthetic scenarios.** The bundled and benchmark networks are synthetic. Demand is simulated rather than derived from real supply-chain data.
- **Modelling conventions, not real-world calibration.** Parameters, policy weights and recovery thresholds are modelling choices, not values calibrated against real supply-chain data.
- **No real-world validation.** Results have not been validated against real supply chains and should not be used to guide operational decisions.
- **Decision quality is not established.** Tests verify that agents behave as designed, and benchmarks compare policies in synthetic scenarios. Neither establishes that the policies are effective in practice.
- **Single-process architecture.** Simulations run in worker threads inside one API process and share its resources with request handling. Running multiple API processes against the same SQLite database is not supported. At startup, a process marks jobs and Monte Carlo trials left in the `running` state as interrupted; work is not automatically resumed, although it can be retried.
- **Local-development security model.** There is no authentication or user management. Cross-origin requests are restricted to the configured local development addresses.

## Monte Carlo experiments
The *Monte Carlo experiments* card runs the current scenario over many seeds (up to 500 trials) as a background batch, either on its own (spread of outcomes) or **paired** with a baseline (same seeds; default baseline = no disruption; or a different engine/rerouting for a strategy comparison). It shows mean, median, SD, percentiles, a confidence interval of the mean and, for paired runs, the mean paired difference with its interval and the share of trials in which the treatment was better. These are statistics of simulated trials, with their assumptions stated on the page; they are not proof that one strategy is better. Comparing the two engines compares their operating assumptions and their random demand streams are not matched. Any trial can be re-run as an ordinary run. API: `POST /api/scenarios/{id}/batches`, `GET /api/batches[/{id}[/trials]]`, `POST /api/batches/{id}/cancel|retry-failed`. Details: `docs/METRICS_METHODOLOGY.md` §9, `docs/TECHNICAL_ARCHITECTURE.md` §17.

Input bounds (sizes, seeds, magnitudes) are listed at `GET /api/limits` and in `docs/TECHNICAL_ARCHITECTURE.md` §15.

See `docs/SIMULATION_ENGINE.md` for the design, what is implemented versus planned, and experiment results.

## Tests

| What | Command (from) | Needs a running server? |
|---|---|---|
| Backend (engines, API, contract) | `python -m pytest -q -p no:warnings` (`backend/`) | no |
| Frontend type checks (src + e2e) | `npm run typecheck` (`frontend/`) | no |
| Frontend unit/component tests | `npm test` (`frontend/`) | no |
| Frontend production build | `npm run build` (`frontend/`) | no |
| Browser tests (Playwright, Chromium) | `npm run test:e2e` (`frontend/`) | starts its own backend (temp DB, port 8101) and Vite (port 5273) |
| Typecheck + unit tests + build | `npm run test:ci` (`frontend/`) | no |

Frontend tests run against fixtures generated from the real API (`backend/tests/frontend_fixtures.py`); a backend test fails if the API drifts from them. Regenerate with `cd backend && python tests/frontend_fixtures.py`. See `docs/TECHNICAL_ARCHITECTURE.md` §9.

**Verification status.** The suites above pass on Windows 11 with Python 3.14.6 and Node.js 22.14.0. Not yet verified: a first-time installation of the dependencies from the package registries, and running on Linux or macOS. The included GitHub Actions workflow targets Linux and has not yet been run.

## Continuous integration
`.github/workflows/ci.yml` runs automatically on pull requests, on pushes to `main`/`master`, and on manual dispatch (Actions tab → CI → Run workflow):

1. **Backend** — `pip install -r backend/requirements.txt`, then the full pytest suite (in-memory databases, no secrets).
2. **Frontend** — `npm ci`, `npm run typecheck`, `npm test`, `npm run build`.
3. **Browser** — after both of the above pass: Playwright Chromium install and `npm run test:e2e` against the real backend; the HTML report and traces are uploaded as an artifact if it fails.

CI status: see the Actions tab of the GitHub repository.
