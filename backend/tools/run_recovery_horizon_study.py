"""PC-58 longer recovery observation horizon. From backend/:
    python tools/run_recovery_horizon_study.py --out ../docs/recovery_horizon_study_v1.2_seeds14000.json

PRE-SPECIFIED (fixed in docs/METRICS_METHODOLOGY.md section 16 before any code or run; this docstring repeats the operational parts).

Question: how do recovery outcomes change when the SAME benchmark scenarios are observed for longer? Only the observation horizon changes: PC-42 v3 (service within 0.05, stock >= 50 % of the
pre-disruption mean, five consecutive settled days) and PC-52's classifications are used exactly as they are, through the production functions `compute_resilience` and `recovery.report`
(engine/recovery_horizon.py gives them the first c days of a stored daily series and the horizon c).
Data: the FROZEN benchmark v1.2.0 (`multi_supplier_benchmark_v1_2`, hash 2208aec9ceb82e3f) with its policies and disruption definitions unchanged, agent engine, NEW seeds 14000-14029 (disjoint from
every earlier development, validation and study set and from the throw-away smoke seeds; tests/test_recovery_horizon_study.py), the six disrupted experiments B, C, D, E, F, H x 8 policies x 30 seeds =
1,440 runs, each simulated ONCE with horizon 240; the daily inventory, demand and served of all 240 days are stored and the cutoffs 120 (original), 150, 180 and 240 are derived from the same
trajectory. 240 is the longest horizon and is not extended whatever the result. Controls (separate from the 1,440): the first 2 seeds of each of the 48 arms (96 pairs) are re-simulated at
horizon 240 (determinism) and at horizon 120; the 120-day run must equal the first 120 days of the 240-day run and its own stored recovery report must equal the one derived at cutoff 120.
Analysis (section 16.3): per cutoff, experiment and policy the PC-52 aggregate (eligible, recovered, censored, unmeasurable, both rates, recovered-only durations with n, incidence at 0/5/10/20/30
days, censoring reasons, service / stock binding); the trials recovered within 120, in (120,150], (150,180], (180,240] and still unrecovered at 240; a description of the trials unrecovered at 240;
per cutoff one family of 42 exact McNemar tests (policy versus shared, run only with >= 10 discordant pairs, Holm within the cutoff) through PC-52's `recovery.compare`; the classification of each
comparison across the four cutoffs (robust to the cutoff / cutoff-sensitive / descriptive only); cells whose recovery proportion rises by >= 0.10 between 120 and 240. No policy is said to recover
faster from recovered-only durations.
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
from supplymind.engine import recovery_calibration as CAL  # noqa: E402
from supplymind.engine import recovery_horizon as RH  # noqa: E402

STUDY_SEEDS = [14000 + i for i in range(30)]
EXPERIMENTS = ["B", "C", "D", "E", "F", "H"]
POLICIES = ["shared", "single", "primary_backup", "diversified", "cost", "reliability", "risk_aware", "role"]
CUTOFFS = list(RH.CUTOFFS)
LONG = CUTOFFS[-1]
MATERIAL = 0.10
CONTROLS_PER_ARM = 2


def simulate(exp, policy, seed, horizon):
    net = bm.network(exp["network"])
    nodes, lanes = [NodeSpec.from_dict(n) for n in net["nodes"]], [LaneSpec.from_dict(l) for l in net["lanes"]]
    res = AgentSimulation(nodes, lanes, horizon, seed, [Disruption.from_dict(d) for d in exp["disruptions"]], {"engine": "agent", **bm.POLICIES[policy]}).run()
    ts = res["timeseries"]
    return {"inventory": [t["inventory"] for t in ts], "demand": [t["demand"] for t in ts], "served": [t["served"] for t in ts]}, res["metrics"]["recovery"]


def status_of(row):
    if row["holm_p"] is None:
        return "not_tested"
    if row["holm_p"] < 0.05:
        return "supported_more" if row["only_policy_recovered"] > row["only_shared_recovered"] else "supported_less"
    return "tested_not_supported"


def classify(statuses):
    if len(set(statuses)) == 1:
        return "descriptive only" if statuses[0] == "not_tested" else "robust to the cutoff"
    return "cutoff-sensitive" if any(s.startswith("supported") for s in statuses) else "descriptive only"


def brief(report):
    e = report["episodes"][0]
    return {"outcome": e["outcome"], "recovery_days": e["recovery_days"], "censoring": e["censoring"], "binding": e["binding_condition"]}


def analyze(study):
    """All study statistics from `study["experiments"]` (the stored daily series) alone, through the production PC-42 / PC-52 path."""
    out = {"cells": {}, "families": {}, "totals": {}, "trial_outcomes": {}}
    reports = {}                                                                   # (exp, policy) -> list over trials of {cutoff: PC-52 report}
    problems = 0
    for eid, exp in study["experiments"].items():
        win = [(d["start"], d["duration"]) for d in exp["disruptions"]]
        for p, d in exp["policies"].items():
            per = [RH.reports_by_cutoff(t, exp["disruptions"], CUTOFFS) for t in d["trials"]]
            reports[(eid, p)] = per
            problems += sum(len(RH.check_consistency(t)) for t in per)
            cell = {"by_cutoff": {}, "intervals": RH.interval_counts(per)}
            for c in CUTOFFS:
                agg = R.aggregate([t[c] for t in per])["episodes"][0]
                agg = {k: v for k, v in agg.items() if k not in ("note", "start", "end", "index", "schedule_consistent")}
                agg["wilson_95_of_measurable"] = None if not agg["measurable_trials"] else [round(x, 4) for x in CAL.wilson(agg["recovered"], agg["measurable_trials"])]
                cell["by_cutoff"][str(c)] = agg
            late = {"service_unmet": 0, "service_met_stock_below_half": 0, "service_met_stock_at_or_above_half": 0}
            ratios = []
            for t, tr in zip(per, d["trials"]):
                e = t[LONG]["episodes"][0]
                if e["outcome"] == "not_recovered":
                    ls = RH.late_state(tr, win, LONG)
                    late[ls["category"]] += 1
                    ratios.append(ls["stock_ratio"])
            cell["unrecovered_at_longest"] = {"count": sum(late.values()), **late, "mean_stock_ratio_last_30_days": round(sum(ratios) / len(ratios), 4) if ratios else None}
            out["cells"].setdefault(eid, {})[p] = cell
            out["trial_outcomes"].setdefault(eid, {})[p] = [{str(c): brief(t[c]) for c in CUTOFFS} for t in per]
    out["consistency_problems"] = problems
    # ---- family per cutoff: policy versus shared through PC-52's compare -------------------------------------------------------------------
    for c in CUTOFFS:
        fam = []
        for eid in study["experiments"]:
            sh = [t[c] for t in reports[(eid, "shared")]]
            for p in POLICIES:
                if p == "shared":
                    continue
                cmp_ = R.compare(sh, [t[c] for t in reports[(eid, p)]])[0]
                fam.append({"experiment": eid, "policy": p, "pairs": cmp_["pairs"], "skipped_pairs": cmp_["pairs_with_an_unmeasurable_or_missing_episode"], "both_recovered": cmp_["both_recovered"],
                            "only_shared_recovered": cmp_["only_first_recovered"], "only_policy_recovered": cmp_["only_second_recovered"], "neither_recovered": cmp_["neither_recovered"],
                            "rate_gap_abs": cmp_["rate_gap_abs"], "duration_comparison_valid": cmp_["duration_comparison_valid"], "p": cmp_["exact_mcnemar_p"]})
        adj = mcstats.holm_adjust([x["p"] for x in fam])
        for x, h in zip(fam, adj):
            x["holm_p"] = h
            x["status"] = status_of(x)
        out["families"][str(c)] = {"comparisons": len(fam), "tests_run": sum(1 for x in fam if x["p"] is not None), "supported": sum(1 for x in fam if x["status"].startswith("supported")), "rows": fam}
    cls = []
    for i in range(42):
        rows = [out["families"][str(c)]["rows"][i] for c in CUTOFFS]
        sts = [x["status"] for x in rows]
        cls.append({"experiment": rows[0]["experiment"], "policy": rows[0]["policy"], "statuses": {str(c): s for c, s in zip(CUTOFFS, sts)}, "classification": classify(sts)})
    out["classification"] = {"rows": cls, "counts": {k: sum(1 for x in cls if x["classification"] == k) for k in ("robust to the cutoff", "cutoff-sensitive", "descriptive only")}}
    # ---- totals over the whole study and per policy ---------------------------------------------------------------------------------------
    pol = {}
    for p in POLICIES:
        iv = [out["cells"][e][p]["intervals"] for e in study["experiments"]]
        pol[p] = {"recovered_by_interval": [sum(x["recovered_by_interval"][k] for x in iv) for k in range(len(CUTOFFS))], "still_unrecovered_at_longest": sum(x["still_unrecovered_at_last_cutoff"] for x in iv),
                  "unmeasurable": sum(x["unmeasurable"] for x in iv), "trials": sum(x["trials"] for x in iv)}
    out["totals"] = {"by_policy": pol, "recovered_by_interval": [sum(v["recovered_by_interval"][k] for v in pol.values()) for k in range(len(CUTOFFS))],
                     "still_unrecovered_at_longest": sum(v["still_unrecovered_at_longest"] for v in pol.values()), "unmeasurable": sum(v["unmeasurable"] for v in pol.values()),
                     "trials": sum(v["trials"] for v in pol.values())}
    rise = 0
    rows = []
    for eid in study["experiments"]:
        for p in POLICIES:
            a, b = out["cells"][eid][p]["by_cutoff"]["120"]["recovery_rate_of_measurable"], out["cells"][eid][p]["by_cutoff"][str(LONG)]["recovery_rate_of_measurable"]
            hit = a is not None and b is not None and round(b - a, 12) >= MATERIAL
            rise += int(hit)
            rows.append({"experiment": eid, "policy": p, "rate_120": a, "rate_240": b, "rise_at_least_0.10": hit})
    out["recovery_beyond_original_window"] = {"cells_with_rise_at_least_0.10": rise, "of": len(rows), "rows": rows}
    return out


def integrity(study):
    """Production path (PC-42 + PC-52 on the prefix) against the separate PC-57 instrument at every cutoff of every trial; trial-level monotone-cutoff consistency."""
    chk = {"trials": 0, "comparisons": 0, "equal": 0, "mismatches": []}
    for eid, exp in study["experiments"].items():
        win = [(d["start"], d["duration"]) for d in exp["disruptions"]]
        for p, d in exp["policies"].items():
            for t in d["trials"]:
                chk["trials"] += 1
                for c in CUTOFFS:
                    prod = brief(RH.report_at(t, exp["disruptions"], c))
                    mine = CAL.to_report(CAL.evaluate({k: v[:c] for k, v in t.items() if k in ("inventory", "demand", "served")}, c, win, 0.5))
                    e = mine["episodes"][0]
                    ok = prod == {"outcome": e["outcome"], "recovery_days": e["recovery_days"], "censoring": e["censoring"], "binding": e["binding_condition"]}
                    chk["comparisons"] += 1
                    chk["equal"] += int(ok)
                    if not ok:
                        chk["mismatches"].append({"experiment": eid, "policy": p, "seed": t["seed"], "cutoff": c})
    chk["all_equal"] = chk["equal"] == chk["comparisons"]
    return chk


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--trials", type=int, default=30)
    ap.add_argument("--seed-start", type=int, default=14000, help="only for pipeline smoke tests on throw-away seeds; the study itself uses 14000-14029")
    a = ap.parse_args()
    seeds = [a.seed_start + i for i in range(a.trials)] if a.seed_start != 14000 else STUDY_SEEDS[:a.trials]
    exps = {e["id"]: e for e in bm.EXPERIMENTS if e["id"] in EXPERIMENTS}
    study = {"study": "PC-58 longer recovery observation horizon on the frozen benchmark v1.2.0", "benchmark": {"id": bm.MS_ID, "version": bm.MS_VERSION, "definition_hash": bm.definition_hash(), "original_horizon": bm.HORIZON},
             "seeds": seeds, "engine": "agent", "horizon": LONG, "cutoffs": CUTOFFS, "experiments": {}}
    controls = {"pairs": 0, "determinism_identical": 0, "prefix_identical": 0, "derived_120_equals_own_120_report": 0, "mismatches": []}
    t0 = time.time()
    for eid, exp in exps.items():
        study["experiments"][eid] = {"name": exp["name"], "disruptions": exp["disruptions"], "policies": {}}
        for p in POLICIES:
            rows = []
            for s in seeds:
                series, _ = simulate(exp, p, s, LONG)
                rows.append({"seed": s, **series})
            for s in seeds[:CONTROLS_PER_ARM]:
                first = next(r for r in rows if r["seed"] == s)
                again, _ = simulate(exp, p, s, LONG)
                short, own = simulate(exp, p, s, CUTOFFS[0])
                controls["pairs"] += 1
                det = all(again[k] == first[k] for k in again)
                pre = all(short[k] == first[k][:CUTOFFS[0]] for k in short)
                rep = RH.report_at(first, exp["disruptions"], CUTOFFS[0]) == own
                controls["determinism_identical"] += int(det)
                controls["prefix_identical"] += int(pre)
                controls["derived_120_equals_own_120_report"] += int(rep)
                if not (det and pre and rep):
                    controls["mismatches"].append({"experiment": eid, "policy": p, "seed": s, "determinism": det, "prefix": pre, "report": rep})
            study["experiments"][eid]["policies"][p] = {"trials": rows}
            print(f"{eid} {p}: done ({time.time() - t0:.0f} s)", flush=True)
    study["analysis"] = analyze(study)
    study["integrity"] = {"runs": sum(len(d["trials"]) for e in study["experiments"].values() for d in e["policies"].values()), "controls": controls, "production_vs_instrument": integrity(study)}
    pathlib.Path(a.out).write_text(json.dumps(study, separators=(",", ":"), sort_keys=True), encoding="utf-8")
    print("written", a.out)


if __name__ == "__main__":
    main()
