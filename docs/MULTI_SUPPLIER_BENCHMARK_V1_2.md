# Multi-supplier benchmark v1.2.0 (PC-50, 2026-11-16)

Status: **implemented and validated once on frozen definitions** (`supplymind/benchmark_ms12.py`, template `multi_supplier_benchmark_v1_2`, definition hash `2208aec9ceb82e3f`).
Purpose: remove the fill-rate ceiling of v1.1.0 (`MULTI_SUPPLIER_BENCHMARK_V1_1.md`), where diversified / risk-aware / role-objective sourcing reached 100 % service and could not be told apart.
Unchanged and pinned by tests (hashes and result files): PC-09 benchmark, multi-supplier v1.0.0 (`437103bff41641b1`), v1.1.0 (`4b1c0431cf4fe0b0`), the default `four_tier` template, the default sourcing policy. PC-12 (supplier learning) is **not** implemented. No engine or policy algorithm was changed (no engine defect was found). Not calibrated to any real supply chain.

## 1. What changed from v1.1.0 and why
Kept exactly: topology (4 suppliers → 2 sister plants → 2 warehouses → 2 distributors → 6 retailers, demand 200/day), all supplier prices, lane costs, reliabilities, S4's advertised 0.97 vs actual 0.88 (trust gap), lead times, plants/downstream capacities, the eight policy configurations, the three supplementary advertised-trust arms, horizon 120, disruption start day 30 (a test compares everything except capacities and stock levels).
| change | v1.1.0 | v1.2.0 | why (evidence from development seeds) |
|---|---|---|---|
| supplier capacity per day | 110 / 100 / 60 / 130 (400 = 2.0× demand) | **70 / 60 / 40 / 80 (250 = 1.25× demand)**, no supplier above 40 % of demand | with 2.0× capacity, losing S1 still left 290/day ≥ demand and the diversified family kept 100 % service; at 1.6× (30–45-day outages) and 1.4× (60-day outages) it still absorbed them at 100 %; at 1.25× the loss of S1 (180/day) or S4 (170/day) leaves capacity below demand |
| inventory buffers (base network) | PC-09 rule: z 1.65, 3 review days (≈ 10+ days of stock) | **z 0.5, 2 review days** | the buffers hid disruptions for 2 weeks or more; z = 0 / 1 review day was tried and rejected (it collapsed even the healthy shared default to 86 % and made diversified win by 14–18 points everywhere, erasing every trade-off) |
| single-supplier outages (B, C) | 20 days | **60 days** | a 20-day loss is shorter than the buffer |
| capacity squeeze (D) | 50 % for 40 d, capacity 400 | 50 % for 40 d on the smaller capacities = 125/day (63 % of demand) | |
| failures (E) | S1, S4, S3 in sequence, 15 days each | **overlapping (correlated)**: S1 days 30–55, S4 days 45–70, S3 days 62–77 | two suppliers down at once (100/day and 130/day nominal remain) |
| knife-edge (F) | S1 + S4 fail 30 d | S1 + S4 fail **40 d**; 100/day (50 %) remain; 50 days left to observe recovery | |
| surge + failure (H) | S1 out 20 d, R1 and R2 ×2 for 15 d | S1 out 30 d, **R1, R2, R3 ×2 for 20 d** | |
| control (I) | ample capacity ×2.2 with v1.1 buffers | ample capacity ×3.2 (S1 alone = 224/day) **and the generous PC-09 buffers**, i.e. the v1.1.0 control conditions | lean buffers punish any unreliable supplier, so the control no longer asked "is diversification only a cost when slack is plentiful?"; reusing the v1.1.0 conditions restores that question (and anchors v1.2 to v1.1) |
Not used (not supported by the engines or not needed): demand variability beyond Poisson plus the surge disruption, longer lead-time variants.

## 2. Topology and supplier parameters
| | price + lane = landed | **actual** reliability (what it delivers) | **advertised** reliability (the catalogue claim) | lead (days) | capacity/day | share of demand |
|---|---|---|---|---|---|---|
| S1 Value | 10.0 + 0.5 = 10.5 | 0.94 | 0.94 | 4 | **70** | 35 % |
| S2 Steady | 11.8 + 0.5 = 12.3 | 0.99 | 0.99 | 6 | **60** | 30 % |
| S3 Express | 11.5 + 0.9 = 12.4 | 0.96 | 0.96 | 2 | **40** | 20 % |
| S4 Bulk | 9.4 + 0.4 = 9.8 | **0.88** | **0.97** (over-claims by 0.09) | 7 | **80** | 40 % |
Plants M1, M2 (capacity 220 each, linked to all four suppliers); warehouses W1, W2; distributors D1, D2; retailers R1–R6 (45/40/35/30/30/20 per day, price 30, stockout penalty 10). Stock levels `s = ⌈c + z√c⌉`, `S = s + ⌈μ·review⌉`, `c = μ(L+1)`, start `(s+S)/2`, with z = 0.5 and review = 2 (control I: 1.65 and 3).

## 3. Experiment matrix
| id | experiment | disruptions |
|---|---|---|
| A | healthy operations (trust gap present) | none |
| B | preferred supplier outage | S1 out days 30–90 |
| C | cheapest supplier outage | S4 out days 30–90 |
| D | severe capacity reduction | all four suppliers at 50 %, days 30–70 |
| E | overlapping (correlated) failures | S1 days 30–55, S4 days 45–70, S3 days 62–77 |
| F | knife-edge failure and recovery | S1 and S4 out days 30–70 |
| G | trust gap | none; supplementary arms `shared_advertised`, `diversified_advertised`, `cost_advertised` (the existing `learning: advertised` switch, not new learning) |
| H | demand surge combined with disruption | S1 out days 30–60; R1, R2, R3 demand ×2, days 30–50 |
| I | control | none; supplier capacity ×3.2, generous buffers (v1.1.0 control conditions) |
Policies (unchanged keys): shared (default), single, primary_backup, diversified, cost, reliability, risk_aware, role; the legacy engine as a different-assumption reference (its pairs are not matched with the agent engine's; legacy fill 27–42 %).

## 4. Design procedure and seeds
* **Seeds:** development **7000–7029**, validation **8000–8029** (disjoint from PC-09 1000s, PC-10 2000s, PC-43 3000s/4000s, PC-48 5000s/6000s; tested); 30 trials per experiment and policy, policies paired by seed within the agent engine (identical demand streams, tested).
* **Tuning:** only on development seeds 7000–7009 (10-trial probes, drafts 1–8, parameters in §1; probes were not saved as files) and then the full 30-seed development run (`docs/ms_benchmark_development_v1.2.0.json`, hash `2208aec9ceb82e3f`).
* **Pre-declared acceptance (written into `tests/test_ms_benchmark_v12.py` before validation):** in each disrupted experiment (B, C, D, E, F, H) no policy's mean fill reaches 99.5 %, fewer than half of any policy's trials are ≥ 99.95 %, and diversified / risk_aware / role differ from each other trial by trial and in the mean. The healthy baseline A, the trust-gap experiment G and the generous control I are deliberately **exempt**: an unstressed network may serve everything.
* **Freeze and validation:** the definition was frozen after the development run passed; the validation run (30 fresh seeds) was executed **once** (`docs/ms_benchmark_validation_v1.2.0.json`); nothing was changed afterwards.
* **Statistics:** paired policy-vs-shared differences, 95 % t-intervals, two-sided paired t-tests, Holm–Bonferroni over the family of 132 tests (fill rate and operating profit, 7 policies × 9 experiments + 3 trust arms; the seven base policies of G repeat the trials of A, which makes the family slightly redundant). Development 77 of 132 supported (96 unadjusted); **validation 76 of 132 supported (98 unadjusted)**.

## 5. Validation results (seeds 8000–8029; mean of 30 trials; differences vs the shared default)
`*` = supported after Holm correction (adjusted p < 0.05); `o` = not supported. Numbers are Δ fill in percentage points / Δ operating profit; all 95 % intervals are in the result file.
| exp (shared fill % / profit) | diversified | risk_aware | role | cost | reliability | primary_backup | single |
|---|---|---|---|---|---|---|---|
| A healthy (89.46 / 332.6k) | +10.54* / +53.7k* | +10.54* / +53.2k* | +10.50* / +52.9k* | −1.50o / +5.7k o | −0.16o / −2.7k o | −0.61o / −2.1k o | −23.79* / −145.8k* |
| B S1 out 60 d (84.54 / 303.3k) | +13.40* / +82.7k* | +13.50* / +83.8k* | +10.90* / +63.2k* | +0.08o / +7.9k o | +1.48o / +7.4k o | +0.33o / +2.2k o | −20.24* / −126.0k* |
| C S4 out 60 d (85.15 / 304.2k) | +12.37* / +75.2k* | +12.11* / +73.6k* | +9.63* / +54.8k* | +0.39o / +9.0k o | +1.23o / +5.6k o | +0.27o / +1.2k o | −21.69* / −134.5k* |
| D squeeze 50 % (81.15 / 283.5k) | +11.77* / +74.4k* | +11.79* / +74.5k* | +9.72* / +58.0k* | **−4.08\* / −16.0k\*** | +1.54o / +8.9k o | −0.08o / −0.8k o | −24.76* / −156.2k* |
| E overlapping (82.19 / 288.0k) | +13.02* / +80.2k* | +13.04* / +80.7k* | +10.36* / +61.2k* | −0.92o / +3.5k o | +0.73o / +4.1k o | −0.06o / −0.1k o | −18.80* / −117.4k* |
| F knife-edge (75.83 / 242.9k) | +12.63* / +78.7k* | +12.74* / +79.5k* | +10.95* / +66.5k* | +0.42o / +10.9k o | +1.39o / +8.2k o | +0.18o / +1.4k o | −16.88* / −108.0k* |
| G trust gap (= A) | as A | as A | as A | as A | as A | as A | as A |
| H surge + S1 out (79.75 / 299.8k) | +12.96* / +92.8k* | +13.08* / +93.2k* | +10.75* / +70.8k* | −0.27o / +8.2k o | +1.45o / +9.6k o | +0.37o / +4.0k o | −20.46* / −138.9k* |
| I control (99.99 / 369.3k) | +0.01o / +4.4k o | +0.01o / +6.4k* | +0.01o / +3.7k o | **−3.41\* / +21.4k\*** | −0.07o / +3.7k o | −0.03o / +4.4k o | −1.44o / −8.6k* |
Supported tests per policy (of 18): single 17, diversified 16, risk_aware 17, role 16, cost 4, reliability 0, primary_backup 0; trust-gap arms 2/2 each.

### Fill-rate distribution — evidence that the ceiling is gone (validation, % per trial)
| exp | policy | mean | min | median | max | trials ≥ 99.95 % |
|---|---|---|---|---|---|---|
| A | diversified / risk_aware / role / shared | 100.00 / 100.00 / 99.96 / 89.46 | 100 / 100 / 99.15 / 81.89 | — | 100 / 100 / 100 / 95.17 | 30 / 30 / 26 / 0 (exempt) |
| B | diversified / risk_aware / role | 97.94 / 98.05 / 95.45 | 93.82 / 93.58 / 91.76 | 98.30 / 98.55 / 95.62 | 100 / 100 / 99.55 | 4 / 3 / 0 |
| C | diversified / risk_aware / role | 97.52 / 97.26 / 94.77 | 93.30 / 93.22 / 91.40 | 97.62 / 97.18 / 94.91 | 99.76 / 99.83 / 97.91 | 0 / 0 / 0 |
| D | diversified / risk_aware / role | 92.93 / 92.94 / 90.87 | 89.17 / 89.20 / 87.86 | 93.20 / 93.01 / 91.06 | 96.07 / 96.26 / 94.06 | 0 / 0 / 0 |
| E | diversified / risk_aware / role | 95.21 / 95.23 / 92.55 | 90.92 / 91.93 / 87.50 | 94.98 / 95.06 / 93.32 | 97.39 / 98.02 / 96.12 | 0 / 0 / 0 |
| F | diversified / risk_aware / role | 88.47 / 88.58 / 86.78 | 83.17 / 86.15 / 81.91 | 88.64 / 88.91 / 87.00 | 91.42 / 91.18 / 89.90 | 0 / 0 / 0 |
| H | diversified / risk_aware / role | 92.70 / 92.83 / 90.49 | 90.21 / 88.54 / 87.34 | 92.77 / 93.21 / 90.61 | 95.03 / 94.84 / 93.73 | 0 / 0 / 0 |
| I | diversified / role / shared | 100.00 / 100.00 / 99.99 | — | — | 100 | 30 / 30 / 27 (exempt) |
For comparison v1.1.0 (validation): diversified 100.00 % in A–G and I, 99.88 % in H. In v1.2.0 at most 4 of 30 trials of any policy (B, diversified) are at the ceiling in a disrupted experiment. Practical interpretation: diversified and risk_aware now show 88–98 % depending on the disruption (role-objective 87–95 %), and role-objective sits about 2–3 points (1.7–2.8) below diversified/risk_aware (a difference that v1.1.0 could not show), and risk_aware ≈ diversified.

### Profit versus service, cost and stock (validation means)
| exp | policy | fill % | operating profit | purchase cost | transport | avg stock | lost sales (units) |
|---|---|---|---|---|---|---|---|
| A | shared | 89.46 | 332,557 | 209,038 | 35,031 | 968 | 2,527 |
| A | single | 65.67 | 186,754 | 133,563 | 24,343 | 497 | 8,233 |
| A | cost | 87.96 | 338,206 | 191,905 | 32,360 | 750 | 2,887 |
| A | diversified | 100.00 | 386,221 | 250,366 | 40,551 | 1,882 | 0 |
| A | role | 99.96 | 385,493 | 251,072 | 40,071 | 1,926 | 9 |
| D | shared / cost / diversified | 81.15 / 77.07 / 92.93 | 283,531 / 267,549 / 357,936 | 189,857 / 166,850 / 224,572 | 31,751 / 28,383 / 36,815 | 637 / 547 / 889 | 4,520 / 5,499 / 1,696 |
| F | shared / cost / diversified | 75.83 / 76.26 / 88.47 | 242,943 / 253,821 / 321,664 | 183,276 / 173,758 / 220,858 | 30,098 / 28,809 / 35,803 | 560 / 538 / 874 | 5,796 / 5,693 / 2,766 |
| H | shared / cost / diversified | 79.75 / 79.48 / 92.70 | 299,820 / 308,031 / 392,579 | 207,597 / 194,440 / 252,778 | 34,441 / 32,582 / 40,979 | 723 / 635 / 834 | 5,342 / 5,413 / 1,925 |
| I | shared / cost / diversified | 99.99 / 96.58 / 100.00 | 369,297 / 390,733 / 373,712 | 243,957 / 208,250 / 244,465 | 40,164 / 33,846 / 41,666 | 2,841 / 1,703 / 2,434 | 3 / 820 / 0 |
Findings (all ratios recomputed from the validation file): relative to shared, the three strongest policies spend **15–22 % more on purchases** (diversified 17.4 % in C to 21.8 % in H; A: +19.8 %), **12–19.5 % more on transport**, and hold **16–99 % more average stock** (diversified: +15.5 % in H, +39.7 % in D, +53.8 % in E, +56.1 % in F, +57.9 % in B, +69.4 % in C, +94.3 % in A; role-objective holds more than diversified in every experiment, up to +98.9 %). They serve far more demand, so operating profit rises by 53–93k despite the higher spend. Cost-focused spends **2.6–12.1 % less on purchases** in A–H (14.6 % less in I) and holds **2–23 % less stock** (40 % less in I) but loses service when capacity binds (D: −4.1 points, −16k profit, both Holm-supported). **In the control I the picture reverses:** cost-focused earns the highest profit (+21.4k vs shared, Holm-supported; +17k vs diversified) while losing 3.4 points of fill, a genuine profit-versus-service trade-off; diversified spends 36k more on purchases and 7.8k more on transport than cost-focused there.

### Supplier dependency, rejections and capacity utilisation (ordered shares pooled over trials; PC-49 ledger)
| exp | policy | ordered share S1 / S2 / S3 / S4 | units rejected per run S1 / S2 / S3 / S4 | utilisation S1 / S2 / S3 / S4 |
|---|---|---|---|---|
| A | shared | .32 / .16 / .23 / .28 | 3,659 / 1,628 / 3,434 / 2,696 | .75 / .46 / .80 / .60 |
| A | diversified | .30 / .20 / .20 / .30 | 1,254 / 720 / 1,620 / 983 | .84 / .67 / .84 / .73 |
| A | cost | .37 / .06 / .13 / .45 | 3,820 / 451 / 1,437 / 5,159 | .82 / .18 / .48 / .81 |
| D | shared / diversified | .31/.19/.23/.27 / .27/.23/.19/.30 | 3,654/1,998/3,400/2,686 / 1,907/1,946/2,127/2,316 | .66/.47/.69/.52 / .70/.64/.73/.64 |
| F | shared / diversified | .25/.29/.27/.19 / .23/.31/.23/.24 | 3,452/3,679/4,238/2,435 / 2,181/2,933/2,637/2,344 | .45/.71/.87/.28 / .52/.87/.89/.46 |
| I | shared | .75 / .00 / .21 / .03 | 154 / 0 / 984 / 0 | .67 / .00 / .28 / .02 |
| I | cost | .12 / .00 / .00 / .88 | 20 / 0 / 0 / 430 | .09 / .00 / .00 / .59 |
Capacity binds in A–H (utilisation 0.7–0.9 and thousands of rejected units for every policy, versus a few hundred in I). **Metric limitation (PC-51, still open):** ordered shares are pooled over buyers and trials and the rejection counts include re-orders of the same need, so rejected units are a measure of *friction*, not of lost demand; the pooled share and `sourcing.hhi` understate concentration under rejection and **should not be read as validated conclusions**. They are descriptive only.

### Resilience and recovery (descriptive; PC-52 still open — NOT a validated conclusion)
`resilience_index` (paired-baseline definition) ranks the diversified family highest (0.66–0.96) versus shared (0.36–0.76). The v3 recovery outcomes, however, label most trials of most policies "not_recovered" (e.g. B: shared 23/30, diversified 29/30) and report recovery days only for the subset that recovered (B: 17.4 days shared, 20.0 diversified): the recovery rule requires stock ≥ 50 % of the pre-disruption mean, which is higher for the diversified family and difficult to rebuild within 30–60 days under 1.25× capacity, so these numbers say more about stock rebuilding than about service recovery and conflict with the fill results. **Do not use `recovery_days` or the outcome counts to rank policies on this benchmark**; use order-share phases (B, F in the result files) and fill/profit instead.

### Trust gap (experiment G, healthy)
| arm | fill % | Δ fill vs shared | operating profit | Δ profit | S4 order share |
|---|---|---|---|---|---|
| shared (observed) | 89.46 | — | 332,557 | — | .28 |
| shared_advertised | 76.87 | −12.60* | 261,070 | −71.5k* | .15 |
| cost (observed) | 87.96 | −1.50o | 338,206 | +5.7k o | .45 |
| cost_advertised | 82.56 | −6.91* | 305,930 | −26.6k* | .52 |
| diversified (observed) | 100.00 | +10.54* | 386,221 | +53.7k* | .30 |
| diversified_advertised | 100.00 | +10.54* | 392,662 | +60.1k* | .31 |
Under scarce capacity, starting from S4's inflated claim hurts shared and cost-focused buyers badly (−12.6 and −6.9 points of fill), because they under-use the reliable but dearer suppliers and over-rely on the least reliable one before experience corrects the belief; diversified buyers are unaffected in service and even earn more (+6.4k) from the lower purchase cost. This is the situation PC-12 must address; v1.2 does **not** show that `observed` beats `advertised` for every policy.

## 6. Development / validation agreement
* **Effect signs:** 117 of 132 (89 %) Δ means have the same sign in development and validation. All 15 disagreements are near-zero effects of primary_backup (A, C, D, F, G), reliability (A, G) or cost-focused fill in F (+0.42 vs −0.55 points); none is Holm-supported in either split.
* **Holm status:** 127 of 132 tests have the same supported/not-supported status in both splits (77 vs 76 supported). Fill-rate Δs of diversified/risk_aware/role differ by at most 1.4 points between splits (largest single difference 1.36).

## 7. PC-11 acceptance review (risk-aware multi-sourcing)
* **(a) ≤ 70 % of orders to one supplier by default:** the shared default's maximum ordered share is about 0.32 under binding capacity (A, B) but **0.75 in the generous control I** (v1.1.0: 0.77): the default does not diversify by design; it only looks diversified when rejections push orders elsewhere. The diversified family stays at ≤ 0.35 in both. **Partly met.**
* **(b) a single-supplier outage costs measurably less service than under the current rule (CI excludes zero):** **met, with large effects** for diversified, risk_aware and role (B: +13.4, +13.5, +10.9 points; C: +12.4, +12.1, +9.6; all Holm-supported), **not met** for primary_backup and reliability-focused (unsupported). Effects are larger than in v1.1.0 because capacity is scarce, and are no longer capped by a 100 % ceiling (diversified 97.9 % in B).
* **(c) the cheapest-reliable supplier is used:** v1.2 (like v1.1.0) has no supplier that is both cheapest and reliable; **not testable here**.
* **Costs:** purchase +15–22 %, transport +12–19.5 %, average stock +16–99 % (experiment-dependent), and in the control I diversified earns 17k less than cost-focused. **Verdict: PC-11 criteria are met for diversified, risk_aware and role in this environment (a, c partly/not testable); the default sourcing policy is NOT changed** — that remains a maintainer decision, to be weighed against the cost evidence and the fact that the benchmark is synthetic.

## 8. PC-50 acceptance verdict
* **Ceiling removed — met.** In every disrupted experiment (B–F, H) in both splits no policy's mean fill reaches 99.5 %, at most 4/30 trials of any policy are ≥ 99.95 %, and the diversified family is distinguishable (role 2–3 points below diversified/risk_aware; tested on the committed result files).
* **Not universally superior — met only across regimes.** Cost-focused has the highest mean profit in control I (+21.4k, Holm-supported) at 3.4 points less fill; cost-focused is Holm-supported *worse* in D; single-source is worst everywhere; primary_backup and reliability-focused are indistinguishable from shared. **But in every experiment A–H (the base network, capacity 1.25× demand; disrupted: B–F, H) either diversified or risk_aware has both the best mean fill and the best mean profit** (risk_aware best fill and profit in B, D, E, F, H; diversified in A and C; the two differ by at most 0.26 points of fill, which is not a distinction this benchmark can make), and role-objective is third, 1.7–2.8 points of fill behind. G repeats A's trials, and its `diversified_advertised` arm has the highest profit there. v1.2 therefore has no stressed scenario in which a non-diversifying policy wins; a reader must not conclude "diversification always wins": it was not tested where supplier capacity is plentiful *and* disruption is severe, nor with a realistic cost of managing more suppliers.
* **Integrity — met.** Hashes and result files of PC-09, v1.0.0, v1.1.0, `four_tier` and the default policy are pinned by tests; the frozen definition was validated once; no engine change.
**PC-50 is complete:** the benchmark tests (`tests/test_ms_benchmark_v12.py`: parameters, binding capacity, lean buffers, the no-ceiling acceptance on the committed results, determinism, paired seeds, seed separation, order-flow conservation and the immutability of earlier benchmarks), the full backend regression and the frontend checks pass. The one regression failure seen after validation was a machine-dependent timing assumption in a Monte-Carlo worker test (a fixed absolute 60 s deadline), resolved by redesigning that test's measurement without touching the implementation (`test_ordinary_jobs_are_not_starved_by_a_large_batch_on_real_workers` keeps the same workload and intent but now counts fairness in trials rather than seconds and judges the batch's completion against the machine's own measured cost of one trial; it was shown to fail again when ordinary jobs were queued behind the batch). The numbers in this report were audited against the frozen JSON files and the prose corrected where it was wrong; no frozen result was changed.

## 9. Remaining limitations
* The diversified family reaches 100 % only in A, G and I (unstressed, exempt); a v1.3 with intermediate stress could rank them in the healthy case.
* Synthetic, uncalibrated; one network shape, Poisson demand plus one surge type, constant reliabilities, 30 trials per arm; no cost of managing extra suppliers (contracts, qualification) — diversification is credited with its purchase and transport cost only.
* The tight capacity (1.25× demand) is a deliberately harsh regime; conclusions about the shared default's rejection loop depend on it.
* **PC-51** (concentration under rejection) and **PC-52** (recovery-days reporting) are open: shares, hhi, rejected units, recovery days and recovery outcomes above are descriptive and must not be quoted as validated.
* The Holm family repeats A's seven policy comparisons in G.
* PC-12 depends on: this benchmark (G arms, the trust gap, the scarce-capacity regime), a settled concentration metric (PC-51) and a trustworthy recovery measure (PC-52) to judge learning and recovery effects.
* Legacy engine numbers (27–42 % fill) are a different-assumption reference, not a comparison target.

## 10. Reproducing
```
cd backend
.venv/Scripts/python tools/run_ms_benchmark.py --benchmark v1.2 --split development --trials 30 --out ../docs/ms_benchmark_development_v1.2.0.json
.venv/Scripts/python tools/run_ms_benchmark.py --benchmark v1.2 --split validation  --trials 30 --out ../docs/ms_benchmark_validation_v1.2.0.json
```
`tests/test_ms_benchmark_v12.py` (23 tests) checks parameters and structure, binding capacity, lean buffers, the no-ceiling acceptance and trade-off reading rule on the committed results, determinism, paired seeds, seed separation, order-flow conservation, multiple-comparison fields and the immutability of all earlier benchmarks. Changing any number, experiment or seed requires a new version, fresh validation seeds and keeping these results.

## 11. Update 2026-11-16 (PC-51) — concentration metrics
This document's pooled shares, `sourcing.hhi`, `max_supplier_share` and rejected-unit counts (§5) were flagged as descriptive because the concentration metric under rejection (PC-51) was open. PC-51 (`METRICS_METHODOLOGY.md` §11) now provides ledger-backed concentration metrics with explicit bases and denominators, and a descriptive study on this frozen benchmark with fresh seeds (`docs/concentration_study_v1.2_seeds9000.json`). **No number, definition or result in this document was changed.** The §5 shares remain pooled over buyers and trials of *ordered* units (which include re-orders) and should still be read as friction measures; use `sourcing.concentration` for accepted- and received-unit concentration. PC-52 (recovery reporting) is still open: the recovery caveats in §5 stand.

## 12. Update 2026-11-16 (PC-52) — recovery reporting
The recovery days and outcome counts of §5 were flagged as not interpretable because recovery reporting (PC-52) was open. PC-52 (`METRICS_METHODOLOGY.md` §12) now reports recovery as explicit outcomes with exact denominators, and a descriptive study on this frozen benchmark with fresh seeds (`docs/recovery_study_v1.2_seeds10000.json`) confirms what §5 suspected: most trials are right-censored at the horizon after the 60-day outages (B, C), and PC-42's stock condition is frequently the binding one, so recovery rates must be read with the service and profit results above. **No number, definition or result in this document was changed.**
