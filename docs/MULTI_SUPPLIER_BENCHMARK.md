# Multi-supplier benchmark, version 1.0.0 (PC-43, 2026-11-16)

**Status: implemented, tested, validated once.** Definition: `backend/supplymind/benchmark_ms.py` (`MS_VERSION` 1.0.0, `definition_hash()`); template `multi_supplier_benchmark` (`POST /api/networks/from-template/multi_supplier_benchmark`); runner `backend/tools/run_ms_benchmark.py` (`supplymind/ms_experiments.py`); results `docs/ms_benchmark_validation_v1.0.0.json` (validation seeds 4000–4029, run once) and `docs/ms_benchmark_development_v1.0.0.json` (development seeds 3000–3029); tests `backend/tests/test_ms_benchmark.py`.

**Relationship to the PC-09 benchmark.** This is a *second* benchmark. The PC-09 resilience benchmark (`BENCHMARK_NETWORK.md`), its definition and hash, its committed results, the default `four_tier` template and the PC-10 result files are **unchanged**: a test pins the PC-09 definition hash, a digest of the default template and the digests of the four committed result files. It is *plausible for the model, not calibrated to any real supply chain*, and it was designed to be a fair test environment, **not to make any sourcing policy win** (the results below show that no policy dominates).

## 1. Why a second benchmark
The PC-09 network gives every buyer at most two suppliers, and the second is smaller, slower and dearer: it cannot show a benefit (or a cost) of diversification. PC-43 builds a network in which every raw-material buyer has four genuinely comparable suppliers, so that single-source, primary/backup and diversified sourcing make different decisions that can be compared on matched seeds.

## 2. Topology (16 nodes, 28 lanes)
```
suppliers S1 Value, S2 Steady, S3 Express, S4 Bulk  (each supplies BOTH plants)
        -> plants M1 North, M2 Central               (each plant is fed by all four suppliers)
        -> warehouses W1, W2                          (each warehouse is fed by both plants)
        -> distributors D1, D2                        (each distributor is fed by both warehouses)
        -> retailers R1 45/d, R2 40/d, R3 35/d (home D1);  R4 30/d, R5 30/d, R6 20/d (home D2)
           (every store has both distributors: lead 1 day from its home distributor, 2 days from the other)
```
Every one of the six retailers can be reached from the four suppliers by **32 distinct paths** (2 distributors × 2 warehouses × 2 plants × 4 suppliers; tested). Plants hold the buyer decisions with four options; warehouses, distributors and retailers each have two sources. Demand (Poisson means): R1 45, R2 40, R3 35, R4 30, R5 30, R6 20 = 200 units/day (different levels; no seasonality or trend exists in the engines).

## 3. The four suppliers (catalogue = truth: advertised reliability equals actual; learning is PC-12)
| | S1 Value | S2 Steady | S3 Express | S4 Bulk |
|---|---|---|---|---|
| Price / lane cost / **landed cost** | 10.0 / 0.5 / **10.5** | 10.8 / 0.5 / **11.3** | 11.5 / 0.9 / **12.4** | 9.6 / 0.4 / **10.0** |
| Reliability (probability a shipment leaves on schedule) | 0.95 | **0.99** | 0.97 | 0.93 |
| Lead time to a plant (M2 is one day further) | 4 d | 6 d | **2 d** | 7 d |
| Capacity (units/day) | 200 (1.0× demand) | 200 (1.0×) | 100 (0.5×) | **240** (1.2×) |
**Comparability evidence (tested).** (1) No supplier dominates another: for every pair each is better on at least one of price, reliability, lead time and capacity (Pareto-incomparable). (2) S4 is cheapest and largest but least reliable and slowest; S2 is most reliable but slow and dearer; S3 is fastest but dear and small; S1 is the balanced middle and is best at nothing. (3) Ranges overlap: reliabilities within 6 points, prices within 20 %, landed costs within 24 % (inside the default 25 % cost premium, so no supplier is excluded by price alone). (4) The plants' own scores (shared weights, advertised beliefs) lie within 0.10 of each other (S3 0.949, S1 0.890, S2 0.859, S4 0.847) and the leader depends on the objective: cost-focused ranks S4 first, the others S3 first. (5) The policies make different first allocations on day 4 (M1's first order, 629 units): shared, single, primary/backup and reliability send everything to S3 (whose capacity is 100/day — an unknown to the buyer); cost sends everything to S4; diversified, risk-aware and role split it over S3, S1 and S2. After learning, the default rule's share of shipped units is S1 77 %, S3 19 %, S4 5 %, S2 0 %.
**Capacity.** Three suppliers can individually carry the average chain flow (200/day); the express supplier cannot (it is the "faster delivery, limited capacity" option). Supplier lanes have the supplier's capacity, so shipments never exceed it (tested; in experiment D the express supplier ships exactly its reduced capacity for the whole window). Experiment D leaves 259/day in total against demand 200.

## 4. Parameters and rationale
* **Stock sizing** is the PC-09 rule (s = ⌈μ(L+1) + 1.65√(μ(L+1))⌉, S = s + 3μ, start at (s+S)/2, storage 1.5·S, retailers 3·S), with μ = the node's expected flow (plants and warehouses/distributors: half of demand each) and L = average inbound lead (plants 5 or 6 days, warehouses 3, distributors 2, retailers 2).
* **Two sister plants**, each able to carry the whole flow (220/day = 1.1× demand), M2 one day further from every supplier and dearer downstream. *Why:* see the design history (§6): with plants that cannot individually carry the flow, a policy that sends a warehouse's whole order to the best plant is bottlenecked there, which confounds the *supplier* decision this benchmark is about. The assumption (two plants each with full-flow capacity) is generous and stated.
* **Warehouse and distributor capacity** 200/day each (1.0× demand): not a bottleneck.
* **Cost and reliability numbers** are inputs chosen to create the trade-offs of §3; they are not calibrated. Selling price 30, penalty 10, holding costs as in PC-09/the template.
* **No trust gap:** advertised = actual reliability (the learning question is PC-12 and is not touched here).

## 5. Experiment matrix (defined before the validation run; `benchmark_ms.EXPERIMENTS`)
Horizon 120 days, every disruption from day 30. `PREFERRED = S1`, frozen from the development healthy runs (the default rule ships 77 % of its units from S1 in A and 76 % in B, 44–58 % in the experiments where S1 or capacity is disrupted).
| Id | Intervention | Baseline for impact | Expected observation (hypothesis, written before the validation run) | KPIs and comparisons |
|---|---|---|---|---|
| A | none | — | all policies serve ≈ all demand; differ in cost, concentration, switching | cost-focused cheaper, single-source least robust |
| B | S3 Express fails 20 d (a used, non-preferred supplier) | each policy's own run in A (same seeds) | small loss; three suppliers remain | impact per policy |
| C | S1 Value (preferred) fails 20 d | A | the rule that relies on S1 loses more than one that spreads orders | idem |
| D | every supplier at 35 % capacity for 30 d (259/day in total) | A | no single supplier can carry the chain; allocation that respects known capacity matters | idem |
| E | S1 (15 d), then S3 (15 d), then S4 (15 d) | A | repeated re-sourcing; switching and detection matter | idem |
| F | S1 and S3 fail 30 d and recover | A | only the slow suppliers S2/S4 remain until day 60; return of S1/S3 visible in order shares | idem + order shares by 30-day phase |
| G1 | C on a variant with S3 30 % dearer | the same policy in C | fast supply costs more: policies that use S3 pay more | cost/profit vs C |
| G2 | C on a variant with every supplier lead time +3 days | the same policy in C | longer pipelines: slower re-sourcing, thinner buffers | service/profit vs C |
| H | S1 fails 20 d and R1, R2 demand ×2 for 15 d | A (surge included in the effect) | capacity and allocation stressed together | idem |
Policies (eight, all existing PC-10 keys, nothing new): `shared` (the default rule), `single` (`sourcing: single`), `primary_backup` (primary + overflow with the **risk-aware score**; with the shared weights primary/backup *is* the shared rule, tested), `diversified` (shared weights, up to 3 suppliers), `cost`, `reliability`, `risk_aware` (risk score + diversified), `role` (role objectives). The comparison baseline is `shared` on the **same seed and disruption** (the agent engine draws demand statelessly from seed, node and day, so demand is identical across policies and across non-demand disruptions: tested; H adds a coupled surge).
KPIs per trial: fill rate, service level (share of days without a stock-out), lost sales, revenue, gross and operating profit, purchase and transport cost, average and lowest inventory, **supplier utilisation** (shipped ÷ nominal capacity, per supplier), **supplier concentration** (Herfindahl of ordered units), **primary-source switches**, **unmet orders** (units suppliers could not accept), detection lag, recovery time and resilience (v3 metrics). All reported with means, SDs and percentiles in the result files; paired differences with 95 % Student-t intervals (`METRICS_METHODOLOGY.md` §9).

## 6. Design history (development seeds only; the validation seeds were never used before the freeze)
Drafts d1–d6 were evaluated on development seeds (3000–3003 for d1–d4, 3000–3029 for d5–d6). Superseded results are kept (`ms_benchmark_development_draft5-superseded.json` for d5; earlier drafts were quick probes).
* **d1–d4 failed** (healthy fill of the *default* rule 0.87–0.89, single-source 0.73–0.84, cost-focused 0.82–0.85 even though aggregate supplier capacity was 2–3.7× demand; diversified 1.00). Varying supplier capacities (d1→d3) and reliabilities (d4) did not change this, so the cause was not the suppliers. Diagnosis: three parallel plants (capacities 90/80/70) were fed by two warehouses that, under the shared rule, send their whole order to the best-scored plant (about 200/day for a 90/day plant) while the other plants sat idle. That is an artefact of the plant layer, not of supplier sourcing, and it would have flattered any policy that happens to spread orders.
* **d5**: two sister plants each able to carry the whole flow. Healthy fill rose to ≥ 0.97 for all policies. The full development run on d5 showed an almost loss-free diversified policy in every disruption because supplier capacity was ample (240/240/120/300): ceiling effects and little cost to diversification.
* **d6 = v1.0.0**: supplier capacities lowered to 200/200/100/240 (still ≥ 1× demand for three suppliers) and experiment D deepened to 35 % so that capacity binds. Frozen (`definition_hash` `437103bff41641b1`), then validated once. **The ceiling effect largely remains** (below) — it is reported, not tuned away after the validation run.

## 7. Validation results (seeds 4000–4029; 30 trials per cell; 79 batches, all 30/30 completed, 0 failed, 0 cancelled)
Δ = policy − shared on the same seeds, fill rate in percentage points, 95 % Student-t interval of the mean paired difference. HHI: 1 = one supplier. The legacy row is a *different engine* (central rules, single sourcing, capacity-blind); its seeds are **not** matched with the agent engine (the engines key their random draws differently, tested) and it is shown only as a reference level.

**A — Healthy operations**

| policy | fill % | lost | op. profit | purchase cost | HHI | switches | unmet units | Δ fill vs shared [95 % CI] | Δ profit vs shared [95 % CI] |
|---|---|---|---|---|---|---|---|---|---|
| shared | 99.68 | 75 | 370,268 | 245,006 | 0.782 | 23.1 | 2,029 | — | — |
| single | 97.70 | 552 | 362,323 | 235,472 | 0.715 | 40.5 | 2,813 | -1.98 [-2.85, -1.11] | -7,945 [-13,759, -2,131] |
| primary_backup | 99.89 | 26 | 375,219 | 241,479 | 0.827 | 16.1 | 1,609 | +0.21 [-0.08, +0.49] | +4,951 [+1,329, +8,573] |
| diversified | 100.00 | 0 | 377,819 | 244,324 | 0.470 | 5.1 | 251 | +0.32 [+0.05, +0.59] | +7,551 [+4,577, +10,524] |
| cost | 97.64 | 568 | 389,097 | 219,040 | 0.783 | 26.7 | 481 | -2.05 [-2.56, -1.54] | +18,829 [+14,788, +22,869] |
| reliability | 99.60 | 96 | 374,354 | 242,409 | 0.791 | 21.8 | 1,841 | -0.08 [-0.44, +0.28] | +4,086 [+623, +7,548] |
| risk_aware | 100.00 | 0 | 378,847 | 243,705 | 0.465 | 7.6 | 230 | +0.32 [+0.05, +0.59] | +8,579 [+5,541, +11,616] |
| role | 100.00 | 0 | 374,043 | 244,885 | 0.673 | 12.7 | 76 | +0.32 [+0.05, +0.59] | +3,775 [+1,070, +6,480] |
| legacy *(legacy engine, not matched)* | 60.15 | 9,553 | 108,746 | 136,850 | - | - | 0 | — | — |

**B — A used, non-preferred supplier fails (S3 Express, 20 d), alternatives remain**

| policy | fill % | lost | op. profit | purchase cost | HHI | switches | unmet units | Δ fill vs shared [95 % CI] | Δ profit vs shared [95 % CI] |
|---|---|---|---|---|---|---|---|---|---|
| shared | 99.42 | 139 | 372,192 | 241,071 | 0.781 | 23.4 | 1,880 | — | — |
| single | 97.67 | 560 | 363,830 | 233,705 | 0.713 | 41.4 | 2,595 | -1.75 [-2.83, -0.68] | -8,361 [-15,447, -1,275] |
| primary_backup | 99.76 | 58 | 380,907 | 239,201 | 0.812 | 18.9 | 1,686 | +0.33 [-0.16, +0.83] | +8,716 [+4,106, +13,325] |
| diversified | 100.00 | 0 | 381,791 | 242,241 | 0.462 | 6.7 | 360 | +0.58 [+0.08, +1.07] | +9,599 [+5,301, +13,897] |
| cost | 97.79 | 532 | 389,147 | 220,058 | 0.771 | 27.6 | 485 | -1.63 [-2.39, -0.88] | +16,956 [+11,563, +22,349] |
| reliability | 99.37 | 152 | 378,952 | 238,706 | 0.786 | 22.6 | 1,760 | -0.06 [-0.57, +0.45] | +6,761 [+2,227, +11,295] |
| risk_aware | 100.00 | 0 | 385,248 | 240,665 | 0.457 | 7.3 | 347 | +0.58 [+0.08, +1.07] | +13,056 [+8,769, +17,344] |
| role | 100.00 | 0 | 384,200 | 240,299 | 0.662 | 11.0 | 201 | +0.58 [+0.08, +1.07] | +12,009 [+7,949, +16,069] |
| legacy *(legacy engine, not matched)* | 74.23 | 6,180 | 205,029 | 167,394 | - | - | 0 | — | — |

**C — The preferred supplier fails (S1 Value, 20 d)**

| policy | fill % | lost | op. profit | purchase cost | HHI | switches | unmet units | Δ fill vs shared [95 % CI] | Δ profit vs shared [95 % CI] |
|---|---|---|---|---|---|---|---|---|---|
| shared | 98.61 | 332 | 368,539 | 240,810 | 0.704 | 31.9 | 2,447 | — | — |
| single | 95.32 | 1,124 | 351,382 | 231,109 | 0.644 | 54.9 | 3,095 | -3.30 [-4.37, -2.23] | -17,157 [-24,586, -9,728] |
| primary_backup | 98.80 | 286 | 375,576 | 239,668 | 0.688 | 31.4 | 2,200 | +0.19 [-0.47, +0.85] | +7,037 [+1,447, +12,627] |
| diversified | 100.00 | 0 | 372,957 | 249,174 | 0.460 | 9.4 | 477 | +1.39 [+0.54, +2.23] | +4,418 [-1,652, +10,487] |
| cost | 97.02 | 717 | 389,223 | 215,650 | 0.757 | 30.3 | 827 | -1.60 [-2.55, -0.64] | +20,684 [+13,290, +28,077] |
| reliability | 98.43 | 377 | 371,598 | 239,869 | 0.686 | 30.5 | 2,276 | -0.18 [-1.05, +0.68] | +3,059 [-4,485, +10,602] |
| risk_aware | 100.00 | 0 | 373,732 | 249,142 | 0.456 | 9.2 | 432 | +1.39 [+0.54, +2.23] | +5,193 [-920, +11,305] |
| role | 100.00 | 0 | 371,738 | 249,160 | 0.662 | 12.1 | 254 | +1.39 [+0.54, +2.23] | +3,198 [-3,024, +9,421] |
| legacy *(legacy engine, not matched)* | 60.15 | 9,553 | 108,746 | 136,850 | - | - | 0 | — | — |

**D — Limited capacity across all suppliers (35 % for 30 d)**

| policy | fill % | lost | op. profit | purchase cost | HHI | switches | unmet units | Δ fill vs shared [95 % CI] | Δ profit vs shared [95 % CI] |
|---|---|---|---|---|---|---|---|---|---|
| shared | 98.51 | 358 | 366,735 | 244,919 | 0.661 | 42.8 | 4,869 | — | — |
| single | 90.12 | 2,372 | 321,014 | 218,174 | 0.577 | 84.2 | 5,390 | -8.39 [-10.09, -6.69] | -45,721 [-56,138, -35,305] |
| primary_backup | 98.36 | 392 | 372,400 | 242,017 | 0.678 | 40.2 | 5,524 | -0.15 [-0.93, +0.64] | +5,665 [+267, +11,064] |
| diversified | 100.00 | 0 | 379,839 | 244,111 | 0.465 | 15.6 | 733 | +1.49 [+0.86, +2.12] | +13,104 [+9,315, +16,893] |
| cost | 96.79 | 771 | 386,353 | 216,391 | 0.701 | 40.8 | 3,325 | -1.72 [-2.47, -0.97] | +19,618 [+15,039, +24,197] |
| reliability | 97.99 | 483 | 366,670 | 242,503 | 0.665 | 38.5 | 4,971 | -0.52 [-1.28, +0.24] | -64 [-5,633, +5,504] |
| risk_aware | 100.00 | 0 | 381,136 | 243,372 | 0.461 | 15.0 | 712 | +1.49 [+0.86, +2.12] | +14,401 [+10,473, +18,329] |
| role | 100.00 | 0 | 379,712 | 243,567 | 0.664 | 20.0 | 787 | +1.49 [+0.86, +2.12] | +12,977 [+9,275, +16,680] |
| legacy *(legacy engine, not matched)* | 52.03 | 11,501 | 57,838 | 114,425 | - | - | 0 | — | — |

**E — Sequential supplier failures (S1, then S3, then S4; 15 d each)**

| policy | fill % | lost | op. profit | purchase cost | HHI | switches | unmet units | Δ fill vs shared [95 % CI] | Δ profit vs shared [95 % CI] |
|---|---|---|---|---|---|---|---|---|---|
| shared | 98.52 | 356 | 366,989 | 243,001 | 0.698 | 33.0 | 2,697 | — | — |
| single | 95.10 | 1,176 | 348,733 | 232,366 | 0.635 | 58.7 | 3,061 | -3.42 [-4.75, -2.09] | -18,256 [-26,748, -9,763] |
| primary_backup | 98.99 | 241 | 371,956 | 245,501 | 0.681 | 30.7 | 2,499 | +0.48 [-0.50, +1.46] | +4,967 [-1,412, +11,345] |
| diversified | 100.00 | 0 | 372,908 | 248,692 | 0.453 | 15.5 | 789 | +1.48 [+0.53, +2.43] | +5,919 [-414, +12,251] |
| cost | 98.10 | 458 | 388,281 | 222,786 | 0.714 | 28.5 | 1,299 | -0.42 [-1.48, +0.63] | +21,291 [+13,724, +28,859] |
| reliability | 98.16 | 441 | 365,791 | 242,958 | 0.672 | 32.4 | 2,395 | -0.35 [-1.34, +0.63] | -1,198 [-7,943, +5,547] |
| risk_aware | 100.00 | 0 | 373,359 | 248,499 | 0.448 | 16.5 | 752 | +1.48 [+0.53, +2.43] | +6,370 [-0, +12,740] |
| role | 100.00 | 0 | 371,342 | 248,575 | 0.653 | 18.4 | 540 | +1.48 [+0.53, +2.43] | +4,353 [-1,939, +10,645] |
| legacy *(legacy engine, not matched)* | 72.86 | 6,506 | 194,956 | 164,711 | - | - | 0 | — | — |

**F — Two suppliers fail for 30 days and then recover (S1 and S3)**

| policy | fill % | lost | op. profit | purchase cost | HHI | switches | unmet units | Δ fill vs shared [95 % CI] | Δ profit vs shared [95 % CI] |
|---|---|---|---|---|---|---|---|---|---|
| shared | 96.56 | 826 | 358,627 | 237,423 | 0.639 | 44.6 | 2,329 | — | — |
| single | 93.50 | 1,561 | 337,697 | 227,291 | 0.582 | 67.6 | 3,396 | -3.06 [-4.84, -1.28] | -20,931 [-31,753, -10,109] |
| primary_backup | 98.18 | 437 | 378,421 | 238,280 | 0.659 | 39.1 | 2,513 | +1.62 [+0.39, +2.85] | +19,793 [+12,401, +27,186] |
| diversified | 100.00 | 0 | 382,400 | 243,502 | 0.458 | 11.9 | 703 | +3.44 [+2.24, +4.64] | +23,773 [+15,827, +31,718] |
| cost | 96.56 | 827 | 386,776 | 213,227 | 0.752 | 31.7 | 985 | +0.00 [-1.41, +1.42] | +28,149 [+18,926, +37,371] |
| reliability | 97.41 | 622 | 365,115 | 243,093 | 0.669 | 37.9 | 1,910 | +0.85 [-0.22, +1.92] | +6,487 [-1,204, +14,179] |
| risk_aware | 100.00 | 0 | 383,861 | 242,767 | 0.456 | 10.4 | 685 | +3.44 [+2.24, +4.64] | +25,234 [+17,463, +33,006] |
| role | 100.00 | 0 | 381,918 | 242,767 | 0.660 | 13.8 | 494 | +3.44 [+2.24, +4.64] | +23,291 [+15,890, +30,691] |
| legacy *(legacy engine, not matched)* | 76.88 | 5,542 | 218,010 | 177,831 | - | - | 0 | — | — |

**G1 — Preferred supplier fails; express supplier 30 % dearer**

| policy | fill % | lost | op. profit | purchase cost | HHI | switches | unmet units | Δ fill vs shared [95 % CI] | Δ profit vs shared [95 % CI] |
|---|---|---|---|---|---|---|---|---|---|
| shared | 98.16 | 442 | 352,102 | 255,083 | 0.701 | 37.0 | 1,754 | — | — |
| single | 96.70 | 792 | 349,096 | 245,712 | 0.676 | 45.6 | 2,139 | -1.46 [-3.05, +0.13] | -3,006 [-13,146, +7,134] |
| primary_backup | 97.53 | 594 | 367,780 | 240,274 | 0.664 | 40.5 | 2,031 | -0.63 [-1.97, +0.70] | +15,678 [+7,206, +24,150] |
| diversified | 100.00 | 0 | 377,815 | 249,557 | 0.464 | 7.0 | 295 | +1.84 [+0.89, +2.79] | +25,713 [+19,103, +32,323] |
| cost | 97.21 | 672 | 390,485 | 215,591 | 0.755 | 29.2 | 725 | -0.95 [-2.14, +0.23] | +38,383 [+31,067, +45,699] |
| reliability | 98.25 | 421 | 360,435 | 250,020 | 0.689 | 34.5 | 1,711 | +0.09 [-0.93, +1.11] | +8,332 [+497, +16,168] |
| risk_aware | 100.00 | 0 | 392,153 | 238,692 | 0.467 | 6.2 | 209 | +1.84 [+0.89, +2.79] | +40,051 [+34,290, +45,812] |
| role | 100.00 | 0 | 378,019 | 248,325 | 0.667 | 12.2 | 178 | +1.84 [+0.89, +2.79] | +25,916 [+18,640, +33,193] |

**G2 — Preferred supplier fails; every supplier lead time +3 days**

| policy | fill % | lost | op. profit | purchase cost | HHI | switches | unmet units | Δ fill vs shared [95 % CI] | Δ profit vs shared [95 % CI] |
|---|---|---|---|---|---|---|---|---|---|
| shared | 95.95 | 971 | 347,292 | 232,382 | 0.634 | 50.0 | 2,435 | — | — |
| single | 91.20 | 2,113 | 318,480 | 221,356 | 0.623 | 67.7 | 3,130 | -4.75 [-5.92, -3.59] | -28,812 [-36,352, -21,272] |
| primary_backup | 95.60 | 1,056 | 347,938 | 231,711 | 0.637 | 52.1 | 2,868 | -0.35 [-1.91, +1.20] | +646 [-8,226, +9,519] |
| diversified | 100.00 | 0 | 370,658 | 249,621 | 0.460 | 9.4 | 441 | +4.05 [+3.01, +5.08] | +23,366 [+17,270, +29,462] |
| cost | 90.29 | 2,332 | 346,942 | 192,571 | 0.798 | 34.3 | 449 | -5.66 [-6.89, -4.42] | -350 [-8,358, +7,658] |
| reliability | 95.03 | 1,192 | 344,643 | 233,169 | 0.628 | 50.9 | 2,290 | -0.92 [-2.56, +0.72] | -2,649 [-12,322, +7,024] |
| risk_aware | 100.00 | 0 | 371,277 | 249,421 | 0.456 | 11.4 | 423 | +4.05 [+3.01, +5.08] | +23,985 [+17,932, +30,038] |
| role | 100.00 | 0 | 369,852 | 249,383 | 0.666 | 12.0 | 221 | +4.05 [+3.01, +5.08] | +22,560 [+16,642, +28,479] |

**H — Preferred supplier fails and demand surges (R1, R2 x2 for 15 d)**

| policy | fill % | lost | op. profit | purchase cost | HHI | switches | unmet units | Δ fill vs shared [95 % CI] | Δ profit vs shared [95 % CI] |
|---|---|---|---|---|---|---|---|---|---|
| shared | 95.78 | 1,068 | 372,106 | 247,645 | 0.605 | 45.8 | 2,708 | — | — |
| single | 91.16 | 2,237 | 342,789 | 234,133 | 0.616 | 69.2 | 3,191 | -4.62 [-5.98, -3.26] | -29,317 [-38,271, -20,364] |
| primary_backup | 95.19 | 1,217 | 370,789 | 245,846 | 0.590 | 45.9 | 2,566 | -0.59 [-1.60, +0.41] | -1,317 [-8,048, +5,414] |
| diversified | 99.83 | 42 | 395,358 | 260,818 | 0.459 | 12.8 | 614 | +4.06 [+3.22, +4.89] | +23,252 [+17,350, +29,155] |
| cost | 92.93 | 1,788 | 380,301 | 220,514 | 0.736 | 36.8 | 895 | -2.84 [-3.89, -1.80] | +8,195 [+738, +15,653] |
| reliability | 94.11 | 1,490 | 361,211 | 245,160 | 0.596 | 41.8 | 2,529 | -1.66 [-2.52, -0.81] | -10,895 [-17,114, -4,676] |
| risk_aware | 99.81 | 48 | 395,312 | 260,753 | 0.455 | 12.2 | 590 | +4.03 [+3.20, +4.86] | +23,206 [+17,341, +29,072] |
| role | 98.87 | 285 | 386,879 | 259,906 | 0.600 | 23.4 | 398 | +3.09 [+2.27, +3.92] | +14,773 [+8,962, +20,584] |
| legacy *(legacy engine, not matched)* | 57.11 | 10,830 | 96,133 | 136,850 | - | - | 0 | — | — |

**Disruption consequences (each policy against its own healthy run on the same seeds, fill-rate change in pts [95 % CI]).**
| Exp | shared | single | primary/backup | diversified | cost | reliability | risk-aware | role |
|---|---|---|---|---|---|---|---|---|
| B (S3 fails) | −0.26 [−0.70, +0.17] | −0.03 [−0.74, +0.67] | −0.14 [−0.29, +0.02] | 0.00 | +0.15 [−0.34, +0.64] | −0.24 [−0.43, −0.04] | 0.00 | 0.00 |
| C (S1 fails) | −1.07 [−1.89, −0.25] | −2.39 [−3.57, −1.20] | −1.09 [−1.73, −0.45] | 0.00 | −0.62 [−1.03, −0.21] | −1.17 [−1.77, −0.57] | 0.00 | 0.00 |
| D (35 % capacity) | −1.17 [−1.83, −0.52] | −7.58 [−9.32, −5.84] | −1.53 [−2.18, −0.88] | 0.00 | −0.84 [−1.47, −0.22] | −1.62 [−2.36, −0.88] | 0.00 | 0.00 |
| E (sequential) | −1.17 [−2.12, −0.21] | −2.60 [−3.95, −1.26] | −0.90 [−1.43, −0.36] | 0.00 | +0.46 [+0.04, +0.88] | −1.44 [−2.26, −0.62] | 0.00 | 0.00 |
| F (two fail, recover) | −3.13 [−4.31, −1.94] | −4.20 [−5.54, −2.87] | −1.71 [−2.48, −0.95] | 0.00 | −1.08 [−1.63, −0.52] | −2.20 [−3.05, −1.34] | 0.00 | 0.00 |
| H (failure + surge) | −3.91 [−4.72, −3.09] | −6.55 [−7.89, −5.20] | −4.71 [−5.41, −4.00] | −0.17 [−0.20, −0.13] | −4.70 [−5.55, −3.86] | −5.49 [−6.09, −4.89] | −0.19 [−0.24, −0.14] | −1.13 [−1.35, −0.90] |
Detection lag (agent engine, C): 1.55 days shared, 1.28 diversified, 1.82 cost-focused. Recovery (single-run v3 metric): in C the shared rule is `absorbed` in 23/30 and `recovered` in 7/30 trials; single-source 12/18; diversified 30/30 `absorbed`; in D single-source leaves 8/30 trials `not_recovered` within the horizon (mean recovery of the rest 28 days).
**Order shares in F** (percent of raw-material units ordered from each supplier by 30-day phase, first 10 validation seeds; S1 and S3 are down on days 30–59): shared S1 58 % / S3 41 % before the outage, 7 % / 3 % during (S2 38 %, S4 53 %), 17 % / 7 % on days 60–89 and 45 % / 7 % on days 90–119 — **S1 is re-adopted gradually, S3 hardly at all** (it was abandoned after rejections and stays distrusted); diversified returns to S1 25 % and S3 11 % on days 60–89 and 27 % / 23 % later; cost-focused stays at S4 82–89 % throughout.
**Cost/lead-time variants (G; same policy, same seeds, versus experiment C).** G1 (S3 30 % dearer): the shared rule's profit falls by 16.4k (purchase cost +14.3k) because it buys 19 % of its units from S3; diversified loses nothing on service (+4.9k profit) and risk-aware gains 18.4k (it shifts volume away from the dearer supplier: purchase cost −10.5k). G2 (every lead time +3 days): shared −2.66 pts of service and −21.2k profit, single-source −4.12 pts and −32.9k, cost-focused −6.73 pts and −42.3k (slow cheap supply with thin buffers), while diversified and risk-aware keep 100 % fill at −2.3k/−2.5k profit.

## 8. What the benchmark shows (and what it does not)
**Meaningful trade-offs exist (evidence).**
* *Service versus cost:* the cost-focused rule is the most profitable policy in experiments A–F (+17.0k to +28.1k over the shared rule; interval excludes zero in all six) because it buys 68 % of its units from the cheapest supplier (purchase cost −26k in A); the price is service: −2.05 pts in A, −1.6 to −1.7 in B–D and −2.84 in H (0 in F, −0.4 in E, intervals in E/F include zero). In G1, G2 and H the risk-aware/diversified policies are the most profitable. The diversified policies serve 100 % but their purchase cost differs from the shared rule by −5.5k to +17.2k (the higher figures simply buy and sell more units) and is 25–30k above the cost-focused rule; they use all four suppliers (HHI 0.46) and change primary source far less often than the default (5–16 switches against 23–50) — **against the default, diversification shows no service, switching or cost penalty here; its measured price is the saving forgone against the cost-focused rule and a heavy use of the dearest, smallest supplier (S3 runs at 49 % of its capacity under diversified, 36 % under the default)**.
* *Single-source is worst everywhere* it matters (−1.5 to −8.4 pts, −3k to −46k profit; the G1 interval includes zero) because it cannot overflow when the chosen supplier's capacity is exceeded: a fair consequence of the information limit, not of an unfair setup (capacity is unknown to buyers until acknowledgements arrive).
* *Capacity binds:* in D the express supplier ships exactly its reduced capacity; unmet orders (units refused by suppliers) rise from ≈ 2.0k (A) to ≈ 4.9k for the default rule, and from ≈ 0.25k to ≈ 0.73k for the diversified policies.
* *Role-objective and risk-aware policies behave like the diversified one on service* (both spread over 3–4 suppliers) and differ from it in concentration (role HHI 0.66 against 0.46, because plants diversify but warehouses/distributors/retailers do not) and cost.
* *Reliability-focused* selection is not distinguishable from the default except slightly worse in H.
**Ceiling effect (limitation of this version, not tuned away).** Diversified, risk-aware and role policies reach exactly 100.00 % fill in every disruption except the surge, so on service they cannot be told apart from each other and their disruption impact is zero: with four suppliers and ≥ 2× aggregate capacity even a two-supplier loss is absorbed. Their profit, cost, concentration and switching still differ. A harsher design (v1.1: less aggregate capacity, longer outages, fewer buffers) would need new validation seeds.
**What it does not show.** No policy is shown to be better *in general*; diversified sourcing beats the default here partly because the default concentrates on a capacity-limited supplier it cannot see the limit of (S3) — a property of the default rule that this benchmark exposes, not an advantage of "intelligence". The legacy engine's very low service (52–77 %) reflects its single sourcing of S3 and capacity-blindness (C equals A exactly: it never uses S1); it is a reference, not a competitor.

## 9. PC-11 acceptance review
Original acceptance criterion: *"On the benchmark, with four comparable suppliers no supplier receives > 70 % of orders by default; a single-supplier outage costs measurably less service than under the current rule (CI excludes zero); cheapest-reliable supplier is used (probe case S2)."* plus the description: risk term in the score, configurable diversification (target share, cap), orders to more than two suppliers.
| Item | Status | Evidence |
|---|---|---|
| Four comparable suppliers on the benchmark | **Met** (this benchmark) | §3 |
| No supplier receives > 70 % of orders **by default** | **Not met** | Default rule: S1 77 % of shipped units in A and 76 % in B (≤ 58 % where S1 or capacity is disrupted). Opt-in policies meet it: diversified 36 %, risk-aware 36 %, role 35 % (largest share). (Measured as shipped units; ordered units per supplier are not stored per trial.) |
| A single-supplier outage costs measurably less service than under the current rule (CI excludes zero) | **Met for the opt-in policies, not by default** | C: diversified/risk-aware/role +1.39 pts [+0.54, +2.23] vs shared (30/30 pairs at 100 %); B: +0.58 [+0.08, +1.07]. The default rule is unchanged |
| Cheapest-reliable supplier is used (probe case S2) | **Not demonstrated** | The original probe configuration is not in this network. Here the cheapest supplier (S4) is also the least reliable; it receives 5 % of units under the default rule, 28 % under diversified, 68 % under cost-focused (which then loses 2.05 pts of service). No rule of the form "cheapest supplier above a reliability bar" exists in the engine |
| Score includes expected landed cost and a supply-risk term | **Met** (PC-10) | `risk_aware` profile; trace shows score parts |
| Configurable diversification (target share, no source above X %) | **Met** (PC-10) | `max_share`, `max_suppliers`, `max_cost_premium`; tests |
| Orders to more than two suppliers | **Met** | diversified uses up to 4 suppliers; first allocation S3/S1/S2 |
| *By default* | **Not met, and not changed** | Making a diversified rule the default would be a behaviour change for the maintainer to decide: it improves service and profit on this benchmark but showed no benefit and a profit cost for the role variant on the PC-09 benchmark, and the shared rule's weakness it exploits is partly the benchmark's capacity-limited supplier. |
**Conclusion: PC-11 stays ◐ (partly met).** The machinery exists and the opt-in policies satisfy the outage criterion with statistical support; the default-behaviour criteria and the probe case are not satisfied.

## 10. Reproducibility and versioning
Result identity = (`MS_VERSION`, `definition_hash`, split, seeds). `tests/test_ms_benchmark.py` fails if either committed result file carries another hash, other seeds, failed trials, or per-trial arrays that do not reproduce the stored paired statistics. Any change to a parameter, experiment, policy or seed set requires a new version **and fresh validation seeds**; old files stay. Reproduce (≈ 10 minutes each, from `backend/`):
```bash
python tools/run_ms_benchmark.py --split development --out ../docs/ms_benchmark_development_v1.0.0.json
python tools/run_ms_benchmark.py --split validation  --out ../docs/ms_benchmark_validation_v1.0.0.json
```

## 11. Limitations
Not calibrated; one topology; 4 suppliers with ample aggregate capacity (ceiling effects, §8); sister plants with full-flow capacity are generous; reliability is modelled only as shipment hiccups; no trust gap, so nothing here says anything about supplier learning (PC-12); 30 trials per cell (intervals for effects below ~0.5 point of fill rate are wide); results are about the agent engine and its sourcing rules, and the legacy engine is shown only as a different-assumption reference; "orders" in criterion 1 are measured as shipped units; purchase cost does not include contractual or administrative costs of using more suppliers (none exist in the model); many comparisons (9 experiments × 7 policies × several KPIs) were examined and no multiple-comparison correction was applied.
