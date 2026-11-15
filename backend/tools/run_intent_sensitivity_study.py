"""PC-59 sensitivity study: how much do the `intended` concentration metrics and the revised PC-51 conclusions depend on the attribution convention? From backend/:
    python tools/run_intent_sensitivity_study.py --out ../docs/intent_sensitivity_study_v1.2_seeds12000.json

Why new simulations: the stored runs and studies keep no per-order acknowledgements (only aggregates), so the conventions cannot be re-applied to them. Instead every convention is
applied to the SAME run: the production (reference) intent book and three read-only alternative books are fed by the same events (`AgentSimulation(intent_conventions=...)`); no
decision, event or outcome changes (checked below and in tests/test_intent_conventions.py), so the differences isolate the attribution.

Frozen benchmark v1.2.0 (hash 2208aec9ceb82e3f), NEW seeds 12000-12029 (verified never used: the largest seed of any earlier study or benchmark is 11029; this range is disjoint
from PC-09 1000s, PC-10 2000s, PC-43 3000s/4000s, PC-48 5000s/6000s, PC-50 7000s/8000s, PC-51 9000-9029, PC-52 10000-10029, PC-55 11000-11029). One pre-specified run; no earlier
result file is read or written; nothing is chosen after looking at results. Experiments A, B, C, D, E, F, H, I x 8 policies x 30 paired seeds = 64 cells, agent engine, supplier tier.

PRE-SPECIFIED (fixed before the run)
Conventions: reference (PC-55: pool first, same supplier first, oldest first); pending_aware (recovery capped at the part of the order the buyer's own plan attributes to the confirmed
  shortfall; pending/accepted orders count as inbound; nothing unacknowledged is a failure); fifo_any (oldest first, any supplier); proportional (spread over the order's lines and over the
  pool entries). Not implemented, because the engine records nothing that supports them: treating pending orders as probable failures, inferring supplier intentions or hidden causes.
Metrics per trial (buyer-weighted over the buyers with a choice, supplier tier): intended HHI, shift_intended_to_accepted (accepted - intended), shift_requested_vs_intended
  (requested - intended), reorder_share ((retried + reallocated) / ordered), active suppliers and effective suppliers (1/HHI) of the intended allocation, pooled intended shares by supplier;
  per buyer: intended HHI, reorder share, active suppliers. Invariant by construction (checked, must be identical in all conventions): requested, accepted and received HHI and shares,
  the PC-51 shift (accepted - requested), ordered units.
Comparisons: for each alternative against the reference, per cell, the paired difference of every metric (mean over the 30 trials with its 95 % t-interval).
Materiality of |cell mean difference| (HHI-type metrics: intended HHI, both shifts / reorder_share / supplier counts): moderate >= 0.01 / 0.02 / 0.10, material >= 0.02 / 0.05 / 0.25.
  Classification of a metric for an alternative over the 64 cells: 'material' if at least a quarter of the cells reach the material threshold; else 'moderate' if at least a quarter reach the
  moderate threshold; else 'invariant' if every cell is below 0.002 (counts: 0.01); else 'small'.
Robustness checks, evaluated under EVERY convention (Holm-Bonferroni inside each family of 64 two-sided paired t-tests, alpha 0.05):
  R1 accepted - intended HHI: number supported, positive and negative.
  R2 cost-focused sourcing: the sign (and support) of the mean shift_intended_to_accepted in each of its 8 experiments (PC-55 found it negative in A, E, F, H, I).
  R3 PC-51 interpretation: the PC-55 'materially changed' rule recomputed (|effect - PC-51 effect| >= 0.02, or different sign, or different Holm support; PC-51 effect = accepted - requested
     recomputed on these trials): the PC-51 conclusion counts as materially changed if more than a quarter of the 64 cells are.
  R4 ordering: in how many of the 7 experiments A-H (without I) the mean shift_intended_to_accepted of each of diversified, risk_aware and role is below the default's.
  R5 overstatement: over the non-diversifying policies (shared, single, primary_backup, reliability, cost) in A-H (cells where the PC-51 effect exceeds 0.005), the median and the share of
     cells with (effect / PC-51 effect) <= 0.7.
A conclusion is called ROBUST only if it holds under all four conventions (thresholds: R1 at least 50 of 64 supported; R2 same sign pattern as the reference in at least 7 of the 8 cost cells;
  R3 'materially changed' under all four; R4 at least 6 of 7 experiments under every convention; R5 share >= 0.75 under every convention); otherwise CONVENTION-SENSITIVE.
Integrity checks recorded: every run's books reconciled (all conventions); the reference book equals the production concentration exactly; requested / accepted / received identical across
  conventions; a control re-run WITHOUT the alternative books for the first 2 seeds of every arm must have identical events, time series, decisions and metrics.
"""
import argparse
import json
import pathlib
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from supplymind import benchmark_ms12 as bm  # noqa: E402
from supplymind import mcstats  # noqa: E402
from supplymind.engine import AgentSimulation, Disruption, LaneSpec, NodeSpec  # noqa: E402
from supplymind.engine.intent import CONVENTIONS  # noqa: E402

STUDY_SEEDS = [12000 + i for i in range(30)]
EXPERIMENTS = ["A", "B", "C", "D", "E", "F", "H", "I"]
STRESS = ["A", "B", "C", "D", "E", "F", "H"]
POLICIES = ["shared", "single", "primary_backup", "diversified", "cost", "reliability", "risk_aware", "role"]
NON_DIVERSIFYING = ["shared", "single", "primary_backup", "reliability", "cost"]
ALTERNATIVES = ["pending_aware", "fifo_any", "proportional"]
METRICS = ["hhi_intended", "shift_intended_to_accepted", "shift_requested_vs_intended", "reorder_share", "active_intended", "effective_intended"]
THRESH = {"hhi_intended": (0.01, 0.02, 0.002), "shift_intended_to_accepted": (0.01, 0.02, 0.002), "shift_requested_vs_intended": (0.01, 0.02, 0.002),
          "reorder_share": (0.02, 0.05, 0.002), "active_intended": (0.10, 0.25, 0.01), "effective_intended": (0.10, 0.25, 0.01)}      # (moderate, material, invariant tolerance)
MATERIAL_PC51 = 0.02


def build(exp, policy, seed, conventions):
    net = bm.network(exp["network"])
    nodes, lanes = [NodeSpec.from_dict(n) for n in net["nodes"]], [LaneSpec.from_dict(l) for l in net["lanes"]]
    return AgentSimulation(nodes, lanes, bm.HORIZON, seed, [Disruption.from_dict(d) for d in exp["disruptions"]], {"engine": "agent", **bm.POLICIES[policy]}, intent_conventions=conventions)


def extract(tier):
    """Metrics of one convention from its supplier-tier block (`concentration.tier_block`)."""
    s, buyers = tier["system"], tier["buyers"]
    inc = [b for b in buyers.values() if b["has_choice"] and b["intended"]["status"] == "ok"]
    w = sum(b["intended"]["total"] for b in inc)
    out = {"hhi_intended": s["intended"]["buyer_weighted"]["hhi"], "shift_intended_to_accepted": s["shift_intended_to_accepted"]["buyer_weighted_hhi"],
           "shift_requested_vs_intended": s["shift_requested_vs_intended"]["buyer_weighted_hhi"], "reorder_share": s["intent"]["reorder_share"],
           "active_intended": s["intended"]["buyer_weighted"]["active"], "effective_intended": round(sum(b["intended"]["total"] * b["intended"]["effective_suppliers"] for b in inc) / w, 4) if w else None,
           "top1_intended": s["intended"]["buyer_weighted"]["top1"], "pooled_hhi_intended": s["intended"]["pooled"]["hhi"]}
    for sup, v in (s["intended"]["pooled"].get("shares") or {}).items():
        out[f"pooled_share_{sup}"] = v
    for k, b in sorted(buyers.items()):
        if b["has_choice"]:
            out[f"buyer_{k}_hhi_intended"] = b["intended"]["hhi"]
            out[f"buyer_{k}_reorder_share"] = (b["intent"] or {}).get("reorder_share")
            out[f"buyer_{k}_active_intended"] = b["intended"]["active"]
    return out


def invariants(tier):
    s = tier["system"]
    return {"hhi_requested": s["requested"]["buyer_weighted"]["hhi"], "hhi_accepted": s["accepted"]["buyer_weighted"]["hhi"], "hhi_received": s["received"]["buyer_weighted"]["hhi"],
            "shift_pc51_accepted_minus_requested": s["shift"]["buyer_weighted_hhi"], "ordered_units": s["intent"]["ordered_units"],
            "pooled_requested": s["requested"]["pooled"]["shares"], "pooled_accepted": s["accepted"]["pooled"]["shares"], "pooled_received": s["received"]["pooled"]["shares"]}


def trial(exp, policy, seed, control):
    sim = build(exp, policy, seed, CONVENTIONS)
    res = sim.run()
    src = res["metrics"]["sourcing"]
    sens = src["intent_sensitivity"]
    tiers = {c: v["supplier_tier"] for c, v in sens["conventions"].items()}
    ref_inv = invariants(tiers["reference"])
    row = {"conv": {c: extract(t) for c, t in tiers.items()}, "inv": ref_inv, "fill_rate": res["metrics"]["fill_rate"],
           "checks": {"books_reconciled": sens["reconciled"], "production_intent_reconciled": src["intent"]["reconciled"], "flows_reconciled": src["flows"]["reconciled"],
                      "reference_equals_production": src["concentration"]["tiers"]["supplier"]["system"]["intended"] == tiers["reference"]["system"]["intended"],
                      "invariant_bases_identical": all(invariants(t) == ref_inv for t in tiers.values()),
                      "decisions_unchanged": None}}
    if control:
        plain = build(exp, policy, seed, None).run()
        strip = lambda m: {**m, "sourcing": {k: v for k, v in m["sourcing"].items() if k != "intent_sensitivity"}}
        row["checks"]["decisions_unchanged"] = (plain["events"] == res["events"] and plain["timeseries"] == res["timeseries"] and plain["decisions"] == res["decisions"]
                                                and plain["metrics"] == strip(res["metrics"]))
    return row


def mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--trials", type=int, default=30)
    ap.add_argument("--seed-start", type=int, default=12000, help="only for pipeline smoke tests on throw-away seeds; the study itself uses 12000-12029")
    a = ap.parse_args()
    seeds = [a.seed_start + i for i in range(a.trials)] if a.seed_start != 12000 else STUDY_SEEDS[:a.trials]
    exps = {e["id"]: e for e in bm.EXPERIMENTS if e["id"] in EXPERIMENTS}
    out = {"study": "PC-59 attribution sensitivity of procurement intent", "benchmark": {"id": bm.MS_ID, "version": bm.MS_VERSION, "definition_hash": bm.definition_hash()},
           "seeds": seeds, "conventions": list(CONVENTIONS), "thresholds": {k: list(v) for k, v in THRESH.items()}, "experiments": {}}
    t0 = time.time()
    for eid, exp in exps.items():
        out["experiments"][eid] = {"name": exp["name"], "network": exp["network"], "policies": {}}
        for p in POLICIES:
            rows = [trial(exp, p, s, control=(i < 2)) for i, s in enumerate(seeds)]
            per = {c: {k: [r["conv"][c].get(k) for r in rows] for k in rows[0]["conv"][c]} for c in CONVENTIONS}
            inv = {k: [r["inv"][k] for r in rows] for k in ("hhi_requested", "hhi_accepted", "hhi_received", "shift_pc51_accepted_minus_requested", "ordered_units")}
            out["experiments"][eid]["policies"][p] = {
                "per_trial": per, "invariant_per_trial": inv, "fill_rate": [r["fill_rate"] for r in rows],
                "mean": {c: {k: (None if mean(v) is None else round(mean(v), 4)) for k, v in per[c].items()} for c in CONVENTIONS},
                "checks": {k: (all(r["checks"][k] for r in rows if r["checks"][k] is not None) if any(r["checks"][k] is not None for r in rows) else None) for k in rows[0]["checks"]},
                "control_runs": sum(1 for r in rows if r["checks"]["decisions_unchanged"] is not None)}
            print(f"{eid} {p}: done ({time.time() - t0:.0f} s)", flush=True)
    E = out["experiments"]
    cells = [(e, p) for e in EXPERIMENTS for p in POLICIES]
    # ---- differences against the reference ------------------------------------------------------------------------------------------
    diffs: dict = {}
    for alt in ALTERNATIVES:
        diffs[alt] = {}
        for m in METRICS:
            moderate, material, tol = THRESH[m]
            rows = []
            for e, p in cells:
                pt = E[e]["policies"][p]["per_trial"]
                pairs = [(x, y) for x, y in zip(pt["reference"][m], pt[alt][m]) if x is not None and y is not None]
                d = mcstats.describe_paired(pairs, None)
                rows.append({"experiment": e, "policy": p, "mean_difference": None if d["diff"]["mean"] is None else round(d["diff"]["mean"], 4),
                             "ci_low": None if d["diff"]["ci"]["low"] is None else round(d["diff"]["ci"]["low"], 4), "ci_high": None if d["diff"]["ci"]["high"] is None else round(d["diff"]["ci"]["high"], 4), "n": d["n"]})
            vals = [abs(r["mean_difference"]) for r in rows if r["mean_difference"] is not None]
            n = len(vals)
            n_mat, n_mod = sum(1 for v in vals if v >= material), sum(1 for v in vals if v >= moderate)
            cls = "material" if n_mat >= n / 4 else ("moderate" if n_mod >= n / 4 else ("invariant" if all(v < tol for v in vals) else "small"))
            diffs[alt][m] = {"classification": cls, "cells": n, "cells_material": n_mat, "cells_moderate_or_more": n_mod, "max_abs_difference": round(max(vals), 4) if vals else None,
                             "median_abs_difference": round(sorted(vals)[n // 2], 4) if vals else None, "detail": rows}
    out["differences_vs_reference"] = diffs
    # ---- robustness checks under every convention ---------------------------------------------------------------------------------------
    def holm(items):
        adj = mcstats.holm_adjust([x["p"] for x in items])
        for x, h in zip(items, adj):
            x["holm_p"], x["significant"] = h, (None if h is None else bool(h < 0.05))
    pc51 = []
    for e, p in cells:
        inv = E[e]["policies"][p]["invariant_per_trial"]
        pc51.append({"experiment": e, "policy": p, **mcstats.paired_t_test(zip(inv["hhi_requested"], inv["hhi_accepted"]))})
    holm(pc51)
    rob: dict = {}
    for c in CONVENTIONS:
        fam = []
        for e, p in cells:
            pt = E[e]["policies"][p]["per_trial"][c]
            inv = E[e]["policies"][p]["invariant_per_trial"]
            fam.append({"experiment": e, "policy": p, **mcstats.paired_t_test(zip(pt["hhi_intended"], inv["hhi_accepted"]))})
        holm(fam)
        mean_shift = {(x["experiment"], x["policy"]): x["mean"] for x in fam}
        sup = {(x["experiment"], x["policy"]): x["significant"] for x in fam}
        pc = {(x["experiment"], x["policy"]): x for x in pc51}
        r1 = {"tests": len(fam), "supported": sum(1 for x in fam if x["significant"]), "supported_positive": sum(1 for x in fam if x["significant"] and x["mean"] > 0),
              "supported_negative": sum(1 for x in fam if x["significant"] and x["mean"] < 0)}
        cost = {e: {"mean_shift": round(mean_shift[(e, "cost")], 4), "supported": sup[(e, "cost")]} for e in EXPERIMENTS}
        changed = []
        for (e, p), v in mean_shift.items():
            base = pc[(e, p)]
            ch = abs(v - base["mean"]) >= MATERIAL_PC51 or (v > 0) != (base["mean"] > 0) or bool(sup[(e, p)]) != bool(base["significant"])
            changed.append(ch)
        n_changed = sum(changed)
        order_ok = []
        for e in STRESS:
            ms = {p: mean_shift[(e, p)] for p in ("shared", "diversified", "risk_aware", "role")}
            order_ok.append(all(ms[p] < ms["shared"] for p in ("diversified", "risk_aware", "role")))
        ratios = [mean_shift[(e, p)] / pc[(e, p)]["mean"] for e in STRESS for p in NON_DIVERSIFYING if pc[(e, p)]["mean"] > 0.005]
        rs = sorted(ratios)
        rob[c] = {"R1_accepted_minus_intended": r1, "R2_cost_focused": cost,
                  "R3_pc51_materially_changed": {"cells": len(changed), "materially_changed": n_changed, "share": round(n_changed / len(changed), 4), "conclusion_changed": n_changed > len(changed) / 4},
                  "R4_ordering": {"experiments_where_diversified_family_below_default": sum(order_ok), "of": len(STRESS), "by_experiment": dict(zip(STRESS, order_ok))},
                  "R5_overstatement": {"cells": len(ratios), "median_ratio": round(rs[len(rs) // 2], 4) if rs else None, "share_at_most_0.7": round(sum(1 for x in ratios if x <= 0.7) / len(ratios), 4) if ratios else None},
                  "family1_detail": fam}
    ref_cost = {e: v["mean_shift"] < 0 for e, v in rob["reference"]["R2_cost_focused"].items()}
    verdict = {"R1": all(rob[c]["R1_accepted_minus_intended"]["supported"] >= 50 for c in CONVENTIONS),
               "R2": all(sum(1 for e in EXPERIMENTS if (rob[c]["R2_cost_focused"][e]["mean_shift"] < 0) == ref_cost[e]) >= 7 for c in CONVENTIONS),
               "R3": all(rob[c]["R3_pc51_materially_changed"]["conclusion_changed"] for c in CONVENTIONS),
               "R4": all(rob[c]["R4_ordering"]["experiments_where_diversified_family_below_default"] >= 6 for c in CONVENTIONS),
               "R5": all((rob[c]["R5_overstatement"]["share_at_most_0.7"] or 0) >= 0.75 for c in CONVENTIONS)}
    out["robustness"] = {"by_convention": rob, "pc51_effect_recomputed_on_these_trials": {"tests": len(pc51), "significant": sum(1 for x in pc51 if x["significant"]), "results": pc51},
                         "verdict": {k: ("ROBUST" if v else "CONVENTION-SENSITIVE") for k, v in verdict.items()},
                         "rules": "R1 >= 50 of 64 supported under every convention; R2 same sign pattern as the reference in >= 7 of 8 cost cells; R3 'materially changed' under all four; R4 >= 6 of 7 experiments under every convention; R5 share of cells with ratio <= 0.7 at least 0.75 under every convention"}
    allchecks = {k: all(E[e]["policies"][p]["checks"][k] for e, p in cells if E[e]["policies"][p]["checks"][k] is not None) for k in ("books_reconciled", "production_intent_reconciled", "flows_reconciled",
                                                                                                                                   "reference_equals_production", "invariant_bases_identical", "decisions_unchanged")}
    out["integrity"] = {"runs": len(cells) * len(seeds), "control_runs": sum(E[e]["policies"][p]["control_runs"] for e, p in cells), "all_checks_passed": allchecks}
    pathlib.Path(a.out).write_text(json.dumps(out, indent=1, sort_keys=True), encoding="utf-8")
    print("written", a.out, allchecks)


if __name__ == "__main__":
    main()
