"""PC-57 recovery stock-threshold calibration study. From backend/:
    python tools/run_recovery_calibration_study.py --out ../docs/recovery_calibration_study_v1.2_seeds13000.json

PRE-SPECIFIED (fixed in docs/METRICS_METHODOLOGY.md section 15 before any code or run; this docstring repeats the operational parts).

Why a new study: no frozen result file stores a daily stock trajectory (only avg/min inventory and PC-52's recovery summaries), and a series may not be reconstructed from aggregates.
Data: the FROZEN benchmark v1.2.0 (`multi_supplier_benchmark_v1_2`, hash 2208aec9ceb82e3f), agent engine, NEW seeds 13000-13029 (disjoint from every earlier development, validation and
study set and from the throw-away smoke seeds; tests/test_recovery_calibration_study.py), the six disrupted experiments B, C, D, E, F, H x 8 policies x 30 seeds = 1,440 runs, each simulated
ONCE: its daily `inventory`, `demand` and `served` are stored and every candidate threshold is applied to the same stored series (no extra simulation). The first two seeds of every arm are
re-simulated once as a control (96 re-runs, separate from the 1,440) and must reproduce the stored series exactly.
Candidates: T25, T50 (= PC-42), T75, T100 (day depleted when stock < f x own pre-disruption mean) and the diagnostic CR50 (stock < 0.5 x the mean of the SHARED arm of the same experiment and
seed). The five-day requirement and the 0.05 service threshold are PC-42's, unchanged. The evaluation is engine/recovery_calibration.py, a separate implementation of PC-42's rule; at 0.5 it must
equal PC-42's stored recovery_days, service_quiet_day and PC-52's outcome and binding condition on every run (integrity check I6).
Analysis (see section 15.4 / 15.4a): per cell and candidate the recovery counts and proportions (Wilson 95 %), recovered-only durations with n, the incidence curve, service-only / stock-only /
combined proportions, the stock-binding share; per candidate one family of 42 exact McNemar tests (policy versus shared; run only with >= 10 discordant pairs; Holm across the tests run);
the per-comparison status over T25..T100, classified robust / threshold-sensitive / descriptive only; material changes (>= 0.10 in the recovery proportion) between neighbouring thresholds
(sensitive when >= 12 of 48 cells); the bias contrast T50 versus CR50; decision rule (a) and (b) of section 15.5. No candidate is chosen by the number of recoveries.
"""
import argparse
import json
import math
import pathlib
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from supplymind import benchmark_ms12 as bm  # noqa: E402
from supplymind import mcstats  # noqa: E402
from supplymind.engine import AgentSimulation, Disruption, LaneSpec, NodeSpec  # noqa: E402
from supplymind.engine import recovery as R  # noqa: E402
from supplymind.engine import recovery_calibration as C  # noqa: E402

STUDY_SEEDS = [13000 + i for i in range(30)]
EXPERIMENTS = ["B", "C", "D", "E", "F", "H"]
POLICIES = ["shared", "single", "primary_backup", "diversified", "cost", "reliability", "risk_aware", "role"]
CANDIDATES = ["T25", "T50", "T75", "T100", "CR50"]
PRIMARY = ["T25", "T50", "T75", "T100"]
MATERIAL = 0.10
SENSITIVE_CELLS = 12            # a quarter of the 48 cells
RHO_MIN = 0.5
CONTROLS_PER_ARM = 2


def windows_of(exp):
    return [(d["start"], d["duration"]) for d in exp["disruptions"]]


def simulate(exp, policy, seed):
    net = bm.network(exp["network"])
    nodes, lanes = [NodeSpec.from_dict(n) for n in net["nodes"]], [LaneSpec.from_dict(l) for l in net["lanes"]]
    res = AgentSimulation(nodes, lanes, bm.HORIZON, seed, [Disruption.from_dict(d) for d in exp["disruptions"]], {"engine": "agent", **bm.POLICIES[policy]}).run()
    ts = res["timeseries"]
    eps = res["metrics"]["resilience"].get("episodes") or []
    return {"seed": seed, "inventory": [t["inventory"] for t in ts], "demand": [t["demand"] for t in ts], "served": [t["served"] for t in ts],
            "pc42": {"episodes": [{"end": e["end"], "recovery_days": e["recovery_days"], "service_quiet_day": e["service_quiet_day"]} for e in eps],
                     "reference_inventory": (res["metrics"]["resilience"].get("reference") or {}).get("inventory")},
            "pc52": res["metrics"]["recovery"]}


def series_of(t):
    return {"inventory": t["inventory"], "demand": t["demand"], "served": t["served"]}


# =========================================================================================================================================
# Analysis: a pure function of the stored trials (recomputed by tests)
# =========================================================================================================================================
def evaluate_cell(trials, windows, horizon, cand, shared_trials):
    out = []
    for t, s in zip(trials, shared_trials):
        if cand == "CR50":
            sb = C.baselines(series_of(s), C.episodes(windows, horizon)[0]["start"])["stock"] if C.episodes(windows, horizon) else None
            out.append(C.evaluate(series_of(t), horizon, windows, 0.5, stock_reference=sb))
        else:
            out.append(C.evaluate(series_of(t), horizon, windows, C.PRIMARY_FRACTIONS[cand]))
    return out


def spearman(xs, ys):
    def ranks(v):
        order = sorted(range(len(v)), key=lambda i: v[i])
        r = [0.0] * len(v)
        i = 0
        while i < len(order):
            j = i
            while j + 1 < len(order) and v[order[j + 1]] == v[order[i]]:
                j += 1
            for k in range(i, j + 1):
                r[order[k]] = (i + j) / 2.0 + 1
            i = j + 1
        return r
    rx, ry = ranks(xs), ranks(ys)
    mx, my = sum(rx) / len(rx), sum(ry) / len(ry)
    sxx = sum((a - mx) ** 2 for a in rx)
    syy = sum((b - my) ** 2 for b in ry)
    if sxx == 0 or syy == 0:
        return None
    return sum((a - mx) * (b - my) for a, b in zip(rx, ry)) / math.sqrt(sxx * syy)


def status_of(row):
    if row is None or row["holm_p"] is None:
        return "not_tested"
    if row["holm_p"] < 0.05:
        return "supported_more" if row["only_policy_recovered"] > row["only_shared_recovered"] else "supported_less"
    return "tested_not_supported"


def classify(statuses):
    if len(set(statuses)) == 1:
        return "descriptive only" if statuses[0] == "not_tested" else "robust"
    return "threshold-sensitive" if any(s.startswith("supported") for s in statuses) else "descriptive only"


def analyze(study):
    """All study statistics from `study["experiments"]` (the stored daily series) alone."""
    H = study["horizon"]
    out = {"cells": {}, "families": {}, "descriptive": {}, "invariants": {}}
    evals = {}                                                                     # (exp, policy, cand) -> list of evaluations
    for eid in study["experiments"]:
        exp = study["experiments"][eid]
        win = [(d["start"], d["duration"]) for d in exp["disruptions"]]
        shared = exp["policies"]["shared"]["trials"]
        for p, d in exp["policies"].items():
            for cand in CANDIDATES:
                evals[(eid, p, cand)] = evaluate_cell(d["trials"], win, H, cand, shared)
    mono = comb = 0
    for key, evs in evals.items():
        eid, p, cand = key
        out["cells"].setdefault(eid, {}).setdefault(p, {})[cand] = {f"episode_{i}": C.cell_summary(evs, i) for i in sorted({e["index"] for r in evs if r.get("applicable") for e in r["episodes"]})}
        for r in evs:                                                              # I2: combined >= max(service, stock)
            for e in (r["episodes"] if r.get("applicable") else []):
                if e["combined_day"] is not None:
                    comb += int((e["service_day"] is None) or (e["stock_day"] is None) or e["combined_day"] < max(e["service_day"], e["stock_day"]))
    for eid in study["experiments"]:                                               # I3: monotone in the fraction (per trial and episode)
        for p in study["experiments"][eid]["policies"]:
            n = len(study["experiments"][eid]["policies"][p]["trials"])
            for i in range(n):
                for lo, hi in zip(PRIMARY, PRIMARY[1:]):
                    for a, b in zip(evals[(eid, p, lo)][i].get("episodes", []), evals[(eid, p, hi)][i].get("episodes", [])):
                        if a["outcome"] == "unmeasurable" or b["outcome"] == "unmeasurable":
                            continue
                        for k in ("stock_day", "combined_day"):
                            if a[k] is None and b[k] is not None:
                                mono += 1
                            elif a[k] is not None and b[k] is not None and b[k] < a[k]:
                                mono += 1
    out["invariants"] = {"combined_before_max_of_service_and_stock": comb, "non_monotone_in_threshold": mono}
    # ---- families: policy versus shared per candidate ------------------------------------------------------------------------------------
    for cand in CANDIDATES:
        fam = []
        for eid in study["experiments"]:
            for p in POLICIES:
                if p == "shared":
                    continue
                only_p = only_s = both = neither = skipped = 0
                pairs = []
                for a, b in zip(evals[(eid, "shared", cand)], evals[(eid, p, cand)]):
                    ea = a["episodes"][0] if a.get("applicable") else None
                    eb = b["episodes"][0] if b.get("applicable") else None
                    if ea is None or eb is None or "unmeasurable" in (ea["outcome"], eb["outcome"]):
                        skipped += 1
                        continue
                    ra, rb = ea["outcome"] == "recovered", eb["outcome"] == "recovered"
                    pairs.append((int(ra), int(rb)))
                    both += int(ra and rb)
                    only_s += int(ra and not rb)
                    only_p += int(rb and not ra)
                    neither += int(not ra and not rb)
                disc = only_s + only_p
                row = {"experiment": eid, "policy": p, "pairs": len(pairs), "skipped_pairs": skipped, "both_recovered": both, "only_shared_recovered": only_s,
                       "only_policy_recovered": only_p, "neither_recovered": neither, "discordant": disc,
                       "p": round(R._exact_mcnemar_p(only_s, only_p), 6) if disc >= R.MIN_FOR_INFERENCE else None,
                       "paired_difference_policy_minus_shared": mcstats.describe_paired(pairs, True)["diff"] if pairs else None}
                fam.append(row)
        adj = mcstats.holm_adjust([x["p"] for x in fam])
        for x, h in zip(fam, adj):
            x["holm_p"] = h
            x["status"] = status_of(x)
        out["families"][cand] = {"comparisons": len(fam), "tests_run": sum(1 for x in fam if x["p"] is not None), "supported": sum(1 for x in fam if x["status"].startswith("supported")), "rows": fam}
    # ---- classification across T25..T100, material change, bias contrast -----------------------------------------------------------------
    cls = []
    for idx in range(42):
        rows = [out["families"][c]["rows"][idx] for c in PRIMARY]
        sts = [x["status"] for x in rows]
        cls.append({"experiment": rows[0]["experiment"], "policy": rows[0]["policy"], "statuses": dict(zip(PRIMARY, sts)), "classification": classify(sts),
                    "status_CR50": out["families"]["CR50"]["rows"][idx]["status"]})
    out["classification"] = {"rows": cls, "counts": {k: sum(1 for x in cls if x["classification"] == k) for k in ("robust", "threshold-sensitive", "descriptive only")},
                             "supported_at_T50_not_same_at_CR50": [{"experiment": x["experiment"], "policy": x["policy"], "T50": x["statuses"]["T50"], "CR50": x["status_CR50"]}
                                                                    for x in cls if x["statuses"]["T50"].startswith("supported") and x["statuses"]["T50"] != x["status_CR50"]]}
    steps = {}
    for lo, hi in zip(PRIMARY, PRIMARY[1:]):
        n = 0
        for eid in study["experiments"]:
            for p in POLICIES:
                a, b = out["cells"][eid][p][lo]["episode_0"]["recovery_rate_of_measurable"], out["cells"][eid][p][hi]["episode_0"]["recovery_rate_of_measurable"]
                n += int(a is not None and b is not None and round(abs(a - b), 12) >= MATERIAL)
        steps[f"{lo}->{hi}"] = {"cells_changed_by_at_least_0.10": n, "of": 48, "threshold_sensitive": n >= SENSITIVE_CELLS}
    out["material_change_between_thresholds"] = steps
    # ---- descriptive: baselines, state at the end of the episode, binding share, rule (b) --------------------------------------------------
    rule_b = {}
    for eid in study["experiments"]:
        exp = study["experiments"][eid]
        win = [(d["start"], d["duration"]) for d in exp["disruptions"]]
        base, bind, rows = [], [], {}
        for p in POLICIES:
            tr = exp["policies"][p]["trials"]
            sb = [C.baselines(series_of(t), C.episodes(win, H)[0]["start"])["stock"] for t in tr]
            meanb = sum(x for x in sb if x is not None) / max(1, sum(1 for x in sb if x is not None))
            st = [C.stock_state(series_of(t), H, win, 0.5)[0] for t in tr]
            sh = [s["stock_share_at_end"] for s in st if s["stock_share_at_end"] is not None]
            un = [s["units_to_rebuild"] for s in st if s["units_to_rebuild"] is not None]
            early = [sum(t["inventory"][10:20]) / 10 for t in tr]
            late = [sum(t["inventory"][20:30]) / 10 for t in tr]
            bsh = out["cells"][eid][p]["T50"]["episode_0"]["stock_binding_share_of_measurable"]
            rows[p] = {"mean_stock_baseline": round(meanb, 2), "mean_stock_share_at_episode_end": round(sum(sh) / len(sh), 4) if sh else None,
                       "mean_units_to_rebuild_at_T50": round(sum(un) / len(un), 2) if un else None, "mean_stock_days_20_29_over_10_19": round(sum(late) / sum(early), 4) if sum(early) else None,
                       "stock_binding_share_T50": bsh}
            base.append(meanb)
            bind.append(bsh)
        ok = all(x is not None for x in bind)
        rho = spearman(base, bind) if ok else None
        rule_b[eid] = {"spearman_baseline_vs_binding_share": None if rho is None else round(rho, 4), "rises_with_baseline": rho is not None and rho >= RHO_MIN, "policies": rows}
    out["descriptive"] = {"by_experiment": rule_b}
    a_met = len(out["classification"]["supported_at_T50_not_same_at_CR50"]) > 0
    b_met = sum(1 for v in rule_b.values() if v["rises_with_baseline"])
    out["decision_rule"] = {"a_a_T50_supported_conclusion_differs_at_CR50": a_met, "b_experiments_where_binding_share_rises_with_baseline_stock": b_met, "b_required": 4,
                            "measurement_bias_supported": bool(a_met and b_met >= 4),
                            "outcome": "retain the 50 % default; document" if not (a_met and b_met >= 4) else "write a versioned proposal (not adopted automatically)"}
    return out


# =========================================================================================================================================
def integrity(study):
    """I6 (cross-check of the separate implementation against PC-42 / PC-52 at 0.5) and the control re-runs."""
    H = study["horizon"]
    chk = {"runs": 0, "service_day_equals_pc42": 0, "combined_equals_pc42": 0, "outcome_equals_pc52": 0, "binding_equals_pc52": 0, "reference_equals_pc42": 0, "mismatches": []}
    for eid, exp in study["experiments"].items():
        win = [(d["start"], d["duration"]) for d in exp["disruptions"]]
        for p, d in exp["policies"].items():
            for t in d["trials"]:
                chk["runs"] += 1
                ev = C.evaluate(series_of(t), H, win, 0.5)
                rep = C.to_report(ev)
                pc42 = t["pc42"]["episodes"]
                ok_s = all(((e["service_day"] is None) == (q["service_quiet_day"] is None)) and (q["service_quiet_day"] is None or e["service_day"] == q["service_quiet_day"] - q["end"]) for e, q in zip(ev["episodes"], pc42))
                ok_c = all(e["recovery_days"] == q["recovery_days"] for e, q in zip(ev["episodes"], pc42))
                ok_o = rep["outcome"] == t["pc52"]["outcome"] and [(x["outcome"], x["recovery_days"], x["censoring"]) for x in rep["episodes"]] == [(x["outcome"], x["recovery_days"], x["censoring"]) for x in t["pc52"]["episodes"]]
                ok_b = [x["binding_condition"] for x in rep["episodes"]] == [x["binding_condition"] for x in t["pc52"]["episodes"]]
                ref = t["pc42"]["reference_inventory"]
                ok_r = (ref is None and ev["stock_reference"] is None) or (ref is not None and ev["stock_reference"] is not None and abs(round(ev["stock_reference"], 2) - ref) < 1e-9)
                chk["service_day_equals_pc42"] += int(ok_s)
                chk["combined_equals_pc42"] += int(ok_c)
                chk["outcome_equals_pc52"] += int(ok_o)
                chk["binding_equals_pc52"] += int(ok_b)
                chk["reference_equals_pc42"] += int(ok_r)
                if not (ok_s and ok_c and ok_o and ok_b and ok_r):
                    chk["mismatches"].append({"experiment": eid, "policy": p, "seed": t["seed"], "service": ok_s, "combined": ok_c, "outcome": ok_o, "binding": ok_b, "reference": ok_r})
    chk["all_equal"] = all(chk[k] == chk["runs"] for k in ("service_day_equals_pc42", "combined_equals_pc42", "outcome_equals_pc52", "binding_equals_pc52", "reference_equals_pc42"))
    return chk


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--trials", type=int, default=30)
    ap.add_argument("--seed-start", type=int, default=13000, help="only for pipeline smoke tests on throw-away seeds; the study itself uses 13000-13029")
    a = ap.parse_args()
    seeds = [a.seed_start + i for i in range(a.trials)] if a.seed_start != 13000 else STUDY_SEEDS[:a.trials]
    exps = {e["id"]: e for e in bm.EXPERIMENTS if e["id"] in EXPERIMENTS}
    study = {"study": "PC-57 recovery stock-threshold calibration on the frozen benchmark v1.2.0", "benchmark": {"id": bm.MS_ID, "version": bm.MS_VERSION, "definition_hash": bm.definition_hash()},
             "seeds": seeds, "engine": "agent", "horizon": bm.HORIZON, "candidates": {k: v for k, v in C.PRIMARY_FRACTIONS.items()} | {"CR50": "0.5 x the stock baseline of the shared arm (same experiment, same seed)"},
             "experiments": {}}
    controls = {"runs": 0, "identical": 0, "mismatches": []}
    t0 = time.time()
    for eid, exp in exps.items():
        study["experiments"][eid] = {"name": exp["name"], "disruptions": exp["disruptions"], "policies": {}}
        for p in POLICIES:
            rows = [simulate(exp, p, s) for s in seeds]
            for s in seeds[:CONTROLS_PER_ARM]:
                again = simulate(exp, p, s)
                first = next(r for r in rows if r["seed"] == s)
                controls["runs"] += 1
                same = all(again[k] == first[k] for k in ("inventory", "demand", "served"))
                controls["identical"] += int(same)
                if not same:
                    controls["mismatches"].append({"experiment": eid, "policy": p, "seed": s})
            study["experiments"][eid]["policies"][p] = {"trials": rows}
            print(f"{eid} {p}: done ({time.time() - t0:.0f} s)", flush=True)
    study["analysis"] = analyze(study)
    study["integrity"] = {"runs": sum(len(d["trials"]) for e in study["experiments"].values() for d in e["policies"].values()), "controls": controls, "pc42_cross_check": integrity(study)}
    pathlib.Path(a.out).write_text(json.dumps(study, separators=(",", ":"), sort_keys=True), encoding="utf-8")
    print("written", a.out)


if __name__ == "__main__":
    main()
