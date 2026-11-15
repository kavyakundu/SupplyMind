# SupplyMind — Product Requirements Document

**Version:** 0.1 · **Status:** Core requirements and the documented benchmark functionality are implemented. Remaining gaps include result export (F14), network lifecycle features and advanced designer interactions. Agent decision quality, parameter calibration and real-world applicability have not been validated. See §10 for the requirement-level status.

## 1. Vision
SupplyMind is a multi-agent simulation platform for supply chain decision intelligence. Users model a network of suppliers, manufacturers, warehouses, distributors and retailers; every node is an agent that makes explainable, deterministic decisions each simulated day.

> **Status of the "independent agents" claim (2026-11-15).** The first slice (`legacy` engine) used one central rule set — agents were data records, not independent actors. The `agent` engine now implements agents with their own state, beliefs, decision history and policies, communicating only by delayed messages (see `SIMULATION_ENGINE.md`). "Independent" is demonstrated by tests (no references between agents, step-order invariance, behaviour that depends on message delay) but is not sandboxed, and agent objectives are implicit (service-level targets and promise-keeping), not profit-maximising or learned. Users inject disruptions, watch events propagate, and compare scenarios on cost, fulfilment, inventory and resilience.

## 2. Users
- **Supply chain analyst** — builds networks, runs what-if experiments, needs defensible numbers.
- **Operations planner** — stress-tests sourcing and buffer policies.
- **Student / researcher** — studies bullwhip effect and resilience; needs reproducibility (seeded runs) and transparent decisions.

## 3. Goals / Non-goals
Goals: engine-centric product; deterministic, seeded, reproducible runs; every decision carries a human-readable rationale; persistence of networks, scenarios, runs; scenario comparison.
Non-goals (MVP): LLM agents, multi-tenant auth, real ERP integration, geospatial routing, ML forecasting.

## 4. Functional requirements
| ID | Requirement | Priority |
|----|-------------|----------|
| F1 | CRUD supply chain networks: nodes (5 types) and lanes (edges with lead time, cost, capacity) | P0 |
| F2 | Per-node configuration: capacity, initial inventory, reorder policy (s,S), reliability, unit cost, holding cost | P0 |
| F3 | Discrete-time simulation engine (daily ticks), seeded RNG | P0 |
| F4 | Agents: Supplier, Manufacturer, Warehouse, Distributor, Retailer with distinct decision logic | P0 |
| F5 | Stochastic customer demand at retailers (Poisson-like, seeded) | P0 |
| F6 | Disruptions: supplier outage, demand spike, transport delay, capacity loss; with start day/duration/target | P0 |
| F7 | Event log of every order, shipment, delivery, stockout, decision with rationale | P0 |
| F8 | Metrics: fill rate, stockouts, avg inventory, total cost breakdown, supplier reliability (on-time %), resilience score | P0 |
| F9 | Persist scenarios and runs; retrieve results and event log | P0 |
| F10 | Scenario comparison (baseline vs. disruption/policy variants) with metric deltas | P1 |
| F11 | Frontend: network editor/viewer, scenario builder, run viewer with timeline charts and event feed, comparison view | P0/P1 |
| F12 | Sourcing resilience: backup supplier selection when primary fails | P1 |
| F13 | Sample/template networks | P1 |
| F14 | Export results (JSON/CSV) | P2 |
| F15 | Monte-Carlo batch runs with confidence bands | P2 |

## 5. Non-functional requirements
- Determinism: same network + scenario + seed ⇒ identical results (tested).
- Performance: 50 nodes × 365 days under 5 s.
- Explainability: each decision event stores `reason` and inputs.
- Runs locally with one command each for backend and frontend; SQLite default.
- Test coverage of the engine's core invariants (inventory conservation, determinism).

## 6. Core domain model
Network → Nodes, Lanes. Scenario = Network + horizon + seed + Disruptions + policy overrides. Run = executed Scenario → Metrics, daily Timeseries, Events.

## 7. Simulation semantics (summary)
Each day: (1) apply/expire disruptions, (2) receive shipments arriving today, (3) retailers realize demand, (4) agents run decision step (reorder if inventory position ≤ s, order up to S, choose supplier by reliability/cost/lead-time score), (5) upstream agents fulfil orders from stock (partial allowed, backlog tracked), (6) producers manufacture within capacity, (7) record costs and metrics.

Resilience score (the original definition, superseded by the resilience index in `METRICS_METHODOLOGY.md` §3; heuristic) = fill rate over the impact window (first disruption start → sustained recovery) × 1/(1 + recovery_days/30); with no disruption it equals the fill rate. Disruption targets are validated (outage → supplier, demand spike → retailer). Cost comparisons use operating cost (holding + transport + stockout), since purchase cost falls when a starved chain delivers less.

## 8. Success criteria for MVP
User can load a template network, add a supplier-failure disruption, run baseline and disrupted scenarios, see event propagation and a metric comparison in the UI, with everything persisted.

## 9. Risks
Scope creep in agent behaviour → keep decision rules small and unit-tested. Chart/UI effort → use a lightweight chart lib. Bullwhip realism → accept simplified dynamics for MVP.


---

## 10. Requirement status after the agent-architecture phase (2026-11-15)

| ID | Requirement | Status |
|----|-------------|--------|
| F1 | CRUD networks | API: done. UI: done (Phases 2–3: form designer and canvas, drafts, archive instead of delete). Not built: un-archive, permanent delete of networks with history |
| F2 | Per-node configuration | Done incl. new `storage_capacity`, `unit_price`, `advertised_reliability`, `service_level_z` (agent engine) |
| F3 | Seeded discrete-time engine | Done (two engines; reproducibility tested) |
| F4 | Agents with distinct logic | **Agent engine: done** (per-type classes, messages, beliefs). Legacy engine: central rules |
| F5 | Stochastic demand | Done, exact Poisson, coupled across scenarios |
| F6 | Disruptions | Done: outage (full/partial), demand spike, transport delay, capacity loss; **severity ramp** (agent engine) |
| F7 | Event log with reasons | Done; new message-level events (acks, rejections, status, detection, write-offs, expedites) |
| F8 | Metrics | Done + profit, bullwhip, supplier acceptance/on-time vs promise, detection lag, false suspicions, beliefs-vs-truth |
| F9 | Persistence | Done |
| F10 | Scenario comparison | Done; shows disruptions + policy per run, warns on seed mismatch, rejects incompatible runs |
| F11 | Frontend | Builder with agent-policy controls, run view with agent panels, compare |
| F12 | Backup supplier / resilience | **Done in agent engine** (observed-performance selection, order splitting, failure detection) |
| F13 | Templates | Five templates (four-tier, resilience benchmark, multi-supplier benchmark v1.0.0, v1.1.0 and v1.2.0); all define node storage capacities, retailer prices and supplier advertised reliability |
| F14 | Export | Not started |
| F15 | Monte-Carlo | Done: see F27 |

### New requirements introduced
* **F16 Information asymmetry:** buyers learn of supplier failures only through messages (reject acks, delayed status updates, time-outs, late deliveries); signalling regime and lag are scenario policies. *Done.*
* **F17 Storage capacity:** per-node limit respected by ordering, with refusal-and-return of overflow. *Done (agent engine).*
* **F18 Bullwhip analysis:** per-tier order-variability ratio and a smoothing policy parameter. *Done.*
* **F19 Policy visibility:** every run's disruptions and policy shown in history and comparison. *Done.*
* **F20 Agent introspection:** decision history, buyer beliefs vs truth. *Done:* per-agent decision trace (own reasoning, filterable, linked to the graph and day scrubber; capped at 1000 decisions per agent) plus beliefs-vs-truth.

* **F21 History is never deleted by deleting a network (decision 2026-11-15):** a network without runs is deleted; a network with runs is *archived* (read-only: no edits, no new scenarios or runs) and keeps its scenarios, runs, events, decision traces and comparisons. Archived networks and their runs are listable. There is no permanent-delete for a network with history in this phase, and no un-archive yet. *Backend done; UI planned (ND-31).*

* **F22 Network designer (form-based):** create, edit, validate (backend), save drafts, reopen, duplicate, delete/archive networks without a canvas; archived networks viewable read-only with their history. *Done (Phase 2); canvas editing: see F23.*

* **F23 Visual network canvas:** drag-and-drop node placement, drag-to-connect with direction rules and explanations, selection/move/delete, zoom/pan/fit, per-tier node summaries, layout persistence, kept in sync with the form editor (one shared state), keyboard and small-screen alternatives. *Done (Phase 3).*

* **F24 Engine selection (2026-11-16):** the independent-agent engine is the default for new scenarios without an explicit engine; the legacy engine is a reference/comparison engine (explicit selection; stored scenarios keep their engine) with a warning on networks that have parallel nodes in a tier. Agent decision quality is under validation (not a claim of optimality). *Done.*
* **F25 Input bounds (PC-05, 2026-11-16):** all inputs have documented bounds (`GET /api/limits`); no input produces HTTP 500; oversized synchronous runs are refused. *Done.*
* **F26 Background runs (PC-07, 2026-11-16):** a run can be queued as a job, survives page reloads and server restarts (interrupted jobs are reported as failed, never as successes), shows progress, can be cancelled and retried, and opens as a normal run when complete. *Done* (single API process; see `TECHNICAL_ARCHITECTURE.md` §16).
* **F27 Monte-Carlo and paired experiments (PC-08, 2026-11-16):** run a scenario over N seeds (≤ 500) as a persistent batch, optionally paired with a baseline (same seeds, no disruption or a different policy/engine), with mean/median/sd/percentiles, t-intervals, paired differences and the share of trials where the treatment is better; progress, cancel, retry of failed trials, reproduction of any trial as a normal run. Results are simulation statistics with stated assumptions, not proof of superiority. *Done* (see `METRICS_METHODOLOGY.md` §9).

### Changed definitions
* Resilience score, operating cost and profit definitions: see `METRICS_METHODOLOGY.md` §§1–3 and `SIMULATION_ENGINE.md` §3.
