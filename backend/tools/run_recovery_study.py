"""PC-52 descriptive study: how often, and how fast, does the v1.2 benchmark network recover? From backend/:
    python tools/run_recovery_study.py --out ../docs/recovery_study_v1.2_seeds10000.json

Uses the FROZEN multi-supplier benchmark v1.2.0 (hash 2208aec9ceb82e3f) unchanged, with a NEW seed set (10000-10029) disjoint from every earlier development, validation and study
set (PC-09 1000s, PC-10 2000s, PC-43 3000s/4000s, PC-48 5000s/6000s, PC-50 7000s/8000s, PC-51 9000-9029). One pre-specified run: nothing is chosen after looking at results and no
earlier result file is read or written. Recovery is the PC-42 recovery (metrics v3) classified by engine/recovery.py; PC-52 adds no recovery threshold.

Scope: the six disrupted experiments (B, C, D, E, F, H; A, G and I have no disruption: nothing to recover from) x eight policies x 30 seeds, AGENT engine only. The legacy engine
has different assumptions and its trials are not paired with the agent engine's, so it is not part of any comparison here.

Pre-specified reporting (fixed before the run)
  * Per experiment and policy: eligible trials, recovered, not recovered (by censoring reason), unmeasurable, both recovery rates, recovered-only duration statistics with their n,
    the recovery-incidence curve, and which condition (service / stock) was binding. Recovery RATES and recovered-only DURATIONS are always reported together.
  * Inference (family 1): for every policy against `shared` in every experiment, the exact McNemar test on 'recovered / not recovered' (paired by seed) is run ONLY when there are
    at least 10 discordant pairs; Holm-Bonferroni across the tests that were run. Durations are compared only where engine/recovery.py marks the comparison valid (recovery
    proportions within 0.10 and at least 10 trials recovered in both arms); otherwise no duration comparison is made. Everything else is DESCRIPTIVE.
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
from supplymind.engine import recovery as R  # noqa: E402

STUDY_SEEDS = [10000 + i for i in range(30)]
EXPERIMENTS = ["B", "C", "D", "E", "F", "H"]
POLICIES = ["shared", "single", "primary_backup", "diversified", "cost", "reliability", "risk_aware", "role"]


def trial(exp, policy, seed):
    net = bm.network(exp["network"])
    nodes, lanes = [NodeSpec.from_dict(n) for n in net["nodes"]], [LaneSpec.from_dict(l) for l in net["lanes"]]
    res = AgentSimulation(nodes, lanes, bm.HORIZON, seed, [Disruption.from_dict(d) for d in exp["disruptions"]], {"engine": "agent", **bm.POLICIES[policy]}).run()
    m = res["metrics"]
    eps = m["resilience"].get("episodes") or []
    return {"seed": seed, "recovery": m["recovery"], "fill_rate": m["fill_rate"], "resilience_index": m["resilience"].get("index"),
            "service_only_days": [(e["service_quiet_day"] - e["end"]) if e.get("service_quiet_day") is not None else None for e in eps]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--trials", type=int, default=30)
    ap.add_argument("--seed-start", type=int, default=10000, help="only for pipeline smoke tests on throw-away seeds; the study itself uses 10000-10029")
    a = ap.parse_args()
    seeds = [a.seed_start + i for i in range(a.trials)] if a.seed_start != 10000 else STUDY_SEEDS[:a.trials]
    exps = {e["id"]: e for e in bm.EXPERIMENTS if e["id"] in EXPERIMENTS}
    out = {"study": "PC-52 recovery reporting on the frozen benchmark v1.2.0", "benchmark": {"id": bm.MS_ID, "version": bm.MS_VERSION, "definition_hash": bm.definition_hash()},
           "seeds": seeds, "engine": "agent", "experiments": {}}
    t0 = time.time()
    for eid, exp in exps.items():
        out["experiments"][eid] = {"name": exp["name"], "disruptions": exp["disruptions"], "policies": {}}
        runs = {}
        for p in POLICIES:
            rows = [trial(exp, p, s) for s in seeds]
            runs[p] = rows
            reports = [r["recovery"] for r in rows]
            agg = R.aggregate(reports)
            svc = [r["service_only_days"][0] for r in rows]
            out["experiments"][eid]["policies"][p] = {
                "aggregate": agg, "trials": [{"seed": r["seed"], "outcome": r["recovery"]["outcome"], "episodes": r["recovery"]["episodes"], "fill_rate": r["fill_rate"],
                                              "resilience_index": r["resilience_index"], "service_only_days": r["service_only_days"]} for r in rows],
                "service_condition_alone_met": {"trials": sum(1 for x in svc if x is not None), "of": len(svc),
                                                "note": "PC-42's service-only quiet day (service settled for 5 days): shows whether the service or the stock condition kept a trial from recovering"}}
            print(f"{eid} {p}: done ({time.time() - t0:.0f} s)", flush=True)
        out["experiments"][eid]["comparisons_vs_shared"] = {p: R.compare([r["recovery"] for r in runs["shared"]], [r["recovery"] for r in runs[p]]) for p in POLICIES if p != "shared"}
    # ---- family 1: exact McNemar vs shared, only where >= 10 discordant pairs; Holm across the tests that were run -----------------------
    fam = []
    for eid, e in out["experiments"].items():
        for p, comps in e["comparisons_vs_shared"].items():
            for c in comps:
                if c["exact_mcnemar_p"] is not None:
                    fam.append({"experiment": eid, "policy": p, "episode": c["index"], "only_shared_recovered": c["only_first_recovered"], "only_policy_recovered": c["only_second_recovered"],
                                "both_recovered": c["both_recovered"], "neither_recovered": c["neither_recovered"], "p": c["exact_mcnemar_p"]})
    adj = mcstats.holm_adjust([x["p"] for x in fam])
    for x, h in zip(fam, adj):
        x["holm_p"], x["significant"] = h, (None if h is None else bool(h < 0.05))
    total = sum(len(c) for e in out["experiments"].values() for c in e["comparisons_vs_shared"].values())
    out["family1_recovery_proportion_vs_shared"] = {"method": "exact McNemar (two-sided binomial) on paired recovered/not-recovered, Holm-Bonferroni across the tests run", "alpha": 0.05,
                                                    "comparisons_total": total, "tests_run": len(fam), "tests_not_run_for_lack_of_discordant_pairs": total - len(fam),
                                                    "significant": sum(1 for x in fam if x["significant"]), "results": fam}
    pathlib.Path(a.out).write_text(json.dumps(out, indent=1, sort_keys=True), encoding="utf-8")
    print("written", a.out)


if __name__ == "__main__":
    main()
