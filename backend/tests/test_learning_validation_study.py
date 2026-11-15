"""PC-12 Stage A (tools/run_learning_validation_study.py): the committed result file is immutable evidence from ONE run on the frozen benchmark v1.2.0, experiment G, with fresh seeds 15000-15029.
Dimensions counted from the stored records, arm definitions against the frozen advertised arms, pairing integrity, recomputation of the stored analysis, an independent plain-loop recomputation of the
primary (gate) tests, reconciliation of the decomposition and the diagnostics, and that no earlier file was touched."""
import hashlib
import importlib.util
import json
import math
import pathlib

import pytest

from supplymind import benchmark as B
from supplymind import benchmark_ms as M10
from supplymind import benchmark_ms11 as M11
from supplymind import benchmark_ms12 as M12
from supplymind import mcstats

ROOT = pathlib.Path(__file__).resolve().parents[2]
DOCS = ROOT / "docs"
FILE = DOCS / "learning_validation_stageA_v1.2_seeds15000.json"
DIGEST = "d8afd0d53a57d62e"                                           # pinned when the study finished
SEEDS = [15000 + i for i in range(30)]
POLICIES = ["shared", "cost", "diversified"]
ARMS = ["O", "A1", "A2", "O_none", "O_score", "O_sizing"]


@pytest.fixture(scope="module")
def study():
    return json.loads(FILE.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def tool():
    spec = importlib.util.spec_from_file_location("run_learning_validation_study", ROOT / "backend" / "tools" / "run_learning_validation_study.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_the_result_file_is_pinned_and_belongs_to_the_frozen_v120_definition(study):
    assert hashlib.sha256(FILE.read_bytes()).hexdigest()[:16] == DIGEST, "the study result was modified"
    assert study["benchmark"] == {"id": "multi_supplier_benchmark_v1_2", "version": "1.2.0", "definition_hash": "2208aec9ceb82e3f"} and M12.definition_hash() == "2208aec9ceb82e3f"
    assert study["seeds"] == SEEDS and study["engine"] == "agent" and study["experiment"] == "G" and study["horizon"] == 120 == M12.HORIZON and study["policies"] == POLICIES
    assert study["margins"] == {"delta_service": 0.01, "profit_margin_share": 0.01, "alpha": 0.025}


def test_the_study_seeds_are_disjoint_from_every_earlier_set_and_from_every_seed_in_every_result_file(study):
    taken = set(B.SEEDS) | set(range(2000, 2030)) | set(M10.DEVELOPMENT_SEEDS) | set(M10.VALIDATION_SEEDS) | set(M11.DEVELOPMENT_SEEDS) | set(M11.VALIDATION_SEEDS) \
        | set(M12.DEVELOPMENT_SEEDS) | set(M12.VALIDATION_SEEDS) | {s for lo in (9000, 10000, 11000, 12000, 13000, 14000) for s in range(lo, lo + 30)}
    assert taken.isdisjoint(SEEDS)
    stored = set()

    def walk(o):
        if isinstance(o, dict):
            for k, v in o.items():
                if k in ("seed", "seeds", "development_seeds", "validation_seeds"):
                    stored.update(x for x in (v if isinstance(v, list) else [v]) if isinstance(x, int))
                else:
                    walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    for f in sorted(DOCS.glob("*.json")):
        if f.name != FILE.name:
            walk(json.loads(f.read_text(encoding="utf-8")))
    assert stored >= set(range(14000, 14030)) and stored.isdisjoint(SEEDS)           # the scan found the earlier studies' seeds (a later study may add larger ones); none is shared


def test_no_earlier_result_file_was_touched_and_there_is_exactly_one_stage_a_file():
    for name, digest in (("ms_benchmark_development_v1.2.0.json", "ff3fa9ec15fc1f8f"), ("ms_benchmark_validation_v1.2.0.json", "0126699b5f226254"),
                         ("ms_benchmark_development_v1.1.0.json", "adc8c1a3397fda73"), ("ms_benchmark_validation_v1.1.0.json", "284be8776d1b7b9f"),
                         ("concentration_study_v1.2_seeds9000.json", "d15e708858b9b8ac"), ("recovery_study_v1.2_seeds10000.json", "7190bbd163543a65"),
                         ("intent_study_v1.2_seeds11000.json", "5a5ac9bc56645a1b"), ("intent_sensitivity_study_v1.2_seeds12000.json", "034bb18389f8ea9a"),
                         ("recovery_calibration_study_v1.2_seeds13000.json", "80668c2a257734d4"), ("recovery_horizon_study_v1.2_seeds14000.json", "7e11cb0d44e2fa37")):
        assert hashlib.sha256((DOCS / name).read_bytes()).hexdigest()[:16] == digest, name
    assert sorted(p.name for p in DOCS.glob("learning_validation_stageA_*.json")) == ["learning_validation_stageA_v1.2_seeds15000.json"]


def test_the_stored_dimensions_are_3_policies_by_6_arms_by_30_seeds(study):
    """Counted from the stored records: 3 x 6 x 30 = 540 runs (18 cells) and 36 control re-runs (2 seeds in each of the 18 cells) kept apart from them."""
    assert 3 * 6 * 30 == 540 and sorted(study["runs"]) == sorted(POLICIES)
    runs = 0
    for p, arms in study["runs"].items():
        assert sorted(arms) == sorted(ARMS)
        for a, rows in arms.items():
            assert [r["seed"] for r in rows] == SEEDS
            runs += len(rows)
    assert runs == 540 == study["integrity"]["runs"]
    c = study["integrity"]["controls"]
    assert c["runs"] == 36 == 3 * 6 * 2 and c["identical"] == 36 and c["mismatches"] == []


def test_the_arms_are_the_frozen_definitions(study, tool):
    """Catches an arm that is not what the plan says: A1 equals the benchmark's own `<policy>_advertised` definition for every policy; A2 adds rerouting off; the decomposition arms differ only in
    the learned-lead option; O, A1 and A2 use the default 'both'."""
    for p in POLICIES:
        a1 = {**M12.POLICIES[p], **study["arms"]["A1"]["policy_overrides"]}
        assert a1 == M12.EXTRA_POLICIES[f"{p}_advertised"], p
    assert study["arms"] == {"O": {"policy_overrides": {}, "learned_lead": "both"}, "A1": {"policy_overrides": {"learning": "advertised"}, "learned_lead": "both"},
                             "A2": {"policy_overrides": {"learning": "advertised", "rerouting": False}, "learned_lead": "both"},
                             "O_none": {"policy_overrides": {}, "learned_lead": "none"}, "O_score": {"policy_overrides": {}, "learned_lead": "score"},
                             "O_sizing": {"policy_overrides": {}, "learned_lead": "sizing"}}
    assert {k: (list(v[0].items()), v[1]) for k, v in tool.ARMS.items()} == {k: (list(v["policy_overrides"].items()), v["learned_lead"]) for k, v in study["arms"].items()}


def test_the_demand_is_identical_across_all_18_cells_of_every_seed(study):
    """Pairing integrity recomputed from the stored runs: the same experiment and seed give the same total demand in every policy and arm."""
    for i, seed in enumerate(SEEDS):
        assert len({study["runs"][p][a][i]["total_demand"] for p in POLICIES for a in ARMS}) == 1, seed
    assert study["analysis"]["integrity"] == {"seeds": 30, "total_demand_identical_across_all_18_cells": True, "seeds_with_different_demand": [], "seed_alignment_ok": True}


def test_the_stored_analysis_can_be_recomputed_from_the_stored_runs(study, tool):
    """Recomputation by the production analysis code (NOT an independent check: see the plain-loop test)."""
    assert json.loads(json.dumps(tool.analyze(study), sort_keys=True)) == json.loads(json.dumps(study["analysis"], sort_keys=True))


def _plain_t(o, c, delta):
    d = [x - y for x, y in zip(o, c)]
    n = len(d)
    m = sum(d) / n
    sd = math.sqrt(sum((x - m) ** 2 for x in d) / (n - 1))
    return m, sd, None if sd == 0 else (m + delta) / (sd / math.sqrt(n))


def test_the_gate_tests_equal_a_plain_loop_recomputation(study):
    """Independent recomputation of the two F1 (gate) tests with loops and literal formulas, no module code: mean difference, standard deviation, margin (1 % of the absolute comparator mean for
    profit, 0.01 for service) and the t statistic, and the Holm / acceptance rule applied by hand to the two p values."""
    tests = study["analysis"]["families"]["F1"]["tests"]
    assert [(t["policy"], t["outcome"], t["comparator"]) for t in tests] == [("shared", "service", "A1"), ("shared", "profit", "A1")]
    ps = []
    for t, col in zip(tests, ("fill_rate", "operating_profit")):
        o = [r[col] for r in study["runs"]["shared"]["O"]]
        c = [r[col] for r in study["runs"]["shared"]["A1"]]
        delta = 0.01 if col == "fill_rate" else 0.01 * abs(sum(c) / 30)
        m, sd, tt = _plain_t(o, c, delta)
        assert t["delta"] == pytest.approx(delta, rel=1e-12) and t["mean_difference"] == pytest.approx(m, rel=1e-12, abs=1e-12) and t["sd"] == pytest.approx(sd, rel=1e-9, abs=1e-12)
        if tt is None:
            assert t["degenerate"] is True
            p = 0.0 if m >= -delta else 1.0
        else:
            assert t["t"] == pytest.approx(tt, rel=1e-9) and t["degenerate"] is False
            p = 1.0 - mcstats.t_cdf(tt, 29)
        assert t["p"] == pytest.approx(p, rel=1e-9, abs=1e-15)
        ps.append(p)
    order = sorted(range(2), key=lambda i: ps[i])
    holm = [None, None]
    run = 0.0
    for rank, i in enumerate(order):
        run = max(run, min(1.0, (2 - rank) * ps[i]))
        holm[i] = run
    assert [t["holm_p"] for t in tests] == pytest.approx(holm, rel=1e-9, abs=1e-15)
    assert [t["accepted"] for t in tests] == [h < 0.025 for h in holm]
    assert study["analysis"]["gate"]["passed"] is all(t["accepted"] for t in tests) and study["analysis"]["gate"]["scope"] == "the default shared policy in experiment G only"


def test_the_families_have_the_frozen_sizes_and_comparators(study):
    f = study["analysis"]["families"]
    assert {k: (len(v["tests"]), v["comparator"]) for k, v in f.items()} == {"F1": (2, "A1"), "F2": (4, "A1"), "F3": (6, "A2")} and sum(len(v["tests"]) for v in f.values()) == 12
    assert [(t["policy"], t["outcome"]) for t in f["F2"]["tests"]] == [("cost", "service"), ("cost", "profit"), ("diversified", "service"), ("diversified", "profit")]
    assert [(t["policy"], t["outcome"]) for t in f["F3"]["tests"]] == [(p, o) for p in POLICIES for o in ("service", "profit")]
    for v in f.values():                                    # Holm inside the family and the acceptance rule; labels follow the interval, never 'superior' without it
        ps = [t["p"] for t in v["tests"]]
        assert [t["holm_p"] for t in v["tests"]] == pytest.approx(mcstats.holm_adjust(ps), rel=1e-12, abs=1e-15)
        for t in v["tests"]:
            assert t["accepted"] == (t["holm_p"] < 0.025)
            assert t["label"] == ("non-inferiority not shown" if not t["accepted"] else ("non-inferior and superior" if t["ci95_low"] > 0 else "non-inferior, superiority not shown"))
    for t in f["F1"]["tests"] + f["F2"]["tests"] + f["F3"]["tests"]:
        col = "fill_rate" if t["outcome"] == "service" else "operating_profit"
        assert t["mean_observed"] == pytest.approx(sum(r[col] for r in study["runs"][t["policy"]]["O"]) / 30, rel=1e-12)
        assert t["mean_comparator"] == pytest.approx(sum(r[col] for r in study["runs"][t["policy"]][t["comparator"]]) / 30, rel=1e-12)


def test_the_decomposition_identity_and_its_total_equal_the_family_differences(study):
    """T = R + S + Z + I per seed is recomputed with loops from the stored runs; the mean of T equals the mean difference of the matching F1 / F2 test (same arms O and A1)."""
    fam = {(t["policy"], t["outcome"]): t for k in ("F1", "F2") for t in study["analysis"]["families"][k]["tests"]}
    for p in POLICIES:
        for o, col in (("service", "fill_rate"), ("profit", "operating_profit")):
            g = {a: [r[col] for r in study["runs"][p][a]] for a in ("O", "A1", "O_none", "O_score", "O_sizing")}
            T = [g["O"][i] - g["A1"][i] for i in range(30)]
            R = [g["O_none"][i] - g["A1"][i] for i in range(30)]
            S = [g["O_score"][i] - g["O_none"][i] for i in range(30)]
            Z = [g["O_sizing"][i] - g["O_none"][i] for i in range(30)]
            I = [g["O"][i] - g["O_score"][i] - g["O_sizing"][i] + g["O_none"][i] for i in range(30)]
            assert max(abs(T[i] - R[i] - S[i] - Z[i] - I[i]) for i in range(30)) < 1e-6
            comp = study["analysis"]["decomposition"][f"{p}/{o}"]
            assert study["analysis"]["decomposition"][f"{p}/{o}"]["identity_max_abs_error"] < 1e-6
            for k, v in (("T", T), ("R", R), ("S", S), ("Z", Z), ("I", I)):
                assert comp["components"][k]["mean"] == pytest.approx(sum(v) / 30, rel=1e-9, abs=1e-12)
            assert comp["components"]["T"]["mean"] == pytest.approx(fam[(p, o)]["mean_difference"], rel=1e-9, abs=1e-12)
    assert len(study["analysis"]["decomposition"]) == 6 and all(len(v["components"]) == 5 for v in study["analysis"]["decomposition"].values())        # 3 x 2 x 5 = 30 estimates


def test_the_diagnostics_reconcile_in_every_cell(study):
    """Counts add up: multiple <= with an observation; the sequence counts sum to the multiples; observations by kind cover at least one per observed order; the per-run records sum to the cell."""
    for key, d in study["analysis"]["diagnostics"].items():
        p, a = key.split("/")
        runs = study["runs"][p][a]
        assert d["runs"] == 30 and d["orders_with_multiple_observations"] <= d["orders_with_an_observation"]
        assert sum(d["multiple_sequences"].values()) == d["orders_with_multiple_observations"] == sum(r["diag"]["orders_with_multiple_observations"] for r in runs)
        # exact: an order with one observation contributes 1, an order whose sequence has L observations contributes L = 1 + (L - 1)
        extra = sum((len(s.split(" > ")) - 1) * n for s, n in d["multiple_sequences"].items())
        assert sum(d["observations_by_kind"].values()) == d["orders_with_an_observation"] + extra
        assert d["orders_with_an_observation"] == sum(r["diag"]["orders_with_an_observation"] for r in runs)
        assert d["skipped_second_observations"] == sum(r["diag"]["skipped_second_observations"] for r in runs)
        assert d["runs_with_a_multiple_observation"] == sum(1 for r in runs if r["diag"]["orders_with_multiple_observations"] > 0)


def test_the_runner_documents_its_pre_specified_plan():
    src = (ROOT / "backend" / "tools" / "run_learning_validation_study.py").read_text(encoding="utf-8")
    assert "PRE-SPECIFIED" in src and "15000-15029" in src and "benchmark_ms12 as bm" in src and "540 simulation runs" in src and "36 control re-runs" in src and "F1 (gate)" in src
