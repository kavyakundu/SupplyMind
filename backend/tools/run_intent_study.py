"""PC-55 follow-up study: do the PC-51 conclusions change once re-orders are excluded from the allocation that is called the buyer's intent? From backend/:
    python tools/run_intent_study.py --out ../docs/intent_study_v1.2_seeds11000.json

Uses the FROZEN multi-supplier benchmark v1.2.0 (hash 2208aec9ceb82e3f) unchanged with a NEW seed set (11000-11029), disjoint from every earlier development, validation and study set
(PC-09 1000s, PC-10 2000s, PC-43 3000s/4000s, PC-48 5000s/6000s, PC-50 7000s/8000s, PC-51 9000-9029, PC-52 10000-10029). One pre-specified run: nothing is chosen after looking at
results; no earlier result file (docs/ms_benchmark_*, concentration_study_*, recovery_study_*) is read or written. The PC-51 study itself is NOT redone or overwritten: this is a
separately identified analysis of the same kind of runs with a new basis (engine/intent.py, engine/concentration.py `intended`).

Scope: experiments A, B, C, D, E, F, H, I (G repeats A) x 8 policies x 30 paired seeds, agent engine, supplier tier, buyer-weighted (cumulative) and pooled over the tier (30-day windows).

Pre-specified analyses (fixed before the run)
  family 1 (Holm over the 64 policy x experiment cells): paired t-test of H0 'accepted HHI - ORIGINAL-INTENT HHI = 0' within trial   (the PC-55 counterpart of PC-51 family 1)
  family 2 (Holm over the 64 cells): paired t-test of H0 'message-based requested HHI - original-intent HHI = 0' within trial       (does counting every order message change what was asked for?)
  DESCRIPTIVE (no significance claim): means per window of intended / requested / accepted pooled HHI for the disrupted experiments; the re-order share of ordered units; rejection rate.
  Does the PC-51 conclusion change? For every cell, PC-51's effect = accepted - requested HHI and PC-55's effect = accepted - intended HHI. A cell is called MATERIALLY CHANGED when the two
  cell means differ by 0.02 HHI or more in absolute value, or have opposite signs, or one is supported after Holm correction and the other is not (family 1 above vs PC-51's family 1 recomputed
  on this study's trials). The PC-51 conclusion is reported as materially changed only if more than a quarter of the 64 cells are materially changed.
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

STUDY_SEEDS = [11000 + i for i in range(30)]
EXPERIMENTS = ["A", "B", "C", "D", "E", "F", "H", "I"]
DISRUPTED = ["B", "C", "D", "E", "F", "H"]
POLICIES = ["shared", "single", "primary_backup", "diversified", "cost", "reliability", "risk_aware", "role"]
MATERIAL = 0.02


def trial(exp, policy, seed):
    net = bm.network(exp["network"])
    nodes, lanes = [NodeSpec.from_dict(n) for n in net["nodes"]], [LaneSpec.from_dict(l) for l in net["lanes"]]
    res = AgentSimulation(nodes, lanes, bm.HORIZON, seed, [Disruption.from_dict(d) for d in exp["disruptions"]], {"engine": "agent", **bm.POLICIES[policy]}).run()
    src = res["metrics"]["sourcing"]
    t = src["concentration"]["tiers"]["supplier"]
    s = t["system"]
    bw = lambda b, f: s[b]["buyer_weighted"][f]
    out = {"hhi_intended": bw("intended", "hhi"), "hhi_requested": bw("requested", "hhi"), "hhi_accepted": bw("accepted", "hhi"), "hhi_received": bw("received", "hhi"),
           "top1_intended": bw("intended", "top1"), "top1_requested": bw("requested", "top1"), "top1_accepted": bw("accepted", "top1"),
           "shift_pc51_accepted_minus_requested": s["shift"]["buyer_weighted_hhi"], "shift_pc55_accepted_minus_intended": s["shift_intended_to_accepted"]["buyer_weighted_hhi"],
           "shift_requested_minus_intended": s["shift_requested_vs_intended"]["buyer_weighted_hhi"], "reorder_share": s["intent"]["reorder_share"],
           "rejection_rate": s["exposure"]["rejection_rate"], "intended_units": s["intent"]["intended_units"], "ordered_units": s["intent"]["ordered_units"],
           "intent_reconciled": src["intent"]["reconciled"], "flows_reconciled": src["flows"]["reconciled"]}
    for i, w in enumerate(t["windows"]):
        for b in ("intended", "requested", "accepted"):
            out[f"w{i}_{b}_hhi"] = w[b]["hhi"]
        out[f"w{i}_intended_total"] = w["intended"]["total"]
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--trials", type=int, default=30)
    ap.add_argument("--seed-start", type=int, default=11000, help="only for pipeline smoke tests on throw-away seeds; the study itself uses 11000-11029")
    a = ap.parse_args()
    seeds = [a.seed_start + i for i in range(a.trials)] if a.seed_start != 11000 else STUDY_SEEDS[:a.trials]
    exps = {e["id"]: e for e in bm.EXPERIMENTS if e["id"] in EXPERIMENTS}
    out = {"study": "PC-55 original procurement intent versus order messages", "benchmark": {"id": bm.MS_ID, "version": bm.MS_VERSION, "definition_hash": bm.definition_hash()},
           "seeds": seeds, "window_days": 30, "material_difference_hhi": MATERIAL, "experiments": {}}
    t0 = time.time()
    for eid, exp in exps.items():
        out["experiments"][eid] = {"name": exp["name"], "network": exp["network"], "disruptions": exp["disruptions"], "policies": {}}
        for p in POLICIES:
            rows = [trial(exp, p, s) for s in seeds]
            per = {k: [r[k] for r in rows] for k in rows[0]}
            mean = lambda xs: (sum(x for x in xs if x is not None) / len([x for x in xs if x is not None])) if any(x is not None for x in xs) else None
            out["experiments"][eid]["policies"][p] = {"per_trial": per, "mean": {k: (None if mean(v) is None else round(mean(v), 4)) for k, v in per.items() if not k.endswith("reconciled")},
                                                      "all_reconciled": all(per["intent_reconciled"]) and all(per["flows_reconciled"])}
            print(f"{eid} {p}: done ({time.time() - t0:.0f} s)", flush=True)
    fam1, fam2 = [], []
    for eid, e in out["experiments"].items():
        for p, d in e["policies"].items():
            pt = d["per_trial"]
            for fam, (a_, b_), name in ((fam1, ("hhi_intended", "hhi_accepted"), "accepted HHI - intended HHI"), (fam2, ("hhi_intended", "hhi_requested"), "requested HHI - intended HHI")):
                pairs = list(zip(pt[a_], pt[b_]))
                fam.append({"experiment": eid, "policy": p, "test": name, **mcstats.paired_t_test(pairs), "ci": mcstats.describe_paired(pairs, None)["diff"]["ci"]})
    pc51 = []
    for eid, e in out["experiments"].items():
        for p, d in e["policies"].items():
            pt = d["per_trial"]
            pc51.append({"experiment": eid, "policy": p, **mcstats.paired_t_test(zip(pt["hhi_requested"], pt["hhi_accepted"]))})
    for fam in (fam1, fam2, pc51):
        adj = mcstats.holm_adjust([x["p"] for x in fam])
        for x, h in zip(fam, adj):
            x["holm_p"], x["significant"] = h, (None if h is None else bool(h < 0.05))
    cells = []
    for x, y, z in zip(fam1, pc51, fam2):
        d = x["mean"] - y["mean"]
        changed = abs(d) >= MATERIAL or (x["mean"] > 0) != (y["mean"] > 0) or bool(x["significant"]) != bool(y["significant"])
        cells.append({"experiment": x["experiment"], "policy": x["policy"], "pc51_effect_accepted_minus_requested": round(y["mean"], 4), "pc55_effect_accepted_minus_intended": round(x["mean"], 4),
                      "difference": round(d, 4), "pc51_supported": y["significant"], "pc55_supported": x["significant"], "materially_changed": changed})
    mk = lambda fam: {"method": "Holm-Bonferroni on two-sided paired t-tests", "alpha": 0.05, "tests": len(fam), "significant": sum(1 for x in fam if x["significant"]), "results": fam}
    out["family1_accepted_minus_intended"] = mk(fam1)
    out["family2_requested_minus_intended"] = mk(fam2)
    out["pc51_effect_recomputed_on_these_trials"] = mk(pc51)
    n_changed = sum(1 for c in cells if c["materially_changed"])
    out["does_the_pc51_conclusion_change"] = {"rule": "a cell is materially changed when |PC-55 effect - PC-51 effect| >= 0.02, or the signs differ, or one is Holm-supported and the other is not; the conclusion is "
                                                      "reported as materially changed only if more than a quarter of the cells are materially changed",
                                              "cells": len(cells), "materially_changed_cells": n_changed, "share": round(n_changed / len(cells), 4), "materially_changed": n_changed > len(cells) / 4, "detail": cells}
    pathlib.Path(a.out).write_text(json.dumps(out, indent=1, sort_keys=True), encoding="utf-8")
    print("written", a.out)


if __name__ == "__main__":
    main()
