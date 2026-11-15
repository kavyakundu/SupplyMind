# Resilience benchmark network (PC-09, 2026-11-16)

**Status: implemented and tested.** Definition: `backend/supplymind/benchmark.py` (version **1.0.0**, fingerprint `definition_hash()`); template id `resilience_benchmark` (`POST /api/networks/from-template/resilience_benchmark`); runner: `backend/tools/run_benchmark.py`; committed results: `docs/benchmark_results_v1.0.0.json`; tests: `backend/tests/test_benchmark.py`.

**What this is not.** It is *plausible for the model*, **not calibrated** to any real supply chain: no real data were used and none is claimed. It was **not designed to favour either engine**, and no minimum advantage for the agent engine was assumed or required. The default template (`four_tier`) is untouched (a test pins it) and remains the demo network.

## 1. Why a second network
It was found that the default template absorbs a 20-day outage of its main supplier in every tested seed (fill rate 1.000, sd 0): its supplier capacity is 2.8× total demand (200 per supplier for 72 units/day), the backup supplier alone could carry the whole chain, and every tier holds generous stock. On such a network "no effect" says nothing about the engines. The benchmark is a separate network whose buffers are sized by a *standard rule*, not by what a 20-day outage needs.

## 2. Topology (14 nodes, 14 lanes; all node types the engines support)
```
S1 Primary supplier ───4d, cap 260──► M1 Main factory ──2d──► W1 Central warehouse ──2d──► D1 ──1d─► R1 (55/day)
S2 Regional alternative ─3d, cap 50─►  (cap 230)          ▲                              │       └1d─► R2 (40)
S1 ───────────────5d, cap 60──► M2 Contract factory ──4d──┘                              │       └2d─► R3 (25)
S3 Overseas alternative ─9d, cap 30─►  (cap 60, 0.9/unit lane)                           └──2d──► D2 ──1d─► R4 (35)
                                                                                                     └2d─► R5 (30)
                                                                                                     └1d─► R6 (15)
```
* **Suppliers**: S1 primary (capacity 260 = 1.3× demand, reliability 0.97, price 10); S2 regional alternative (capacity 50 = 25 % of demand, lead 3 d, reliability 0.94, price 12.5); S3 overseas alternative (capacity 30 = 15 %, lead 9 d, reliability 0.92, price 11).
* **Manufacturers**: M1 main (capacity 230 = 1.15× demand), M2 contract (capacity 60 = 0.30× demand, dearer 0.9/unit lane). `bom_ratio` 1.
* **Warehouse** W1 (storage 1,900, ≈ 1.5 × its order-up-to level), **distributors** D1 (serves R1–R3, demand 120) and D2 (R4–R6, demand 80), **retailers** with different mean daily demand 55, 40, 25, 35, 30, 15 (total 200), price 30, stock-out penalty 10, holding cost 0.3 (as in the template).
* **Lanes** have lead times of 1–9 days and capacities from 30 to 260 units/day (each ≥ the flow it normally carries, except the deliberately small alternative lanes).
* Horizon 120 days; every disruption starts at day 30 (days 0–29 are warm-up/steady state); seeds `1000…1029` (explicit, distinct); 30 trials per experiment.

## 3. Sizing rules and assumptions (every number is an input or follows from these)
| Item | Rule / assumption |
|---|---|
| Demand | Per-retailer Poisson mean (the only demand model the engines have). "Different demand patterns" therefore means different **levels** (and so different relative variability); there is no seasonality, trend or correlation across stores — not supported by the engines. |
| Stock | For a node with downstream flow μ, inbound lead time L, review period R = 3 days: **s = ⌈μ(L+1) + 1.65·√(μ(L+1))⌉**, **S = s + ⌈3μ⌉**; initial inventory = round((s+S)/2); storage = 1.5·S rounded up to 100 (retailers 3·S). Each node holds lead-time demand plus a textbook 95 % safety stock; nothing is set low to force stock-outs, nothing is set high to hide them. `reorder_point`/`order_up_to` are used literally by the legacy engine and by the agent engine when `replenishment = s_S`; the agent engine's default (forecast base-stock) uses its own forecasts. |
| Capacity | Primary supplier 1.3× demand, main factory 1.15× demand: comfortable headroom when nothing is wrong. Alternatives are *qualified for a minor volume share* (25 % and 15 % of demand, plus the contract factory 30 %), so they can soften an outage but cannot replace the primary. |
| Reliability | 0.97 / 0.94 / 0.92, advertised = actual (no trust gap is built in). |
| Costs/prices | Alternatives cost +25 % and +10 % per unit and have dearer lanes; selling price 30, penalty 10 (template values). |
| Disruptions | Durations and magnitudes are stated per experiment; the 20-day outage length is the one originally specified for this benchmark (PC-09), the other lengths come from a sweep (5, 10, 20, 40 days) so the reader can see where the effect begins instead of trusting one arbitrary choice. |

**Design history (disclosed).** The first draft gave the alternatives 45 % and 30 % of demand and a 30 %-share contract factory. On 3 seeds the 20-day outage was absorbed again (fill rate 1.000/1.000/1.000 in the agent engine, ≤ 37 lost units in the legacy engine): with alternatives able to carry three quarters of demand the question the benchmark exists to ask could not be asked. Before any experiment was recorded the alternatives were re-sized to the *minor share* convention above (25 % / 15 %, contract factory 30 %). That is a judgement about plausibility (a qualified second source seldom carries most of the volume), made **after seeing** that the first draft hid the effect; it is not a calibration and it is why `S2`/`S3` are small. No parameter was changed after the committed results were produced, and no parameter depends on an engine's response.

## 4. Experiments (`benchmark.EXPERIMENTS`; all use the PC-08 batch implementation)
Each experiment is a paired batch (same explicit seeds in both arms; baseline = same network without the disruption unless stated), except A.
| Id | Treatment (disruption from day 30) | Baseline |
|---|---|---|
| A | none (30 seeds) | — (Monte Carlo only) |
| B | S1 supplier outage, 20 days | no disruption |
| B-5d … B-40d | the same outage for 5, 10, 20, 40 days (dose-response) | no disruption |
| C | S1 outage, alternatives S2/S3 available | the same S1 outage with S2 and S3 down for the whole run ("no alternative supply") |
| C2 | S1 outage, `rerouting` on | the same outage, `rerouting` off (the buyers' *reaction*, separated from the mere existence of alternatives) |
| D1 | transport delay +4 days on every lane into/out of W1, 20 days | no disruption |
| D2 | main factory M1 at 50 % capacity, 20 days | no disruption |
| E | demand ×2 at R1 and R2, 15 days | no disruption |
| F | S1 outage 20 days **and** +3 days transport delay at M1 from day 35 for 20 days | no disruption |

Reproduce everything (≈ 4 minutes, one command, from `backend/`):
```bash
python tools/run_benchmark.py --out ../docs/benchmark_results_v1.0.0.json
```
`--engines agent`, `--only B,C`, `--trials 10`, `--no-sweep` narrow it. `tests/test_benchmark.py` fails if the committed results no longer match `definition_hash()`.

## 5. Results (30 matched trials, seeds 1000–1029, 95 % t-intervals of the mean paired difference; treatment − baseline)
All 24 batches per run completed 30/30 trials; **0 failed, 0 cancelled**. Differences are shown in percentage points of fill rate and units/currency. "better/worse/equal" counts pairs (the metric's good direction).

### Agent engine
| Exp | Fill-rate change | Lost sales (units) | Operating profit | Lowest system inventory |
|---|---|---|---|---|
| A (healthy) | level 100.00 % (sd 0) | 0 (sd 0) | 379,939 (sd 2,607) | 1,570 (sd 104) |
| B outage 20 d | −3.43 pts [−3.98, −2.88]; 0/30 better | +823 [+691, +956] | −16,797 [−20,072, −13,522] | −1,513 [−1,555, −1,470] |
| B-5d / 10d | 0.00 pts (30/30 equal) / −0.00 [−0.01, 0.00] | 0 / +1 [−1, +2] | −705 / +1,266 | −42 / −616 |
| B-40d | −14.83 pts [−15.75, −13.92] | +3,554 | −91,201 [−96,900, −85,502] | −1,570 (stock reaches 0) |
| C alternatives on vs off | **+7.06 pts [+5.73, +8.39]**; 30/30 better | −1,691 [−2,009, −1,373] | +35,585 [+26,596, +44,574] | +57 |
| C2 rerouting on vs off | −0.13 pts [−1.57, +1.32] (**no detectable effect**) | +32 [−315, +379] | +623 [−8,281, +9,527] | −104 |
| D1 delay +4 d at W1 | −0.54 pts [−0.66, −0.42] | +129 [+101, +157] | −1,785 [−2,843, −728] | −612 |
| D2 factory at 50 % | −0.20 pts [−0.28, −0.12]; 24 worse / 6 equal | +48 [+28, +68] | −2,130 [−2,896, −1,365] | −848 |
| E surge ×2 at R1, R2 | −2.29 pts [−2.41, −2.17] | +581 [+550, +613] | **+11,958** [+11,025, +12,891] (more sales) | −153 |
| F combined | −3.96 pts [−4.45, −3.46] | +948 [+830, +1,066] | −20,083 [−23,429, −16,737] | −1,551 |

### Legacy engine
| Exp | Fill-rate change | Lost sales (units) | Operating profit | Lowest system inventory |
|---|---|---|---|---|
| A (healthy) | level 99.97 % (sd 0.05) | 6 (sd 11) | 372,453 (sd 2,672) | 2,239 (sd 82) |
| B outage 20 d | −4.21 pts [−4.90, −3.51]; 0/30 better | +1,010 [+842, +1,178] | −19,497 [−23,627, −15,368] | −1,799 |
| B-5d / 10d | 0.00 / 0.00 (30/30 equal) | 0 / 0 | −1,089 / −92 | −204 / −806 |
| B-40d | −23.57 pts [−24.81, −22.34] | +5,656 | −138,634 | −1,865 |
| C alternatives on vs off | +1.61 pts [+1.00, +2.22]; 29/30 better | −386 [−534, −239] | +6,053 [+2,387, +9,718] | +44 |
| C2 rerouting on vs off | identical to C (the legacy `rerouting` flag *is* its use of alternatives) | | | |
| D1 | −0.45 pts [−0.54, −0.35] | +107 [+85, +129] | +1,517 [+922, +2,112] (lower stock held; not a service gain) | −887 |
| D2 | −0.43 pts [−0.53, −0.33] | +103 [+78, +128] | −7,408 [−8,229, −6,586] | 0 (not binding on stock) |
| E | −1.35 pts [−1.44, −1.26] | +344 [+322, +366] | +18,772 [+18,190, +19,353] | −159 |
| F | −6.17 pts [−6.76, −5.57] | +1,480 [+1,336, +1,624] | −32,053 [−35,503, −28,604] | −1,847 |

Further facts from the same results file: demand was identical in every one of the 30 pairs of B, C, D1, D2 and F in both engines (E is coupled, not identical, by design). Agent engine, outage: mean detection lag 1.6 days (30/30 trials detected; the legacy engine has no detection, it is omniscient). Resilience classification per trial (single-run, PC-02): agent B 25 absorbed + 5 recovered (mean recovery 3.4 days over trials that recovered), legacy B 20 absorbed + 10 recovered; F: 30/30 recovered, mean recovery 15.1 d (agent) and 18.3 d (legacy). Upstream ordering in E (peak 7-day ordered volume ÷ undisturbed mean, 10 seeds): agent retailers 1.11 → 1.60, distributors 1.19 → 1.62, warehouse 1.30 → 1.66, manufacturers 1.39 → 1.44; legacy retailers 1.16 → 1.49, distributors 1.30 → 1.62, warehouse and manufacturer 1.36 → 1.69 — orders amplify upstream in both engines (this supplementary figure is *not* the PC-03 bullwhip metric, which excludes disrupted days by definition).

### What the results say — and do not say
* **The benchmark exposes effects.** Every disruption lowers service with intervals that exclude zero in both engines (B, C, D1, D2, E, F), except where the buffers cover it: 5- and 10-day outages are absorbed (fill 100.00 % both engines), 20 days costs ≈ 3–4 points, 40 days ≈ 15–24 points. That ordering (monotone in outage length) is the dose-response a benchmark should show, and it locates the system's cover at roughly 10–20 days.
* **Delayed propagation.** Service does not fall during the outage but *after* it (in three of the four legacy seeds inspected the first day below 95 % was day 54–56, after the outage ended on day 50), because stock drains tier by tier. Consequently the single-run resilience classification (which looks at the disruption window) calls 25/30 (agent) and 20/30 (legacy) B trials "absorbed", while the paired baseline shows a 3–4 point loss in **every** trial. This is a measured limitation of the window-based PC-02 classification and the reason paired baselines matter; the metric is *not* changed here.
* **Alternative supply helps, and costs.** C: with S2/S3 available the agent engine loses 7.1 points less service (30/30 pairs), the legacy engine 1.6 points less; purchases rise (agent +26.8k, legacy +14.1k spend over the run) because alternatives are bought at higher prices and in additional volume. Benefit is bounded: even with alternatives the 20-day outage still costs 3.4 (agent) / 4.2 (legacy) points.
* **The buyers' reaction (C2) matters in the legacy engine but not detectably in the agent engine** (interval spans zero; 9 better / 21 worse pairs is within noise): the agent buyers re-source after rejections regardless of the flag in this scenario. This is a statement about this benchmark and this policy, not about agents in general.
* **Combined (F)** is worse than the outage alone in the legacy engine (−6.17 vs −4.21 pts, intervals do not overlap) but **not distinguishable from B in the agent engine** (−3.96 [−4.45, −3.46] vs −3.43 [−3.98, −2.88]; intervals overlap). A cascading amplification is therefore demonstrated for one engine only.
* **Surge (E)** reduces service at the surged stores (−2.3 / −1.4 pts) while *raising* operating profit (+12k / +19k) because the extra demand that is served is profitable: lost-sales and profit move in opposite directions, which is why both are reported.

## 6. The two engines on this benchmark (not a contest)
Differences that explain outcomes, from the code and `LEGACY_ENGINE_INVESTIGATION.md`:
| Aspect | Legacy engine | Agent engine |
|---|---|---|
| Information | Central, omniscient: failures are known immediately; no messages, no detection lag | Independent agents, delayed messages, restricted information; failures are detected via rejections/status updates (mean lag 1.6 d here) |
| Supplier selection | Every order of a tier goes to **one** best-ranked source (lowest key among equals); no splitting | Scored sourcing with learning; may use several suppliers; reacts to detected failures |
| Capacity | Orders ignore seller capacity (the seller ships what it can; the rest is backlog); storage limits ignored | Orders respect known capacity and storage limits |
| Ordering rule | (s, S) with the node's literal `reorder_point`/`order_up_to` | Forecast-based base-stock by default (`s_S` available) |
| Rerouting flag | Controls whether alternatives are used at all | Controls reaction to detected failure only |
| Demand streams | Different random streams from the agent engine for the same seed (verified: 2,817 vs 2,864 units for seed 3 on the template) | — |
So the legacy engine is a *simplified reference model*, and its results on this benchmark differ from the agent engine's for several reasons at once (A shows 99.97 % vs 100 %; the legacy engine holds ~40 % more stock, 2,239 vs 1,570 at its low point). **No difference above should be read as "agent intelligence".** In particular the agent engine's better service under B and C is confounded with capacity-awareness and detection mechanics, and its decision quality is still under validation (see `SIMULATION_ENGINE.md` §2.2).

## 7. Reproducibility and versioning
A benchmark result is identified by `(version, definition_hash)`. The definition contains the network (every node and lane field), the sizing assumptions, the experiments with their disruptions, the horizon, the 30 explicit seeds and the engine configurations. `tests/test_benchmark.py` asserts that the committed results file carries the current hash. **Any change to a parameter, an experiment, a seed or a rule must bump `BENCHMARK_VERSION` and regenerate `benchmark_results_v<version>.json`; old result files stay as they are so history remains interpretable.** Trials are deterministic: the same code and definition reproduce the numbers (tested).

## 8. Limitations
* Not calibrated to real data; the sizing rules are textbook conventions, and the minor-share capacities of the alternatives are a stated judgement (see design history).
* One topology, one demand model (Poisson levels only), one horizon, a 20-day main window; the outcomes depend on all of them. The sweep covers outage length only; no sweep of buffers, lead times or alternative capacity is recorded (lead-time and capacity effects are verified qualitatively by tests, not swept).
* 30 trials per experiment: intervals are Student-t intervals assuming roughly normal means (see `METRICS_METHODOLOGY.md` §9); for metrics with many ties or zero variance (healthy fill rate) the interval is degenerate.
* Comparisons across engines are comparisons of different models; engine streams are not matched.
* The within-run resilience classification misses delayed propagation (§5); it was not changed here.
* Transport "capacity restriction" is only available as a *node* capacity loss; lane capacity cannot be disrupted by the model. Lead-time effects are tested by changing the network, not by a disruption.

### Update 2026-11-16 (PC-42): the single-run label corrected
The table above of single-run outcomes (agent B: 25 absorbed / 5 recovered; legacy 20 / 10) was produced by metrics v2 and is kept in `benchmark_results_v1.0.0.metrics-v2.json`. With the corrected v3 definition (`METRICS_METHODOLOGY.md` §3.6) the **same 30 seeds** give: agent B-20d **30/30 recovered** (mean recovery 26.3 days, was 3.4), 30/30 with delayed impact; legacy 30/30 recovered (42.5 days, was 8.7); 5- and 10-day outages stay `absorbed` 30/30 in both engines (the 10-day outage needs 4.6 / 0.9 days to rebuild stock but loses no service); the 40-day outage is `recovered` 30/30 for the agent engine (25.2 days) and **`not_recovered` 30/30 for the legacy engine because stock is not rebuilt within the 120-day horizon** (censored: `horizon_ended_before_recovery`). The paired consistency check finds 0 absorbed trials with a larger matched loss in B, C, E and F; D2 has 1 marginal case per engine (≤ 2× the label's own tolerance). The benchmark definition (and its hash) is unchanged; only the metric definition changed, so `benchmark_results_v1.0.0.json` now records `metrics_version: 3`.

### Update 2026-11-16 (PC-10): decision-policy experiments on this benchmark
Seven supplier-selection/sourcing policies were compared with the shared rule on matched seeds (development 2000–2029, validation 1000–1029) in experiments A, B, B-40d and F: `docs/AGENT_POLICY_METHODOLOGY.md` §6, `docs/policy_experiments_v1.0.0.json`. Result in one line: single-source procurement is much worse in outages (−5.6 to −11.7 pts fill rate); diversified, risk-aware, cost- and reliability-focused selection are not detectably different from the shared rule on service; the role-objective policy costs 10–15k of profit for no service gain; cost-focused selection saves ≈ 3k in healthy operation. The benchmark itself (definition and hash) is unchanged. It cannot show a benefit of diversification: each buyer has at most two suppliers and the second is smaller, slower and dearer (PC-43).
