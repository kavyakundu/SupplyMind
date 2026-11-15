# Multi-supplier benchmark v1.1.0 (PC-48, 2026-11-16)

Status: **implemented and validated once on frozen definitions** (`supplymind/benchmark_ms11.py`, template `multi_supplier_benchmark_v1_1`, definition hash `4b1c0431cf4fe0b0`).
It is a harsher successor of the PC-43 benchmark (`MULTI_SUPPLIER_BENCHMARK.md`, v1.0.0), which is **unchanged** (module, template, hash `437103bff41641b1`, results pinned by tests together with PC-09, `four_tier` and the PC-10 results).
Nothing here is calibrated to a real supply chain; it is a controlled experimental environment. PC-12 (supplier learning) is **not** implemented and the default sourcing policy is **not** changed.

## 1. What v1.0.0 could not show, and what v1.1.0 changes
| v1.0.0 limitation (PC-43) | v1.1.0 change |
|---|---|
| aggregate supplier capacity 3.7× demand: capacity never bound | **2.0×** (400 vs 200 units/day); no supplier can carry the chain (largest 65 % of demand) |
| the shared rule's concentration was harmless | with scarce capacity the rule over-orders the small, fast supplier (S3) and the balanced one (S1): rejections of ~2,800 units each per run (diversified: 230 and 660) |
| suppliers were comparable but benign | cheapest supplier is also the **least reliable** and the **largest**; the most reliable is dear and slow; nobody dominates |
| no information gap | S4 **advertises 0.97, delivers 0.88** (documented trust gap) |
| diversification could only help | control network with ample capacity (×2.2): concentration is harmless, so diversification costs money |
| outages ended with spare capacity | knife-edge failure: the two largest suppliers fail, 160/day (80 % of demand) remain |

## 2. Topology
Same shape as v1.0.0 (`validate_network_issues` clean, only supported fields): 4 suppliers → 2 sister plants (M1, M2; every plant is linked to all four suppliers) → 2 warehouses → 2 distributors → 6 retailers (demand 45/40/35/30/30/20 = 200/day); 32 valid paths per retailer. Plants, warehouses, distributors, retailers, lanes and the stock rule (`s = ⌈μ(L+1)+1.65√(μ(L+1))⌉`, `S = s+3μ`, start `(s+S)/2`, storage 1.5·S, retailers 3·S) are **identical** to v1.0.0 (a test compares every non-supplier node and lane). Horizon 120 days, disruptions start on day 30 and always end ≥ 30 days before the horizon, so recovery is observable.

## 3. Supplier parameters
| | price | lane | landed | reliability | advertised | lead (days) | capacity/day | share of demand |
|---|---|---|---|---|---|---|---|---|
| S1 Value | 10.0 | 0.5 | 10.5 | 0.94 | 0.94 | 4 | 110 | 55 % |
| S2 Steady | 11.8 | 0.5 | 12.3 | **0.99** | 0.99 | 6 | 100 | 50 % |
| S3 Express | 11.5 | 0.9 | 12.4 | 0.96 | 0.96 | **2** | 60 | 30 % |
| S4 Bulk | **9.4** | 0.4 | **9.8** | 0.88 | **0.97** | 7 | **130** | 65 % |

* The cheapest supplier (S4) is not the most reliable (S2); it is the **least** reliable and over-claims by 9 points; every other supplier's claim is honest. No supplier dominates another (test).
* Reliability differences (0.88 … 0.99) are observable over time through accept/ship outcomes; the existing `learning: observed` rule uses them, the existing `learning: advertised` switch starts from the claim.
* Control network `ample_capacity`: every supplier capacity ×2.2 (S1 alone = 121 % of demand).

## 4. Experimental design
Policies (PC-43 set, unchanged keys): shared (default), single, primary_backup (risk-aware score), diversified, cost, reliability, risk_aware (+diversified), role. Supplementary arms of experiment G use the **existing** `learning: advertised` switch (`shared_advertised`, `diversified_advertised`, `cost_advertised`); they are not new learning logic. The legacy engine is a different-assumption reference (single-source, capacity-blind) and its pairs are not matched with the agent engine's.
| id | experiment | purpose |
|---|---|---|
| A | healthy operations | steady state: cost of diversification, concentration, trust gap in use |
| B | S1 (preferred supplier) fails 20 d | loss of a large reliable source |
| C | S4 (cheapest) fails 20 d | cost-focused buyers lose their main source |
| D | every supplier at 50 % for 40 d | 200/day = demand: no slack |
| E | S1, then S4, then S3 fail 15 d each | sequential failures and recoveries |
| F | S1 and S4 (largest) fail 30 d | knife edge: 160/day remain, recovery observable |
| G | healthy + advertised-trust arms | trust gap |
| H | S1 fails + surge (R1, R2 ×2, 15 d) | capacity and allocation stressed together |
| I | healthy, ample capacity | control: is diversification only cost? |

**Seeds.** Development 5000–5029, validation 6000–6029 (disjoint from PC-09 1000–1029, PC-10 2000–2029, PC-43 3000–3029/4000–4029; tested). Policies are paired by seed (stateless RNG, same-engine pairing; a test proves identical demand streams across policies and supplier disruptions).
**Procedure and design history** (all tuning on development seeds only; superseded drafts' parameters are recorded here, the final definition is frozen):
1. Draft 1: aggregate capacity 2.0× (as final) but ample-capacity control ×1.6, squeeze at 70 %, knife-edge S1+S2. Probe (10 development seeds): the diversified family still reached 100 % fill; the control still had shared concentrating on S1 yet not harmful; the knife-edge left 190/day.
2. Draft 2 (**final, frozen**): squeeze 50 % (zero slack), knife-edge S1+S4 (160/day), control ×2.2 (S1 alone suffices). Fill ceiling of diversified policies persisted — this was **accepted and documented, not tuned away** (§8). One label typo ("×1.6" in the control's name) was corrected before the full runs, which changed the hash; the full development run was repeated on the final hash.
3. Full development run (30 seeds, hash `4b1c0431cf4fe0b0`) → `docs/ms_benchmark_development_v1.1.0.json`.
4. **One** validation run (30 fresh seeds, same hash) → `docs/ms_benchmark_validation_v1.1.0.json`. No parameter, policy or experiment was changed afterwards.
(The earlier 10-seed probes were not saved as result files; the PC-43 drafts remain in `ms_benchmark_development_draft5-superseded.json`.)

**Statistics.** 30 paired trials per arm, Student-t 95 % intervals of paired differences (policy − shared), two-sided paired t-tests, and **Holm–Bonferroni step-down** over the family of all policy-vs-shared tests on the two primary endpoints (fill rate, operating profit): 7 policies × 2 endpoints × 9 experiments = **126**, plus the 3 supplementary arms of G → **132 tests**; "supported" means Holm-adjusted p < 0.05. Everything else (cost components, inventory, concentration, switching, recovery) is descriptive. Without correction 99 of 132 tests had an interval excluding zero; after correction **81** are supported (development: 90 → 81 as well).

## 5. Validation results (seeds 6000–6029, mean of 30 trials; differences vs shared with 95 % CI)
| exp | policy | fill % | Δ fill (pts) | operating profit | Δ profit | purchase cost | avg stock | switches | max supplier share |
|---|---|---|---|---|---|---|---|---|---|
| A | shared | 95.96 | — | 353,930 | — | 235,220 | 2,044 | 67 | 0.39 |
| A | single | 82.82 | −13.15 [−15.06, −11.23]* | 287,010 | −66,920* | 181,505 | 1,102 | 129 | 0.47 |
| A | primary_backup | 95.95 | −0.02 [−0.88, +0.84] | 360,109 | +6,179 | 229,039 | 1,898 | 73 | 0.41 |
| A | diversified | 100.00 | +4.04 [+3.17, +4.90]* | 377,525 | +23,595* | 245,362 | 2,323 | 14 | 0.36 |
| A | cost | 94.40 | −1.56 [−3.10, −0.03] | 375,181 | +21,251* | 204,999 | 1,385 | 44 | 0.57 |
| A | reliability | 95.85 | −0.11 [−1.29, +1.07] | 352,754 | −1,176 | 236,567 | 2,078 | 67 | 0.39 |
| A | risk_aware | 100.00 | +4.04* | 378,663 | +24,733* | 245,131 | 2,309 | 14 | 0.35 |
| A | role | 100.00 | +4.04* | 378,036 | +24,106* | 244,128 | 2,401 | 17 | 0.35 |

`*` = supported after Holm correction. Full tables for all nine experiments (all policies, all endpoints and the legacy reference) are in the result files; the paired summaries (Δ fill, Δ profit, CI) for all experiments:

| exp | diversified Δfill / Δprofit | risk_aware | role | cost | reliability | primary_backup | single |
|---|---|---|---|---|---|---|---|
| A healthy | +4.04* / +23.6k* | +4.04* / +24.7k* | +4.04* / +24.1k* | −1.56 / +21.3k* | −0.11 / −1.2k | −0.02 / +6.2k | −13.15* / −66.9k* |
| B S1 fails | +4.32* / +25.0k* | +4.32* / +25.6k* | +4.32* / +20.4k* | −1.39 / +19.4k* | −0.52 / −7.4k | −0.58 / −0.9k | −14.87* / −80.6k* |
| C S4 fails | +4.42* / +20.1k* | +4.42* / +20.1k* | +4.42* / +18.7k* | −0.44 / +24.5k* | −0.46 / −4.8k | +0.38 / +7.1k | −14.08* / −73.2k* |
| D squeeze 50 % | +6.53* / +37.4k* | +6.53* / +37.8k* | +6.53* / +34.5k* | −1.65 / +13.2k | −1.25 / −6.9k | +0.30 / +5.0k | −20.14* / −116.3k* |
| E sequential | +4.93* / +30.3k* | +4.93* / +31.1k* | +4.93* / +27.5k* | −0.61 / +21.8k* | −0.37 / −4.2k | −0.41 / 0 | −14.22* / −75.0k* |
| F knife-edge | +5.82* / +36.0k* | +5.82* / +34.9k* | +5.76* / +30.9k* | −1.20 / +15.5k* | −0.95 / −8.0k | −0.51 / −3.7k | −15.85* / −88.8k* |
| G healthy (= A) | as A | as A | as A | as A | as A | as A | as A |
| H S1 fails + surge | +7.58* / +50.8k* | +7.56* / +51.5k* | +6.49* / +36.1k* | −1.99* / +14.0k* | −0.43 / −6.9k | −0.76 / −3.4k | −12.07* / −65.0k* |
| I ample capacity | +0.11 / +5.5k* | +0.11 / +7.6k* | +0.11 / +5.4k* | −2.83* / +25.7k* | −0.06 / +4.4k | +0.09 / +3.8k | −0.93* / −7.3k |
(Sign agreement of all 126 Δ means between development and validation: 119/126; the 7 disagreements are all small effects with intervals spanning zero.)

Per policy, supported tests (of 18): single 17, diversified 17, risk_aware 17, role 17, cost 10, primary_backup 0, reliability 0.

### Concentration, rejections and order shares (pooled over trials; shares of ordered units)
| exp | policy | S1 / S2 / S3 / S4 ordered share | units rejected per run (S1 / S2 / S3 / S4) | max share (mean) |
|---|---|---|---|---|
| A | shared | .38 / .10 / .26 / .26 | 2,809 / 449 / 2,869 / 1,381 | 0.39 |
| A | diversified | .36 / .13 / .23 / .28 | 231 / 1 / 663 / 150 | 0.36 |
| A | cost | .36 / .01 / .06 / .57 | 1,748 / 22 / 399 / 2,484 | 0.57 |
| I | shared | **.77** / .00 / .20 / .03 | 108 / 0 / 1,002 / 3 | **0.77** |
| I | diversified | .33 / .01 / .37 / .28 | 0 / 0 / 147 / 0 | 0.39 |
| I | cost | .11 / .00 / .00 / **.89** | 21 / 0 / 0 / 286 | 0.92 |

**Finding on item 4 (the 77 % concentration).** The shared rule's 77 % concentration on S1 appears when capacity is **ample** (experiment I, 0.77 — the same number as v1.0.0) and is harmless there. With binding capacity (A–H) the rule's *ordered* share is only ~0.39 (rejections push orders to other suppliers); the concentration problem shows up as **over-ordering from the capacity-limited suppliers** (S1 and S3 reject ≈ 2,800 units each per run under shared versus 230 / 660 under diversified), which costs service. So concentration is problematic in v1.1 through rejection and re-ordering rather than through a high pooled share.

### Resilience, recovery and inventory (descriptive; validation means)
| exp | policy | recovery days | resilience index | min stock | switches |
|---|---|---|---|---|---|
| B | shared / diversified / cost / single | 7.9 / 0.0 / 13.6 / 28.2 | 0.85 / 1.00 / 0.87 / 0.28 | 736 / 1,425 / 261 / 131 | 69 / 19 / 48 / 140 |
| D | shared / diversified / cost / single | 14.9 / 5.0 / 24.9 / 30.0 | 0.84 / 1.00 / 0.82 / 0.28 | 251 / 1,081 / 41 / 14 | 89 / 43 / 67 / 166 |
| F | shared / diversified / cost / single | 15.2 / 19.1 / 28.3 / 34.3 | 0.84 / 1.00 / 0.82 / 0.25 | 417 / 631 / 122 / 43 | 79 / 46 / 65 / 146 |
Read recovery days together with the resilience index and the outcome counts in the result file: in F shared = 28 recovered, 1 absorbed, 1 not recovered, diversified = 30 absorbed (no service impact). A recovery-days value for a policy whose trials are all "absorbed" (diversified F: 19.1) reflects the stock-rebuild part of the v3 recovery definition and is **not** a service recovery; this is recorded as a reporting limitation (PC-52, `METRICS_METHODOLOGY.md` §12). Order shares by 30-day phase (B, F in the result files) show the failed suppliers abandoned during the outage and re-used after it (shared, F: S4 0.249 → 0.066 → 0.157 → 0.317; S1 0.377 → 0.077 → 0.224 → 0.282).

### Trust gap (experiment G, healthy; supplementary arms)
| arm | fill % | profit | purchase | S4 order share | max share |
|---|---|---|---|---|---|
| shared (observed) | 95.96 | 353,930 | 235,220 | .26 | .39 |
| shared_advertised | 94.68 (Δ −1.28 [−2.43, −0.14]) | 361,303 (+7,373, CI [−2, +14,747]) | 209,682 | .07 | .75 |
| cost (observed) | 94.40 | 375,181 | 204,999 | .57 | .57 |
| cost_advertised | 89.55 (Δ −6.42 [−7.50, −5.33]) | 348,796 (−5,133 [−12,646, +2,379] vs shared) | 185,538 | .69 | .74 |
| diversified (observed) | 100.00 | 377,525 | 245,362 | .28 | .36 |
| diversified_advertised | 100.00 | 383,319 | 240,310 | .31 | .47 |
Starting from the claim hurts **service** for cost-focused buyers (−4.9 points vs observed cost, −6.4 vs shared) because they lean on S4; it does not hurt diversified (100 % either way) and can lower purchase costs. The effect is not uniformly "trusting the claim is worse": profit-wise `shared_advertised` and `diversified_advertised` are higher. This is the context PC-12 must address; the benchmark does **not** show that `observed` beats `advertised` on profit.

## 6. Interpretation against the ten requirements
1. **Excess capacity reduced** — 3.7× → 2.0×, tested. 2. **Binding** — rejections of thousands of units/run, S3 ≈ 69 % and S1 ≈ 64 % utilised; under the 50 % squeeze every policy but the diversified family loses service. 3. **Diversification has costs** — purchase cost +10k (+4 %) and +280 units average stock vs shared; versus cost-focused, diversified gives up **20.2k profit in the ample-capacity control** (373.0k vs 393.3k, descriptive) and carries +940 units more average stock in A (2,323 vs 1,385); even there it still beats shared (+5.5k, Holm-supported), so the cost of diversification is visible against the cost-focused policy and in purchase cost and stock, **not** as a net loss against the default. 4. **Concentration** — see above (77 % only under ample capacity; under scarcity the problem is rejections). 5. **Observable reliability** — 0.88–0.99, large rejection/acceptance differences per supplier. 6. **Trust gap** — S4 only; experiment G. 7. **Failure and recovery** — B, C, E, F, H with ≥ 30 days after each failure. 8. **Cheapest ≠ most reliable** — S4 cheapest, S2 most reliable. 9. **No universal winner** — cost-focused has the best profit in the control (+25.7k vs shared) but loses service; diversified family has the best service under stress but is not the cheapest; single-source is worst everywhere; primary_backup and reliability are indistinguishable from shared. 10. **Originals preserved** — pinned by tests.

## 7. PC-11 acceptance review (risk-aware multi-sourcing)
Original acceptance: *with four comparable suppliers no supplier receives > 70 % of orders by default; a single-supplier outage costs measurably less service than under the current rule (CI excludes zero); the cheapest-reliable supplier is used.*
* **(a) ≤ 70 % by default:** met on the constrained network (shared max share 0.39) but **not by design**: on the ample network the default concentrates 0.77 on one supplier. The diversified family keeps the maximum share at 0.35–0.39 in both. **Partly met.**
* **(b) single-supplier outage costs measurably less service:** **met for diversified, risk_aware and role** (B: +4.32 pts [+3.61, +5.03], C: +4.42 [+3.64, +5.20], Holm-supported; resilience index 1.00 vs 0.85); **not met** for primary_backup and reliability-focused (CI spans zero). Caveat: the diversified family sits at the 100 % fill ceiling, so the gain is bounded by the ceiling and its size is partly a property of this benchmark's buffers.
* **(c) the cheapest-reliable supplier is used:** v1.1 deliberately has no supplier that is both cheapest and reliable (the v1.0.0 probe case S2 is not repeated); S1 (cheap, 0.94) receives 36 % under diversified, S4 (cheapest, 0.88) 28 %. **Not testable as written here**; it remains open for a benchmark with a dominant supplier.
**Verdict: PC-11 is mostly met in this environment** (the machinery works and gives a large, Holm-supported service and resilience benefit for three of the five diversifying configurations), with the above caveats; its status is raised from "prepared" to "partly done (accepted on v1.1.0)". **The default is not changed:** the evidence also shows costs (purchase +4 %, +14 % stock, 20k less profit than cost-focused in the ample control) and the benchmark is synthetic. Changing the default is a separate maintainer decision.

## 8. Limitations (honest list)
* **Ceiling effect:** diversified, risk_aware and role reach 100 % fill in A–E, so their service gain is bounded by the ceiling and their ranking among each other is invisible on fill; profit separates them slightly (role cheaper in stock, risk_aware higher profit). A harsher environment (less buffer stock, longer failures) would be needed to see differences among them.
* **Synthetic and uncalibrated;** one network shape, one demand pattern, Poisson demand, constant reliability probabilities per supplier (no drift or learning of the world itself), 30 trials per arm.
* The trust gap is exposed only through the existing `advertised` switch; the default `observed` learner starts from a neutral prior; there is **no** learning-rule improvement (PC-12).
* Legacy engine numbers (41.7 % fill; identical in B, C, F because it ignores which supplier fails) are a different-assumption reference, not a comparison target.
* Holm control is over this family only; results on other endpoints are descriptive and not corrected. Sign disagreements between development and validation (7/126) are small effects.
* The 0.77 share in the control equals the v1.0.0 figure; the pooled-share metric understates concentration under rejection (see ordered vs received shares in the result files).

## 9. Reproducing
```
cd backend
.venv/Scripts/python tools/run_ms_benchmark.py --benchmark v1.1 --split development --trials 30 --out ../docs/ms_benchmark_development_v1.1.0.json
.venv/Scripts/python tools/run_ms_benchmark.py --benchmark v1.1 --split validation  --trials 30 --out ../docs/ms_benchmark_validation_v1.1.0.json
```
`tests/test_ms_benchmark_v11.py` checks structure, capacity, trust gap, determinism, order-flow conservation, paired demand, seed independence, result integrity (including the multiple-comparison fields) and the v1.0.0/PC-09 pins. Changing any number, experiment or seed requires a new version, fresh validation seeds and keeping these results.
