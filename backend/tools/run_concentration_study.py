"""PC-51 descriptive study: does supplier concentration change under rejection? From backend/:  python tools/run_concentration_study.py --out ../docs/concentration_study_v1.2_seeds9000.json

Uses the FROZEN multi-supplier benchmark v1.2.0 (hash 2208aec9ceb82e3f) unchanged, with a NEW seed set (9000-9029) that is disjoint from every development and validation
set used so far (PC-09 1000s, PC-10 2000s, PC-43 3000s/4000s, PC-48 5000s/6000s, PC-50 7000s/8000s). It is a single, pre-specified run: no seed or definition is chosen after
looking at results, and nothing in docs/ms_benchmark_*_v1.2.0.json is read or written. The metrics are those of engine/concentration.py (supplier tier, buyer-weighted).

Pre-specified analyses (fixed before the run):
  family 1 (Holm over all policy x experiment cells): paired t-test of H0 'accepted HHI - requested HHI = 0' within each trial (concentration shift under rejection).
  family 2 (Holm over all policy x disrupted-experiment cells): paired t-test of 'pooled accepted HHI in days 30-59 - in days 0-29' (the first disruption window vs the window
            before it) and of 'rejection rate answered in days 30-59 - days 0-29'.
Everything else (means per window, top-1/top-2 shares, active suppliers, rejected units, policy differences) is DESCRIPTIVE and carries no significance claim.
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

STUDY_SEEDS = [9000 + i for i in range(30)]
EXPERIMENTS = ["A", "B", "C", "D", "E", "F", "H", "I"]       # G repeats A's trials; its advertised-trust arms are out of scope here
DISRUPTED = ["B", "C", "D", "E", "F", "H"]
POLICIES = ["shared", "single", "primary_backup", "diversified", "cost", "reliability", "risk_aware", "role"]
SCALARS = ["conc_hhi_requested", "conc_hhi_accepted", "conc_hhi_received", "conc_shift_hhi", "conc_top1_accepted", "conc_top2_accepted", "conc_active_accepted", "rejection_rate", "unserved_rate"]


def trial(exp, policy, seed):
    net = bm.network(exp["network"])
    nodes, lanes = [NodeSpec.from_dict(n) for n in net["nodes"]], [LaneSpec.from_dict(l) for l in net["lanes"]]
    res = AgentSimulation(nodes, lanes, bm.HORIZON, seed, [Disruption.from_dict(d) for d in exp["disruptions"]], {"engine": "agent", **bm.POLICIES[policy]}).run()
    m = res["metrics"]
    t = m["sourcing"]["concentration"]["tiers"]["supplier"]
    s = t["system"]
    out = {"conc_hhi_requested": s["requested"]["buyer_weighted"]["hhi"], "conc_hhi_accepted": s["accepted"]["buyer_weighted"]["hhi"],
           "conc_hhi_received": s["received"]["buyer_weighted"]["hhi"], "conc_shift_hhi": s["shift"]["buyer_weighted_hhi"],
           "conc_top1_accepted": s["accepted"]["buyer_weighted"]["top1"], "conc_top2_accepted": s["accepted"]["buyer_weighted"]["top2"],
           "conc_active_accepted": s["accepted"]["buyer_weighted"]["active"], "rejection_rate": s["exposure"]["rejection_rate"],
           "unserved_rate": s["exposure"]["unserved_rate"], "pooled_hhi_accepted": s["accepted"]["pooled"]["hhi"], "rejected_units": s["exposure"]["rejected"],
           "fill_rate": m["fill_rate"], "flows_reconciled": m["sourcing"]["flows"]["reconciled"]}
    for i, w in enumerate(t["windows"]):
        out[f"w{i}_accepted_hhi"] = w["accepted"]["hhi"]
        out[f"w{i}_requested_hhi"] = w["requested"]["hhi"]
        out[f"w{i}_shift_hhi"] = w["shift_hhi"]
        out[f"w{i}_rejection_rate"] = w["rejection_rate_answered"]
        out[f"w{i}_active_accepted"] = w["accepted"]["active"]
    return out


def mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--trials", type=int, default=30)
    ap.add_argument("--seed-start", type=int, default=9000, help="only for pipeline smoke tests on throw-away seeds; the study itself uses 9000-9029")
    a = ap.parse_args()
    seeds = [a.seed_start + i for i in range(a.trials)] if a.seed_start != 9000 else STUDY_SEEDS[:a.trials]
    exps = {e["id"]: e for e in bm.EXPERIMENTS if e["id"] in EXPERIMENTS}
    out = {"study": "PC-51 concentration under rejection", "benchmark": {"id": bm.MS_ID, "version": bm.MS_VERSION, "definition_hash": bm.definition_hash()},
           "seeds": seeds, "window_days": 30, "experiments": {}}
    t0 = time.time()
    for eid, exp in exps.items():
        out["experiments"][eid] = {"name": exp["name"], "network": exp["network"], "disruptions": exp["disruptions"], "policies": {}}
        for p in POLICIES:
            rows = [trial(exp, p, s) for s in seeds]
            per = {k: [r[k] for r in rows] for k in rows[0]}
            out["experiments"][eid]["policies"][p] = {"per_trial": per, "mean": {k: (None if mean(v) is None else round(mean(v), 4)) for k, v in per.items() if k != "flows_reconciled"},
                                                      "all_reconciled": all(per["flows_reconciled"])}
            print(f"{eid} {p}: done ({time.time() - t0:.0f} s)", flush=True)
    # ---- pre-specified families ------------------------------------------------------------------------------------------------------
    fam1, fam2 = [], []
    for eid, e in out["experiments"].items():
        for p, d in e["policies"].items():
            pt = d["per_trial"]
            t = mcstats.paired_t_test(zip(pt["conc_hhi_requested"], pt["conc_hhi_accepted"]))
            fam1.append({"experiment": eid, "policy": p, "test": "accepted HHI - requested HHI", **t, "ci": mcstats.describe_paired(zip(pt["conc_hhi_requested"], pt["conc_hhi_accepted"]), None)["diff"]["ci"]})
            if eid in DISRUPTED:
                for name, key in (("pooled accepted HHI, days 30-59 minus days 0-29", "w{}_accepted_hhi"), ("rejection rate answered, days 30-59 minus days 0-29", "w{}_rejection_rate")):
                    pairs = list(zip(pt[key.format(0)], pt[key.format(1)]))
                    fam2.append({"experiment": eid, "policy": p, "test": name, **mcstats.paired_t_test(pairs), "ci": mcstats.describe_paired(pairs, None)["diff"]["ci"]})
    for fam in (fam1, fam2):
        adj = mcstats.holm_adjust([x["p"] for x in fam])
        for x, h in zip(fam, adj):
            x["holm_p"], x["significant"] = h, (None if h is None else bool(h < 0.05))
    out["family1_shift_within_trial"] = {"method": "Holm-Bonferroni on two-sided paired t-tests", "alpha": 0.05, "tests": len(fam1), "significant": sum(1 for x in fam1 if x["significant"]), "results": fam1}
    out["family2_first_disruption_window_vs_before"] = {"method": "Holm-Bonferroni on two-sided paired t-tests", "alpha": 0.05, "tests": len(fam2), "significant": sum(1 for x in fam2 if x["significant"]), "results": fam2}
    pathlib.Path(a.out).write_text(json.dumps(out, indent=1, sort_keys=True), encoding="utf-8")
    print("written", a.out)


if __name__ == "__main__":
    main()
