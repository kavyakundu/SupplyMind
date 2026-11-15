"""PC-12 Stage A: validation of the EXISTING supplier-learning rule (v1) against advertised comparators. From backend/:
    python tools/run_learning_validation_study.py --out ../docs/learning_validation_stageA_v1.2_seeds15000.json

PRE-SPECIFIED (frozen in docs/METRICS_METHODOLOGY.md section 17 before any code or run; this docstring repeats the operational parts).

Data: the FROZEN benchmark v1.2.0 (`multi_supplier_benchmark_v1_2`, hash 2208aec9ceb82e3f), agent engine, experiment G (healthy; S4 advertises 0.97 and delivers 0.88), horizon 120, fresh validation
seeds 15000-15029 (30 paired trials; disjoint from every stored seed; tests/test_learning_validation_study.py), policies shared (the default), cost and diversified, six arms per policy:
  O         observed (existing rule v1, unchanged)
  A1        learning = advertised (existing, unchanged; advertised valuation WITH observed gating, capacity hints and risk counters: not a pure static baseline)
  A2        learning = advertised and rerouting = false (secondary diagnostic: advertised with rerouting disabled while observed capacity hints remain)
  O_none    observed learning, learned lead time used in neither scoring nor order sizing
  O_score   observed learning, learned lead used in scoring only
  O_sizing  observed learning, learned lead used in order sizing only      (AgentSimulation(learned_lead=...), an opt-in constructor argument; defaults reproduce the old behaviour)
3 policies x 6 arms x 30 seeds = 540 simulation runs, each once; 36 control re-runs (the first 2 seeds of each of the 18 policy-arm cells) are separate. Read-only diagnostics
(`learning_diagnostics=True`) record every reliability observation per order; they change nothing.
Acceptance (12 non-inferiority tests in three families, observed O against a comparator, same policy and seed; margins delta_service = 0.01, delta_profit = 0.01 x |comparator-arm mean operating
profit|; one-sided paired t test of H0 mu <= -delta; Holm within the family at one-sided alpha 0.025; zero-variance cases decided exactly):
  F1 (gate)       shared x {service, profit} versus A1                       -> Stage A passes iff both are accepted (a statement about the default policy in experiment G only)
  F2 (secondary)  {cost, diversified} x {service, profit} versus A1          -> documented trade-offs, not gates
  F3 (diagnostic) {shared, cost, diversified} x {service, profit} versus A2  -> diagnostic, not gates
Decomposition (descriptive): T = O - A1 = R + S + Z + I per seed (R ranking by learned reliability / acceptance, S learned lead in ranking, Z learned lead in order sizing, I residual: interaction
plus delivery promises); 3 policies x 2 outcomes x 5 estimates = 30 intervals, no tests. If the gate fails the work stops: no rule change, no Stage B.
"""
import argparse
import json
import pathlib
import sys
import time
from collections import Counter

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from supplymind import benchmark_ms12 as bm  # noqa: E402
from supplymind import learning_eval as L  # noqa: E402
from supplymind.engine import AgentSimulation, LaneSpec, NodeSpec  # noqa: E402

STUDY_SEEDS = [15000 + i for i in range(30)]
EXPERIMENT = "G"
POLICIES = ["shared", "cost", "diversified"]
ARMS = {"O": ({}, "both"), "A1": ({"learning": "advertised"}, "both"), "A2": ({"learning": "advertised", "rerouting": False}, "both"),
        "O_none": ({}, "none"), "O_score": ({}, "score"), "O_sizing": ({}, "sizing")}
OUTCOMES = {"service": "fill_rate", "profit": "operating_profit"}
CONTROLS_PER_CELL = 2
FAMILIES = {"F1": {"comparator": "A1", "cells": [("shared", "service"), ("shared", "profit")]},
            "F2": {"comparator": "A1", "cells": [("cost", "service"), ("cost", "profit"), ("diversified", "service"), ("diversified", "profit")]},
            "F3": {"comparator": "A2", "cells": [(p, o) for p in POLICIES for o in ("service", "profit")]}}


def policy_of(policy, arm):
    return {"engine": "agent", **bm.POLICIES[policy], **ARMS[arm][0]}


def simulate(exp, policy, arm, seed):
    net = bm.network(exp["network"])
    nodes, lanes = [NodeSpec.from_dict(n) for n in net["nodes"]], [LaneSpec.from_dict(l) for l in net["lanes"]]
    sim = AgentSimulation(nodes, lanes, bm.HORIZON, seed, [], policy_of(policy, arm), learned_lead=ARMS[arm][1], learning_diagnostics=True)
    m = sim.run()["metrics"]
    ordered = Counter()
    for a in m["agents"].values():
        if a.get("type") == "manufacturer":
            ordered.update(a["sourcing"]["ordered_units"])
    total = sum(ordered.values())
    diag = m["learning_diagnostics"]
    return {"seed": seed, "fill_rate": m["fill_rate"], "operating_profit": m["operating_profit"], "total_demand": m["total_demand"], "total_served": m["total_served"],
            "avg_inventory": m["avg_inventory"], "purchase_value": m["accounting"]["purchases"]["value"], "ordered_units": dict(sorted(ordered.items())),
            "s4_share": round(ordered["S4"] / total, 4) if total else None,
            "diag": {k: diag[k] for k in ("orders_with_an_observation", "orders_with_multiple_observations", "skipped_second_observations", "observations_by_kind", "multiple_sequences")},
            "diag_examples": diag["examples"][:3]}


def mean(xs):
    return sum(xs) / len(xs)


def analyze(study):
    """All study statistics from `study["runs"]` (the stored per-run records) alone."""
    runs = study["runs"]
    n = len(study["seeds"])
    series = {(p, a, o): [t[col] for t in runs[p][a]] for p in POLICIES for a in ARMS for o, col in OUTCOMES.items()}
    out = {"families": {}, "decomposition": {}, "mechanism": {}, "diagnostics": {}, "integrity": {}}
    for fam, spec in FAMILIES.items():
        tests = []
        for p, o in spec["cells"]:
            comp = series[(p, spec["comparator"], o)]
            delta = L.DELTA_SERVICE if o == "service" else L.profit_margin(comp)
            tests.append({"family": fam, "policy": p, "outcome": o, "comparator": spec["comparator"], **L.ni_test(series[(p, "O", o)], comp, delta),
                          "mean_observed": mean(series[(p, "O", o)]), "mean_comparator": mean(comp)})
        out["families"][fam] = {"comparator": spec["comparator"], "tests": L.decide_family(tests)}
    out["gate"] = {"family": "F1", "policy": "shared", "experiment": EXPERIMENT, "passed": all(t["accepted"] for t in out["families"]["F1"]["tests"]),
                   "scope": "the default shared policy in experiment G only"}
    for p in POLICIES:
        for o in OUTCOMES:
            parts = L.decompose({k: series[(p, k, o)] for k in ("O", "A1", "O_none", "O_score", "O_sizing")})
            out["decomposition"][f"{p}/{o}"] = {"components": {k: L.component_summary(v) for k, v in parts.items()}, "identity_max_abs_error": L.identity_error(parts)}
    for p in POLICIES:
        for a in ARMS:
            ts = runs[p][a]
            out["mechanism"][f"{p}/{a}"] = {k: round(mean([t[k] for t in ts]), 4) for k in ("fill_rate", "operating_profit", "s4_share", "avg_inventory", "purchase_value")}
            out["mechanism"][f"{p}/{a}"]["ordered_units"] = round(mean([sum(t["ordered_units"].values()) for t in ts]), 2)
            seqs, kinds = Counter(), Counter()
            for t in ts:
                seqs.update(t["diag"]["multiple_sequences"])
                kinds.update(t["diag"]["observations_by_kind"])
            out["diagnostics"][f"{p}/{a}"] = {"runs": len(ts), "orders_with_an_observation": sum(t["diag"]["orders_with_an_observation"] for t in ts),
                                              "orders_with_multiple_observations": sum(t["diag"]["orders_with_multiple_observations"] for t in ts),
                                              "skipped_second_observations": sum(t["diag"]["skipped_second_observations"] for t in ts),
                                              "runs_with_a_multiple_observation": sum(1 for t in ts if t["diag"]["orders_with_multiple_observations"] > 0),
                                              "multiple_sequences": dict(sorted(seqs.items())), "observations_by_kind": dict(sorted(kinds.items()))}
    mismatches = [s for i, s in enumerate(study["seeds"]) if len({runs[p][a][i]["total_demand"] for p in POLICIES for a in ARMS}) != 1]
    out["integrity"] = {"seeds": n, "total_demand_identical_across_all_18_cells": not mismatches, "seeds_with_different_demand": mismatches,
                        "seed_alignment_ok": all([t["seed"] for t in runs[p][a]] == study["seeds"] for p in POLICIES for a in ARMS)}
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--trials", type=int, default=30)
    ap.add_argument("--seed-start", type=int, default=15000, help="only for pipeline smoke tests on throw-away seeds; the study itself uses 15000-15029")
    a = ap.parse_args()
    seeds = [a.seed_start + i for i in range(a.trials)] if a.seed_start != 15000 else STUDY_SEEDS[:a.trials]
    exp = next(e for e in bm.EXPERIMENTS if e["id"] == EXPERIMENT)
    study = {"study": "PC-12 Stage A: validation of the existing supplier-learning rule on the frozen benchmark v1.2.0", "benchmark": {"id": bm.MS_ID, "version": bm.MS_VERSION, "definition_hash": bm.definition_hash()},
             "seeds": seeds, "engine": "agent", "experiment": EXPERIMENT, "horizon": bm.HORIZON, "policies": POLICIES,
             "arms": {k: {"policy_overrides": v[0], "learned_lead": v[1]} for k, v in ARMS.items()}, "margins": {"delta_service": L.DELTA_SERVICE, "profit_margin_share": L.PROFIT_MARGIN_SHARE, "alpha": L.ALPHA},
             "runs": {}}
    controls = {"runs": 0, "identical": 0, "mismatches": []}
    t0 = time.time()
    for p in POLICIES:
        study["runs"][p] = {}
        for arm in ARMS:
            rows = [simulate(exp, p, arm, s) for s in seeds]
            for s in seeds[:CONTROLS_PER_CELL]:
                again = simulate(exp, p, arm, s)
                controls["runs"] += 1
                same = again == next(r for r in rows if r["seed"] == s)
                controls["identical"] += int(same)
                if not same:
                    controls["mismatches"].append({"policy": p, "arm": arm, "seed": s})
            study["runs"][p][arm] = rows
            print(f"{p} {arm}: done ({time.time() - t0:.0f} s)", flush=True)
    study["analysis"] = analyze(study)
    study["integrity"] = {"runs": sum(len(r) for pr in study["runs"].values() for r in pr.values()), "controls": controls}
    pathlib.Path(a.out).write_text(json.dumps(study, separators=(",", ":"), sort_keys=True), encoding="utf-8")
    print("written", a.out)


if __name__ == "__main__":
    main()
