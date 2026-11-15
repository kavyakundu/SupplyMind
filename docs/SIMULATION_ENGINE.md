# SupplyMind — Simulation Engine

Two engines coexist. Scenarios choose with `policy.engine`. **The agent engine is the primary engine and the default for every NEW scenario that omits `policy.engine`** (decided 2026-11-16, evidence in `LEGACY_ENGINE_INVESTIGATION.md`; the API stores `engine: "agent"` in the scenario's policy). Scenarios *stored* without the key (created before that date) keep running on `"legacy"`, and `policy.engine = "legacy"` still selects it explicitly. The legacy engine is a reference/comparison engine. **Status of the agent engine:** architecturally independent and well tested, but the *quality* of its decisions (supplier choice, buffering) is still being validated (PC-08…PC-12): treat its results as consistent and explainable, not yet as optimised or calibrated.

| | `legacy` (`engine/simulation.py`) | `agent` (`engine/agent_sim.py`, `engine/agents.py`) |
|---|---|---|
| Structure | one class, `if node.type == …` branches, central scheduler | one object per node, own state/policy/history, message passing |
| Information | omniscient (instant outage knowledge) | restricted: only own state + delivered messages |
| Status | frozen, 90 regression tests, used as baseline | new; see "Implemented vs planned" at the bottom |

---

## 1. Architecture proposal (design)

### 1.1 Principles
1. **An agent sees only (a) its own state, (b) its static contracts (who it can buy from / sell to, nominal lane lead time and cost, catalogue price), (c) messages delivered to its inbox, (d) its own physical condition (e.g. "my capacity is 0 today").** It never receives a reference to the world, to another agent, or to ground-truth disruptions affecting others.
2. **All interaction is a structured message** (`Message(kind, sender, receiver, sent, deliver, body)`) with latency ≥ 1 day, so no agent can react to another agent's same-day action. Consequence (tested): the order in which agents are stepped within a day cannot change the outcome.
3. **Goods move only through the Logistics agent.** Sellers hand shipments over; Logistics owns them until delivery. This makes unit conservation checkable in one place.
4. **Deterministic and explainable.** Every random draw is a pure function of `(seed, node, day, tag)`; every decision records a human-readable reason and its inputs.
5. **No distributed infrastructure.** A day loop in one Python process; the "bus" is a dict keyed by delivery day.

### 1.2 Day loop
```
1  environment: compute each node's own Condition + lane delays from disruptions (ground truth, kept in the world)
2  arrivals: Logistics releases shipments whose ETA is today as DELIVERY messages
3  bus: messages whose deliver-day is today go into each agent's inbox
4  each agent (any order): handle inbox → local work → decide → emit messages / hand goods to Logistics
5  Logistics: dispatch handed-over goods per lane (capacity, delay, expedite decision), send notices
6  accounting + invariants
```

### 1.3 Message catalogue
| Kind | From → To | Meaning | Latency |
|---|---|---|---|
| `ORDER` | buyer → seller | qty, buyer's days-of-cover (urgency) | 1 d |
| `ORDER_ACK` | seller → buyer | accepted / partial / rejected, promised ship & delivery day | `ack_delay` (1 d) |
| `CANCEL` / `CANCEL_ACK` | buyer ⇄ seller | withdraw unshipped quantity | 1 d / `ack_delay` |
| `SHIP_NOTICE` | Logistics → buyer | qty, ETA | 1 d |
| `DELAY_NOTICE` | Logistics → buyer | ETA later than promised | 1 d |
| `DELIVERY` | Logistics → buyer | the goods (or returned goods to seller) | on ETA |
| `DELIVERY_CONFIRM` | Logistics → seller | delivered on day X (feeds seller's own reliability record) | 1 d |
| `STATUS` | supplier → customers | `down` / `up` (only if `outage_signalling=explicit`) | `status_delay` (2 d) |

### 1.4 Agents
| Agent | Observation space | Actions | Decision policy | State transitions |
|---|---|---|---|---|
| **Supplier** | own capacity today (incl. outage/ramp), inbox (orders, cancels, delivery confirms), own backlog | accept/partial/reject order, ship, broadcast status, quote promise dates | accepts ≤ `capacity × max_backlog_days − backlog`; promise = queue position ÷ capacity + lane lead + **quote buffer from its own measured on-time rate**; FIFO shipping; random production hiccups from its reliability | `up → down → up`; queue grows/drains; own OTD EWMA |
| **Manufacturer** | stock (raw/finished), inbox, own scorecards of its suppliers | order raw, produce within capacity, accept/ship finished | buyer policy (below) + accepts ≤ available-to-promise | raw → finished (BOM), storage-bounded |
| **Warehouse** | stock, storage limit, inbox, downstream order lines | order, accept orders, **allocate** stock | buyer policy; allocation **fair-share** when stock < requests | storage ≤ capacity invariant |
| **Distributor** | same as warehouse | same | buyer policy; allocation **needs-first** (lowest buyer days-of-cover served first) | |
| **Retailer** | own demand and sales (incl. turned-away customers), stock, inbox | order, serve customers | base-stock with forecast (below) | lost sales on stock-out |
| **Logistics** | handed-over shipments, **its own lanes' current delay** (only agent with this access), lane capacity | dispatch (standard/expedite), queue, deliver, notify | expedite iff standard ETA misses the promised date and expedite is faster | queue → moving → delivered |

**Buyer policy (shared by Manufacturer/Warehouse/Distributor/Retailer; each agent has its own instance and state):**
- *Forecast:* moving average of observed daily demand (retailer: its sales + turned-away customers; others: units requested in orders received), window `forecast_window`.
- *Target:* `f·(L+1) + z·σ·√(L+1)` with `L` = lead time **observed** from its own past orders.
- *Order:* `f + (target − position)/smoothing_days` when position < target (proportional smoothing damps the bullwhip); capped by free storage; legacy `(s,S)` selectable for comparison.
- *Supplier selection:* score = 0.4·reliability + 0.2·lead + 0.2·cost + 0.2·fill. In `learning=observed` mode reliability/lead/fill are the **buyer's own EWMA observations** from acks and deliveries (prior 0.85, weight 4); in `learning=advertised` mode the supplier's catalogue claim is trusted and never updated.
- *Information channels for failures:* reject ack, `STATUS down`, ack time-out, overdue delivery (promised date + grace). Failures mark the supplier *suspect* for `suspect_days`; open orders are cancelled and re-sourced; unacknowledged cancels are written off.

### 1.5 Policy configuration (stored with each scenario)
`engine, replenishment (base_stock|s_S), outage_signalling (explicit|silent), status_delay, ack_delay, ack_timeout, overdue_grace, suspect_days, learning (observed|advertised), rerouting, expedite, smoothing_days, forecast_window, max_backlog_days, allocation (override)`.

---

## 2. Implemented vs planned (as of 2026-11-15)

### 2.1 Implemented and tested
| Area | What exists | Evidence |
|---|---|---|
| Agent objects | `Supplier`, `Manufacturer`, `Warehouse`, `Distributor`, `Retailer`, `Logistics` classes in `engine/agents.py`; each has its own state, scorecards/beliefs, order book, ledger and capped decision history (with human-readable reasons) | `tests/test_agents.py` (127 tests) |
| Restricted information | `AgentEnv` is the only handle (`send, emit, handoff, uniform, condition, lane_delay`). Agents never import the world; none holds a reference to another agent; only Logistics may read lane delays; an agent's `condition()` is its own capacity/demand only | AST import test, object-graph reachability test, env-interface test, `PermissionError` test |
| Messaging | 9 message kinds, all with latency >= 1 day (enforced), policy-controlled latencies; every interaction is a message | latency-spy test, message/event count equalities |
| Independence | Stepping agents in reversed or shuffled order gives identical metrics, timeseries and (sorted) events | `test_stepping_order_cannot_change_the_outcome` - this test found a real flaw (inbox was ordered by emission order); fixed with content-based inbox order |
| Information asymmetry | Buyers learn of failures only via reject acks, delayed `STATUS` broadcasts, ack time-outs and overdue deliveries. A supplier can be `explicit` or `silent`. Detection lag, false suspicions and never-detected pairs are measured | tests below + experiment A |
| Supplier policy | accepts <= capacity x `max_backlog_days` - backlog; partial/reject acks; promise date = queue / capacity + lane lead + a quote buffer derived from **its own** measured on-time rate; random production hiccups derived from its reliability; announces status | tests |
| Buyer policy | forecast base-stock with proportional smoothing, `(s,S)` selectable; supplier scorecards (reliability, fill, lead) learned from messages; `observed` vs `advertised` trust; learned capacity hints -> order splitting across suppliers; failure belief -> cancel + re-source; forgetting factor so old failures fade; sole-source buyers do not self-block | tests, mutation checks |
| Warehouse / Distributor | allocation: fair-share vs needs-first (lowest buyer days-of-cover first) vs FIFO, overridable by policy; throughput limit (`capacity` x current capacity multiplier) | tests |
| Storage | `storage_capacity` per node (0 = unlimited); orders capped to free space including in-transit; deliveries beyond free space are refused and **returned through Logistics**; invariant `on_hand <= capacity` checked every day | tests incl. refusal path |
| Logistics | per-lane capacity queue, delay awareness, standard vs expedite decision (expedite iff the standard ETA misses the promised date and expedite is faster; premium cost tracked), ship/delay notices, delivery confirms | tests |
| Realism | revenue and gross profit (`unit_price`), stockout penalty as goodwill on top of lost margin, operating cost; disruption **severity** (partial outage fraction, `ramp` days); bullwhip metric per tier | tests, experiments B-D |
| Decision trace | each agent's decisions with reasons persisted (`decisions` table, cap 1000/agent) and browsable in the UI per agent, kind and day | API + engine tests, browser |
| Visibility | scenario `policy` (engine, replenishment, signalling, lag, trust, expedite...) and disruptions are shown in the runs table, run header and comparison; policy validated by the API | API tests, browser |
| Supplier metrics | acceptance rate, units ordered/accepted/rejected/shipped, on-time versus the *promise*, cancelled orders, supplier's own OTD estimate; buyer beliefs vs truth shown in the UI | tests |
| Conservation and reproducibility | conservation, non-negativity and storage invariants checked every day over 72 (seed x disruption x policy) combinations plus the refusal case; same seed gives identical output; demand coupled across scenarios | tests |

### 2.2 Not implemented / honest limits
* **"Independent" is enforced by convention and tests, not by a sandbox.** `AgentEnv` holds bound methods of the world; nothing in Python prevents an agent calling them in ways the tests do not probe. What *is* demonstrated: no imports, no references, step-order independence, and behaviour that depends on message delay.
* **Objectives are implicit.** Buyers target a service level (`service_level_z`) via base-stock; suppliers aim to keep promises. No agent maximises profit or adapts its objective; no learning beyond scorecards (no RL, no negotiation, no pricing).
* **One carrier, no route choice.** `Logistics` is a single agent for all lanes; "route evaluation" is limited to standard-vs-expedite on a given lane (the network model has one lane per pair).
* **Remaining information leaks (by design, documented):** static contracts (nominal lane lead time and cost, catalogue price, advertised reliability) are public; retailers know their typical demand as a prior; every agent starts from its `(s,S)` parameters until it has demand history; retailers observe turned-away customers (uncensored demand); buyers report their own days-of-cover on orders and sellers trust it.
* **Deterministic channels:** latency is fixed per policy; messages are never lost or corrupted.
* **Single product, one aggregate raw input per manufacturer (`bom_ratio` = raw units per finished unit; exact cumulative consumption since 2026-11-16, see `METRICS_METHODOLOGY.md` §8), no BOM branching, no production lead time or setup.**
* **Legacy engine unchanged:** it still ignores storage, signalling, ramps and profit; it is no longer the default (since 2026-11-16) but remains selectable as the reference engine.
* **Cost:** the agent engine is about 5x slower than legacy (measured as of 2026-11-15, 50 nodes x 365 days: 1.2 s engine, 1.6 s through the API including 51,679 stored events, versus 0.2 s legacy). Fine for interactive use. Monte-Carlo batches (up to 500 trials) have since been implemented (`METRICS_METHODOLOGY.md` §9); their throughput is limited by this CPU cost, because trials run serially in one process by default (one trial slot with the default two workers). Batch timings for specific configurations are recorded in `TECHNICAL_ARCHITECTURE.md` §17; they are records of those runs, not a general performance guarantee.
* **Not verified:** the agent engine against real-world data; parameter calibration (all numbers are illustrative); behaviour on networks with cycles of sourcing, multiple products, or more than two tiers of suppliers.

## 3. Experiments run on the finished engine (template network; 8 seeds)

### A. Limited information and recovery (S1 outage days 30-90; backup S2 capacity 90, lead 6; lean starting stock; horizon 160)
| Regime | Fill rate (mean / worst seed) | Detection lag | Gross profit |
|---|---|---|---|
| Legacy engine, omniscient instant reroute (reference) | 0.984 / 0.982 | 0 (by construction) | n/a |
| Legacy engine, blind | 0.707 / 0.673 | never | n/a |
| Agent, no disruption | 0.997 / 0.995 | - | 173,780 |
| Agent, explicit signalling, status lag 1 d | 0.997 / 0.995 | 1.0 d | 163,503 |
| Agent, explicit, status lag 5 d | 0.997 / 0.995 | 2.9 d | 164,333 |
| Agent, explicit, status lag 20 d | 0.997 / 0.995 | 2.9 d | 164,373 |
| Agent, **silent** failure, ack time-out 3 d | 0.990 / 0.974 | 6.9 d | 163,130 |
| Agent, **silent**, ack time-out 8 d | **0.844 / 0.562** | 11.9 d | 128,406 |
| Agent, learning only (no explicit rerouting) | 0.990 / 0.940 | never formally detects; rejections lower the supplier's score | 161,445 |
| Agent, naive (trusts catalogue, no rerouting) | **0.647 / 0.611** | never | 71,923 |

Reading: (1) with explicit signalling a slow status broadcast hardly matters, because the **reject ack** reveals the outage within about 3 days; (2) a *silent* failure costs 5-10 extra days of discovery, and with slow time-outs fill drops by about 15 points (worst seed by 43); (3) buyers that trust the catalogue and never react lose about a third of demand; (4) learning from experience alone is almost as good as explicit rerouting. Findings that changed the design: a first version produced dozens of **false suspicions** (a downstream shortage looks like a supplier failure to sole-source buyers) and **permanent distrust** of a recovered supplier; both were fixed (sole-source rule, forgetting factor) and are regression-tested.

### B. Bullwhip (ratio of order-CV to consumer-demand-CV; no disruption)
| Policy | Retailer | Distributor | Warehouse | Manufacturer | Avg inventory |
|---|---|---|---|---|---|
| Legacy engine `(s,S)` | 7.2 | 13.4 | 19.4 | **19.4** | - |
| Agent `(s,S)` | 6.5 | 12.5 | 18.1 | 18.0 | 876 |
| Agent base-stock, smoothing 1 | 3.5 | 6.5 | 10.9 | 15.8 | 1,415 |
| Agent base-stock, smoothing 3 (default) | 2.1 | 3.1 | 5.0 | **6.8** | 950 |
| Agent base-stock, smoothing 6 | 1.6 | 2.3 | 4.0 | 5.6 | 849 |

Forecast-based ordering with proportional smoothing cuts factory-tier amplification by about 65% at equal service. Residual amplification (6.8x) comes from lumpy order thresholds and forecast lag; it is reduced, not eliminated.

### C. Storage capacity (S1 outage days 30-80)
Unlimited: average inventory 926, holding cost 25,585. Template limits: 896 / 24,699. Tight (W1 500, M1 800, retailers 60): **687 / 18,187**, fill still 1.000 and profit +9,957 - the template was over-stocked; no refusals occurred because ordering respects free space (the refusal path is exercised by unit tests).

### D. Cost realism (gross profit; price 30, stockout goodwill 10)
No disruption 170,283 · all suppliers out days 30-80 **70,782 (fill 0.663)** · demand +100% 199,536 · transport +4 d 146,790 (expedite premium 3,130). Disruptions now reduce the headline metric instead of appearing cheaper (see `METRICS_METHODOLOGY.md` §1 for the earlier definition).

## 4. Known behaviour of the legacy engine on networks with parallel nodes (2026-11-16)
Each buyer orders its whole quantity from the best-ranked source (score on reliability, lead time, cost; ties broken by the lowest node key) and never considers the seller's capacity or backlog. In a tier of *identical* parallel nodes every buyer therefore chooses the same seller, so the tier behaves like a single node (the others idle, their stock unused). On the 45-node network this caps the whole chain at one supplier's capacity (400/day against 540/day demand): fill 0.74 versus 0.99 for the agent engine. This is a property of the legacy ordering rule, not an implementation error: with capacities no tier can exhaust and a reorder point that covers the lead time, legacy and agent engines agree within one point. Full evidence: `LEGACY_ENGINE_INVESTIGATION.md`. Do not use the legacy engine to judge networks with parallel nodes.
