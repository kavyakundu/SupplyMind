# Legacy engine shortfall (PC-34) — investigation report

**Date:** 2026-11-16 · **Question:** why does the legacy engine lose ~26 % of sales on a healthy 45-node network (fill 0.743) where the agent engine loses < 1 % (0.992)?
**Verdict in one paragraph.** *Not an implementation defect.* The legacy engine does exactly what its rules say (hand-calculated tests reproduce its arithmetic day by day). The shortfall comes from two **policy limitations that this dense network triggers hard**: (1) **capacity-blind single sourcing with a deterministic key tie-break** — every buyer in a tier picks the same lowest-key seller, so a tier of identical parallel nodes behaves like *one* node (one supplier shipping 400/day against 540/day of demand); this explains about 23 of the 25 points of difference; (2) **a fixed (s,S) that is not sized for the lead time** (about 2 points). The agent engine avoids (1) by learning capacities from acknowledgements and splitting orders, and (2) by sizing its target from the lead time it observes. No engine code was changed; 13 characterisation tests were added. Scripts used for the traces were throw-away; every number below is reproducible from `tests/test_legacy_engine_investigation.py`.

## 1. Reproduction (same network, nodes, lanes, initial stock, demand parameters, horizon 365, seeds 1–5)
Network: 4 suppliers (cap 400, rel 0.95), 2 manufacturers (cap 500), 3 warehouses (cap 600), 6 distributors (cap 300), 30 retailers (demand 18/day, (s,S) = (45,100)); 92 lanes, lead 2 days; each retailer has two distributors. Total demand ≈ 540 units/day. (This is the "dense" network of the investigation, built by `dense()` in `tests/test_legacy_engine_investigation.py`.)
| Seed | Legacy fill | Agent fill | Demand legacy / agent (units) |
|---|---|---|---|
| 1 | 0.7426 | 0.9924 | 197,551 / 196,685 |
| 2 | 0.7450 | 0.9909 | 196,620 / 196,720 |
| 3 | 0.7434 | 0.9906 | 197,311 / 197,323 |
| 4 | 0.7411 | 0.9910 | 197,589 / 195,880 |
| 5 | 0.7426 | 0.9869 | 197,178 / 197,718 |
Reproduced on every seed (legacy 0.741–0.745, agent 0.987–0.992). The two engines draw demand from different random streams, so demand totals differ by < 1 %: not the cause. Shortfall is steady (0.748 / 0.742 / 0.742 / 0.741 by quarter), so it is not a start-up transient. Orders: legacy 3,006 vs agent 11,775 (seed 1).

## 2. Where legacy loses units (steady state, days 50–365, seed 1; units/day)
| Tier | Legacy shipped out | Legacy received | Legacy avg stock/node | Agent shipped out | Agent received | Agent avg stock/node |
|---|---|---|---|---|---|---|
| Supplier | **400.0** | — | — | 541.2 | — | — |
| Manufacturer | 400.0 | 400.0 | 319.7 | 542.4 | 539.0 | 1,197.8 |
| Warehouse | 400.0 | 400.0 | 400.0 | 540.5 | 541.6 | 1,204.3 |
| Distributor | 399.5 | 400.0 | 62.9 | 539.4 | 540.8 | 270.7 |
| Retailer | — | 399.5 | 19.4 | — | 539.9 | 64.9 |
| Demand / served / lost | 542.0 / 399.8 / **142.2** | | | 539.2 / 539.2 / 0.0 | | |
Production: legacy 400/day of a 1,000/day capacity (40 % utilisation); agent 539.8/day. **Every legacy tier moves exactly 400 units/day, the capacity of one supplier.** Units are lost at the very top of the chain and the shortage propagates down: the retailers are simply the place where it becomes visible. Daily trace (seed 1):
| Day | Legacy: S0 shipped | S0 backlog | M0 stock | M1 stock | retailer stock | lost | Agent: all suppliers shipped (cum.) | retailer stock | lost |
|---|---|---|---|---|---|---|---|---|---|
| 0 | 400 | 3,066 | 100 | 600 | 1,270 | 0 | 0 | 1,261 | 0 |
| 3 | 400 | 1,866 | 0 | 600 | 1,162 | 39 | 0 | 735 | 8 |
| 10 | 400 | 1,590 | 0 | 600 | 666 | 149 | 3,600 | 796 | 111 |
| 30 | 400 | 1,547 | 0 | 600 | 771 | 166 | 8,608 | 1,999 | 0 |
| 60 | 400 | 2,121 | 0 | 600 | 536 | 149 | 10,195 | 2,003 | 0 |
| 119 | 400 | 2,141 | 0 | 600 | 608 | 147 | 16,273 | 1,780 | 0 |
The legacy supplier S0 ships its full 400 every day from day 0 with a standing backlog of 1,500–3,000 units; M0 is empty from day 1; **M1's 600 units sit untouched for the whole run**. The agent engine's early stockouts (about 90–110 units/day around days 5–10) are a start-up effect; it has essentially none after day 20.

## 3. Root cause (with evidence)
### 3.1 Capacity-blind single sourcing, key tie-break (≈ 23 points)
`Simulation._rank` scores each candidate source (reliability 0.5, lead 0.25, cost 0.25) and sorts by `(−score, source key)`; `_decide` then orders the *whole* quantity from the first. It never looks at the seller's capacity, backlog or other buyers. In a tier of identical nodes all scores tie, so **every buyer picks the lowest key**:
* legacy units shipped by supplier: `{S0: 146,000}` (S1–S3: 0); manufacturer orders: only `M0` (136 orders, `M1` never); the same herding applies to warehouses and distributors.
* Effective capacity of a tier = one node: S0 400/day and M0 500/day against 540/day demand.
Controlled removal of the bottlenecks (legacy, 365 days, seed 1; `test_dense_network_decomposition_of_the_shortfall` asserts the same bands at 240 days):
| Change | Legacy fill |
|---|---|
| none | 0.743 |
| supplier capacity 5,000 only | 0.914 |
| manufacturer capacity 5,000 only | 0.743 (no effect: the supplier is the bottleneck) |
| suppliers + manufacturers ample | 0.961 |
| + warehouses and distributors ample | 0.976 |
Rewiring so that each manufacturer has its own suppliers did **not** help (0.743): the herding simply moves to the next tier. This is not a bug in `_rank` (it does what it says) — it is the **documented limitation** "single sourcing per order, no capacity-aware ordering" (a limitation of the legacy engine, now described in `SIMULATION_ENGINE.md` §4), but the documentation did not say that identical parallel nodes collapse to one.
### 3.2 Fixed reorder point not sized for the lead time (≈ 2 points)
With ample capacity legacy still loses 2.4 % (0.976). Raising the retailer policy from (45,100) to (80,160) gives **0.995 vs agent 0.9945** on the same network. Hand-calculated single-retailer cases (below) show the mechanism: s = 45 covers a 2-day lead exactly but not a 4-day lead (26 of every 144 units lost). The agent engine computes its target from the lead time it observes.
### 3.3 What is NOT the cause
Not demand (differences < 1 %); not a start-up transient; not production capacity (40 % utilised); not lane capacity or lead times (identical in both); not unit loss (the daily conservation invariant holds, `check_invariants`); not the order-of-operations (hand tables match).

## 4. Controlled experiments (hand-calculated; constant demand; `tests/test_legacy_engine_investigation.py`)
| # | Setup | Hand-calculated expectation | Result |
|---|---|---|---|
| 1 | S → R, lead 2, demand 18, (s,S) = (45,100), start 60 | stock at end of days 0–6: 42, 24, 64, 46, 28, 10, 64; no loss | exact match |
| 2 | same, lead 4 | stock 42, 24, 6, 0, 40, 22, 4, 0, 42, 24, 6, 0, 40; lost 12 and 14 per 8-day cycle; long-run fill 1 − 26/144 = 0.819 | exact match; 800-day fill 0.82 |
| 3 | lead 1…8 with fixed (45,100) | fill non-increasing; 1.0 for lead ≤ 2 | confirmed (agent engine at lead 4: > 0.97 vs legacy < 0.85) |
| 4 | supplier capacity 10 vs demand 18 | steady sales = 10/day, fill ≈ 10/18 | confirmed |
| 5 | S → M(cap 10) → R | production ≤ 10/day, sales ≈ 10/day | confirmed |
| 6 | S → M → W → R, ample capacity | fill 1.0; each tier ships ≈ 18 × H within its target level | confirmed |
| 7 | two identical suppliers (10/day each), demand 18 | 20/day exists; legacy uses only the lowest key → fill ≈ 10/18 | confirmed (S1 shipped 0); agent uses both, fill > 0.9 |
| 8 | swap the keys; make the other supplier better | lowest key wins ties; a strictly better supplier wins regardless | confirmed |
| 9 | dense network with no bottleneck and (80,160) | legacy ≈ agent | within 1 point |
Because the unit tests reproduce the engine's arithmetic exactly, "bug in the day loop / ordering arithmetic" is excluded with evidence, not assumption.

## 5. Defects, legitimate differences, intentional differences
| Item | Classification |
|---|---|
| All buyers in a tier choose the same seller; capacity ignored | **Legitimate model limitation (documented, now with its consequence stated).** Not an implementation defect. Highly consequential for any network with parallel identical nodes. |
| Fixed (s,S) independent of lead time | Intentional (it is the policy); the user owns the parameters. |
| Orders 3,006 vs 11,775 | Policy difference: legacy places a few large order-up-to orders, the agent engine many small smoothed ones. |
| Information: omniscient vs messages/acks | Intentional architectural difference. |
| Storage, expedite, message delay | Modelled by the agent engine only (documented). |
| Manufacturer capacity limits production and shipping together | Documented simplification. |
| Daily accounting, conservation | No defect found; invariants hold. |
**Defects found and fixed: none.** No engine code was changed, so no historical result is affected.

## 6. Remaining differences (not to be "fixed")
Information model, ordering policy (fixed (s,S) single-source vs forecast base-stock with splitting), storage and expedite, message latency, per-agent decision traces, profit/bullwhip definitions are shared (since PC-01…03) but dynamics differ. Legacy numbers are therefore not interchangeable with agent numbers; legacy remains a faithful implementation of a simple central (s,S) policy.

## 7. Recommendation on the default engine
**Evidence-based, not fill-rate-based.** The legacy engine is *correct for its rules*, and on the template (distinct nodes, lead 1–3, demand covered by one source per tier) both engines give fill 1.0. The problem is that its rules mis-model any network where a tier has parallel nodes: it silently uses one. Users building networks in the designer will routinely add parallel suppliers/warehouses, so the legacy engine would give them quietly wrong conclusions (idle stock, non-binding extra capacity, "no value in a second supplier"). The agent engine uses parallel nodes, and — as test 9 shows — agrees with legacy once the structural limits are removed, so its higher fill is explained, not suspicious. Its own decision quality remains unvalidated (see `SIMULATION_ENGINE.md` §2.2).
**Recommendation:**
1. **Make the agent engine the default for newly created scenarios** that omit `policy.engine` (the UI already sends it). Never rewrite stored scenarios; re-running a stored legacy scenario keeps using legacy. **Implemented 2026-11-16** (items 1–3: agent default for new scenarios, legacy kept as a reference engine, PC-36 warning in the API and the scenario builder).
2. **Keep the legacy engine as a reference / comparison engine**: it is a transparent central (s,S) baseline that is useful for teaching and for isolating the value of information and adaptive policies. Label it "reference (central, single-source)".
3. **Do not repair the legacy engine to resemble the agent engine** (the 90 regression tests and the comparison value depend on it staying simple). Instead add a **validation warning** when the legacy engine is selected on a network that has parallel nodes in a tier (PC-36), and state the single-sourcing consequence in the UI/API docs.
4. Optional later: a clearly named legacy variant with capacity-aware ordering only if a concrete need appears.
