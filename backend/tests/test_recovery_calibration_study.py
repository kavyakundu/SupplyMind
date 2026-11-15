"""PC-57 calibration study (tools/run_recovery_calibration_study.py): the committed result file is immutable evidence from ONE run on the frozen benchmark v1.2.0 with fresh seeds 13000-13029.
Integrity and dimensions (counted from the stored records, never assumed), the candidate-to-fraction mapping, recomputation of the stored analysis from the stored daily series, an
independent hand recomputation of selected cells, and that no earlier file was touched."""
import hashlib
import importlib.util
import json
import pathlib

import pytest

from supplymind import benchmark as B
from supplymind import benchmark_ms as M10
from supplymind import benchmark_ms11 as M11
from supplymind import benchmark_ms12 as M12
from supplymind.engine import recovery_calibration as C

ROOT = pathlib.Path(__file__).resolve().parents[2]
DOCS = ROOT / "docs"
FILE = DOCS / "recovery_calibration_study_v1.2_seeds13000.json"
DIGEST = "80668c2a257734d4"                                          # pinned when the study finished
SEEDS = [13000 + i for i in range(30)]
EXPS = ["B", "C", "D", "E", "F", "H"]
POLICIES = ["shared", "single", "primary_backup", "diversified", "cost", "reliability", "risk_aware", "role"]


@pytest.fixture(scope="module")
def study():
    return json.loads(FILE.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def tool():
    spec = importlib.util.spec_from_file_location("run_recovery_calibration_study", ROOT / "backend" / "tools" / "run_recovery_calibration_study.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_the_result_file_is_pinned_and_belongs_to_the_frozen_v120_definition(study):
    assert hashlib.sha256(FILE.read_bytes()).hexdigest()[:16] == DIGEST, "the study result was modified"
    assert study["benchmark"] == {"id": "multi_supplier_benchmark_v1_2", "version": "1.2.0", "definition_hash": "2208aec9ceb82e3f"} and M12.definition_hash() == "2208aec9ceb82e3f"
    assert study["seeds"] == SEEDS and study["engine"] == "agent" and study["horizon"] == 120 == M12.HORIZON


def test_the_study_seeds_are_disjoint_from_every_earlier_set_and_from_every_seed_in_every_result_file(study):
    taken = set(B.SEEDS) | set(range(2000, 2030)) | set(M10.DEVELOPMENT_SEEDS) | set(M10.VALIDATION_SEEDS) | set(M11.DEVELOPMENT_SEEDS) | set(M11.VALIDATION_SEEDS) \
        | set(M12.DEVELOPMENT_SEEDS) | set(M12.VALIDATION_SEEDS) | set(range(9000, 9030)) | set(range(10000, 10030)) | set(range(11000, 11030)) | set(range(12000, 12030))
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
    assert stored >= set(range(12000, 12030)) and stored.isdisjoint(SEEDS)           # the scan really found the earlier studies' seeds (a later study may add larger ones), and none is shared


def test_no_earlier_result_file_was_touched_and_there_is_exactly_one_study_file():
    for name, digest in (("ms_benchmark_development_v1.2.0.json", "ff3fa9ec15fc1f8f"), ("ms_benchmark_validation_v1.2.0.json", "0126699b5f226254"),
                         ("ms_benchmark_development_v1.1.0.json", "adc8c1a3397fda73"), ("ms_benchmark_validation_v1.1.0.json", "284be8776d1b7b9f"),
                         ("concentration_study_v1.2_seeds9000.json", "d15e708858b9b8ac"), ("recovery_study_v1.2_seeds10000.json", "7190bbd163543a65"),
                         ("intent_study_v1.2_seeds11000.json", "5a5ac9bc56645a1b"), ("intent_sensitivity_study_v1.2_seeds12000.json", "034bb18389f8ea9a")):
        assert hashlib.sha256((DOCS / name).read_bytes()).hexdigest()[:16] == digest, name
    assert sorted(p.name for p in DOCS.glob("recovery_calibration_study_*.json")) == ["recovery_calibration_study_v1.2_seeds13000.json"]


def test_the_stored_dimensions_are_exactly_six_experiments_by_eight_policies_by_thirty_seeds(study):
    """Counts the stored records themselves: 6 x 8 x 30 = 1,440 runs (and 6 x 8 = 48 cells), 120 daily values per series, 96 control re-runs separate from the 1,440."""
    assert sorted(study["experiments"]) == EXPS and 6 * 8 * 30 == 1440
    runs = 0
    for e in study["experiments"].values():
        assert sorted(e["policies"]) == sorted(POLICIES) and len(e["policies"]) == 8
        for p, d in e["policies"].items():
            assert [t["seed"] for t in d["trials"]] == SEEDS
            for t in d["trials"]:
                assert len(t["inventory"]) == len(t["demand"]) == len(t["served"]) == 120
                runs += 1
    assert runs == 1440 == study["integrity"]["runs"]
    assert study["integrity"]["controls"]["runs"] == 96 == 6 * 8 * 2 and study["integrity"]["controls"]["identical"] == 96 and study["integrity"]["controls"]["mismatches"] == []


def test_the_separate_implementation_equals_pc42_and_pc52_on_every_stored_run(study):
    """Invariant I6, counted: at 50 % the instrument equals PC-42's recovery day, service-only day, stock reference and PC-52's outcome and binding condition on all 1,440 runs."""
    c = study["integrity"]["pc42_cross_check"]
    assert c["all_equal"] is True and c["mismatches"] == []
    assert {k: c[k] for k in ("runs", "service_day_equals_pc42", "combined_equals_pc42", "outcome_equals_pc52", "binding_equals_pc52", "reference_equals_pc42")} == {k: 1440 for k in (
        "runs", "service_day_equals_pc42", "combined_equals_pc42", "outcome_equals_pc52", "binding_equals_pc52", "reference_equals_pc42")}


def test_every_candidate_maps_to_the_pre_specified_fraction(study, tool):
    """Catches the candidate-to-fraction table being altered (the M1b mutation that the evaluation tests cannot see)."""
    assert study["candidates"] == {"T25": 0.25, "T50": 0.5, "T75": 0.75, "T100": 1.0, "CR50": "0.5 x the stock baseline of the shared arm (same experiment, same seed)"}
    assert tool.CANDIDATES == ["T25", "T50", "T75", "T100", "CR50"] and tool.PRIMARY == ["T25", "T50", "T75", "T100"]
    # a candidate really applies its own fraction: stock 70 (35 % of the baseline 200) passes only T25 (needs 50); stock 120 (60 %) passes T25 and T50 (needs 100) but not T75 (150) or T100 (200)
    def outcome(stock):
        s = {"inventory": [200] * 30 + [0] * 10 + [stock] * 20, "demand": [10] * 60, "served": [10] * 30 + [0] * 10 + [10] * 20}
        return {c: C.evaluate(s, 60, [(30, 10)], C.PRIMARY_FRACTIONS[c])["episodes"][0]["outcome"] for c in tool.PRIMARY}
    assert outcome(70) == {"T25": "recovered", "T50": "not_recovered", "T75": "not_recovered", "T100": "not_recovered"}
    assert outcome(120) == {"T25": "recovered", "T50": "recovered", "T75": "not_recovered", "T100": "not_recovered"}


def test_the_stored_analysis_can_be_recomputed_from_the_stored_daily_series(study, tool):
    """Recomputation by the production analysis code (this is NOT an independent check: see the independent hand recomputation below)."""
    again = tool.analyze(study)
    assert json.loads(json.dumps(again, sort_keys=True)) == json.loads(json.dumps(study["analysis"], sort_keys=True))


def test_invariants_hold_on_every_stored_trial(study):
    inv = study["analysis"]["invariants"]
    assert inv == {"combined_before_max_of_service_and_stock": 0, "non_monotone_in_threshold": 0}


def test_selected_cells_equal_a_hand_recomputation_with_no_shared_code(study):
    """Independent recomputation of the headline counts for four cells straight from the stored series with a deliberately plain, separate re-implementation written here (loops, no module
    code): recovered counts at T25 / T50 / T75 / T100 and the number of trials in which stock (not service) is binding at T50."""
    def plain(inv, dem, srv, windows, f, horizon=120):
        s0 = min(s for s, d in windows)
        end = max(s + d for s, d in windows)              # every benchmark experiment used here forms ONE episode (checked below)
        n = s0 - 10
        sref = sum(inv[10:s0]) / n
        fref = sum(srv[10:s0]) / sum(dem[10:s0])
        def bad_service(d): return dem[d] > 0 and srv[d] / dem[d] < max(0.0, fref - 0.05)
        def bad_stock(d): return inv[d] < f * sref
        first_service = first_both = None
        for d in range(end, horizon - 5 + 1):
            if first_service is None and not any(bad_service(x) for x in range(d, d + 5)):
                first_service = d
            if first_both is None and not any(bad_service(x) or bad_stock(x) for x in range(d, d + 5)):
                first_both = d
        return first_service, first_both
    for eid, pol in (("D", "shared"), ("F", "diversified"), ("H", "role"), ("B", "cost")):
        exp = study["experiments"][eid]
        wins = [(d["start"], d["duration"]) for d in exp["disruptions"]]
        starts_ends = sorted((s, s + d) for s, d in wins)
        merged = [list(starts_ends[0])]
        for s, e in starts_ends[1:]:
            if s <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], e)
            else:
                merged.append([s, e])
        assert len(merged) == 1 and merged[0][1] < 120      # one episode that ends before the horizon
        end = merged[0][1]
        trials = exp["policies"][pol]["trials"]
        for cand, f in (("T25", 0.25), ("T50", 0.5), ("T75", 0.75), ("T100", 1.0)):
            rec = stock_bound = 0
            for t in trials:
                fs, fb = plain(t["inventory"], t["demand"], t["served"], wins, f)
                if end > 120 - 5:
                    fb = None
                rec += int(fb is not None)
                stock_bound += int((fs is not None) and ((fb is None) or fs < fb))
            cell = study["analysis"]["cells"][eid][pol][cand]["episode_0"]
            assert cell["recovered"] == rec, (eid, pol, cand)
            assert cell["stock_binding_trials"] == stock_bound, (eid, pol, cand)
            assert cell["eligible_trials"] == 30 and cell["recovered"] + cell["not_recovered"] + cell["unmeasurable"] == 30


def test_cell_counts_reconcile_everywhere(study):
    """I7: eligible = recovered + not recovered + unmeasurable in all 48 cells x 5 candidates, and the incidence curve never decreases or exceeds the recovered count."""
    n = 0
    for eid, ps in study["analysis"]["cells"].items():
        for p, cands in ps.items():
            for cand, eps in cands.items():
                for c in eps.values():
                    assert c["eligible_trials"] == c["recovered"] + c["not_recovered"] + c["unmeasurable"] == 30
                    assert c["measurable_trials"] == c["recovered"] + c["not_recovered"]
                    shares = [c["recovery_by_day"][k]["recovered_within"] for k in sorted(c["recovery_by_day"], key=int)]
                    assert shares == sorted(shares) and (not shares or shares[-1] <= c["recovered"])
                    n += 1
    assert n == 6 * 8 * 5 == 240


def test_the_families_have_the_pre_specified_size_and_the_classification_follows_the_stated_rule(study, tool):
    fams = study["analysis"]["families"]
    assert set(fams) == {"T25", "T50", "T75", "T100", "CR50"}
    for cand, f in fams.items():
        assert f["comparisons"] == 42 == 6 * 7 and len(f["rows"]) == 42
        assert f["tests_run"] == sum(1 for r in f["rows"] if r["discordant"] >= 10)          # a test only with >= 10 discordant pairs
        run = [r for r in f["rows"] if r["p"] is not None]
        assert [r["holm_p"] for r in run] == pytest.approx(tool.mcstats.holm_adjust([r["p"] for r in run]), abs=1e-12)
        assert all(r["both_recovered"] + r["only_shared_recovered"] + r["only_policy_recovered"] + r["neither_recovered"] == r["pairs"] for r in f["rows"])
    cls = study["analysis"]["classification"]
    assert sum(cls["counts"].values()) == 42
    for row in cls["rows"]:
        assert row["classification"] == tool.classify(list(row["statuses"].values()))
    for status, want in (("not_tested", "descriptive only"), ("tested_not_supported", "robust"), ("supported_less", "robust")):
        assert tool.classify([status] * 4) == want
    assert tool.classify(["supported_less", "supported_less", "tested_not_supported", "supported_less"]) == "threshold-sensitive"
    assert tool.classify(["not_tested", "tested_not_supported", "not_tested", "tested_not_supported"]) == "descriptive only"


def test_the_exact_mcnemar_values_and_spearman_equal_hand_calculations(tool):
    """Literal values from explicit binomial enumeration and the rank-difference formula (n = 4: 1 - 6 * 2 / 60 = 0.8), computed separately."""
    from supplymind.engine import recovery as PC52
    for (b, c), p in (((1, 11), 0.006348), ((2, 10), 0.038574), ((5, 5), 1.0), ((0, 12), 0.000488), ((4, 6), 0.753906)):
        assert round(PC52._exact_mcnemar_p(b, c), 6) == p
    assert tool.spearman([1, 2, 3, 4], [1, 3, 2, 4]) == pytest.approx(0.8, abs=1e-12)
    assert tool.spearman([1, 2, 3], [5, 5, 5]) is None
    assert tool.spearman([1, 2, 2, 4], [1, 2, 3, 4]) == pytest.approx(0.9486832980505138, abs=1e-12)    # average ranks (1, 2.5, 2.5, 4) vs (1, 2, 3, 4)


def test_the_decision_rule_follows_the_stored_statistics(study):
    d = study["analysis"]["decision_rule"]
    a = len(study["analysis"]["classification"]["supported_at_T50_not_same_at_CR50"]) > 0
    b = sum(1 for v in study["analysis"]["descriptive"]["by_experiment"].values() if v["rises_with_baseline"])
    assert d["a_a_T50_supported_conclusion_differs_at_CR50"] is a and d["b_experiments_where_binding_share_rises_with_baseline_stock"] == b and d["b_required"] == 4
    assert d["measurement_bias_supported"] is (a and b >= 4)


def test_the_runner_documents_its_pre_specified_plan(study):
    src = (ROOT / "backend" / "tools" / "run_recovery_calibration_study.py").read_text(encoding="utf-8")
    assert "PRE-SPECIFIED" in src and "13000-13029" in src and "benchmark_ms12 as bm" in src and "1,440 runs" in src and "96 re-runs" in src
