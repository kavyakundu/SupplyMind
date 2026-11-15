"""PC-59 sensitivity study (tools/run_intent_sensitivity_study.py): the committed result file is immutable evidence from ONE run on the frozen benchmark v1.2.0 with fresh seeds 12000-12029.
Integrity, completeness, recomputation of the stored statistics and of the verdicts from the stored trials, and that no earlier file was touched."""
import hashlib
import json
import pathlib

import pytest

from supplymind import benchmark as B
from supplymind import benchmark_ms as M10
from supplymind import benchmark_ms11 as M11
from supplymind import benchmark_ms12 as M12
from supplymind import mcstats
from supplymind.engine.intent import CONVENTIONS

DOCS = pathlib.Path(__file__).resolve().parents[2] / "docs"
FILE = DOCS / "intent_sensitivity_study_v1.2_seeds12000.json"
DIGEST = "034bb18389f8ea9a"                                  # pinned when the study finished
SEEDS = [12000 + i for i in range(30)]
POLICIES = {"shared", "single", "primary_backup", "diversified", "cost", "reliability", "risk_aware", "role"}
ALTS = ("pending_aware", "fifo_any", "proportional")


@pytest.fixture(scope="module")
def study():
    return json.loads(FILE.read_text(encoding="utf-8"))


def test_the_result_file_is_pinned_and_belongs_to_the_frozen_v120_definition(study):
    assert hashlib.sha256(FILE.read_bytes()).hexdigest()[:16] == DIGEST, "the study result was modified"
    assert study["benchmark"] == {"id": "multi_supplier_benchmark_v1_2", "version": "1.2.0", "definition_hash": "2208aec9ceb82e3f"} and M12.definition_hash() == "2208aec9ceb82e3f"
    assert study["seeds"] == SEEDS and study["conventions"] == list(CONVENTIONS)


def test_the_study_seeds_are_disjoint_from_every_earlier_set(study):
    taken = set(B.SEEDS) | set(range(2000, 2030)) | set(M10.DEVELOPMENT_SEEDS) | set(M10.VALIDATION_SEEDS) | set(M11.DEVELOPMENT_SEEDS) | set(M11.VALIDATION_SEEDS) \
        | set(M12.DEVELOPMENT_SEEDS) | set(M12.VALIDATION_SEEDS) | set(range(9000, 9030)) | set(range(10000, 10030)) | set(range(11000, 11030))
    assert taken.isdisjoint(SEEDS) and taken.isdisjoint(study["seeds"])


def test_no_earlier_result_file_was_touched_and_there_is_exactly_one_study_file():
    for name, digest in (("ms_benchmark_development_v1.2.0.json", "ff3fa9ec15fc1f8f"), ("ms_benchmark_validation_v1.2.0.json", "0126699b5f226254"),
                         ("ms_benchmark_development_v1.1.0.json", "adc8c1a3397fda73"), ("ms_benchmark_validation_v1.1.0.json", "284be8776d1b7b9f"),
                         ("concentration_study_v1.2_seeds9000.json", "d15e708858b9b8ac"), ("recovery_study_v1.2_seeds10000.json", "7190bbd163543a65"),
                         ("intent_study_v1.2_seeds11000.json", "5a5ac9bc56645a1b")):
        assert hashlib.sha256((DOCS / name).read_bytes()).hexdigest()[:16] == digest, name
    assert sorted(p.name for p in DOCS.glob("intent_sensitivity_study_*.json")) == ["intent_sensitivity_study_v1.2_seeds12000.json"]


def test_every_run_passed_every_integrity_check(study):
    i = study["integrity"]
    assert i["runs"] == 1920 and i["control_runs"] == 128 and set(i["all_checks_passed"]) == {"books_reconciled", "production_intent_reconciled", "flows_reconciled",
                                                                                         "reference_equals_production", "invariant_bases_identical", "decisions_unchanged"}
    assert all(v is True for v in i["all_checks_passed"].values())
    assert set(study["experiments"]) == set("ABCDEFHI")
    for e in study["experiments"].values():
        for p, d in e["policies"].items():
            assert d["control_runs"] == 2 and all(v is True for v in d["checks"].values()), p
            assert all(len(v) == 30 for c in CONVENTIONS for v in d["per_trial"][c].values())


def test_the_invariant_quantities_are_identical_by_construction_and_the_intended_totals_agree_where_they_must(study):
    for e in study["experiments"].values():
        for d in e["policies"].values():
            ref = d["per_trial"]["reference"]
            for c in ALTS:
                assert d["per_trial"][c]["hhi_intended"] is not None
            # fifo_any and proportional re-cover exactly the amount of the reference: their re-order shares are identical trial by trial
            assert d["per_trial"]["fifo_any"]["reorder_share"] == ref["reorder_share"] == d["per_trial"]["proportional"]["reorder_share"]
            assert d["per_trial"]["fifo_any"]["active_intended"] == ref["active_intended"] == d["per_trial"]["proportional"]["active_intended"]
            inv = d["invariant_per_trial"]                                              # the shifts are differences of stored HHIs of the invariant bases
            for c in CONVENTIONS:
                assert d["per_trial"][c]["shift_intended_to_accepted"] == pytest.approx([round(a - i, 4) for a, i in zip(inv["hhi_accepted"], d["per_trial"][c]["hhi_intended"])], abs=2e-4)
                assert d["per_trial"][c]["shift_requested_vs_intended"] == pytest.approx([round(r - i, 4) for r, i in zip(inv["hhi_requested"], d["per_trial"][c]["hhi_intended"])], abs=2e-4)


def test_the_stored_family_statistics_can_be_recomputed_from_the_stored_trials(study):
    E = study["experiments"]
    for c in CONVENTIONS:
        fam = study["robustness"]["by_convention"][c]["family1_detail"]
        assert len(fam) == 64 and [x["holm_p"] for x in fam] == pytest.approx(mcstats.holm_adjust([x["p"] for x in fam]), abs=1e-12)
        for x in fam:
            pt = E[x["experiment"]]["policies"][x["policy"]]
            t = mcstats.paired_t_test(zip(pt["per_trial"][c]["hhi_intended"], pt["invariant_per_trial"]["hhi_accepted"]))
            assert x["mean"] == pytest.approx(t["mean"], abs=1e-12) and x["p"] == pytest.approx(t["p"], rel=1e-9, abs=1e-15) and x["significant"] == (x["holm_p"] < 0.05)
        r1 = study["robustness"]["by_convention"][c]["R1_accepted_minus_intended"]
        assert r1["supported"] == sum(1 for x in fam if x["significant"]) and r1["supported_positive"] + r1["supported_negative"] == r1["supported"]


def test_the_classifications_and_the_verdicts_follow_the_pre_specified_rules(study):
    th = study["thresholds"]
    for alt, metrics in study["differences_vs_reference"].items():
        for m, v in metrics.items():
            moderate, material, tol = th[m]
            vals = [abs(x["mean_difference"]) for x in v["detail"] if x["mean_difference"] is not None]
            n_mat, n_mod = sum(1 for x in vals if x >= material), sum(1 for x in vals if x >= moderate)
            want = "material" if n_mat >= len(vals) / 4 else ("moderate" if n_mod >= len(vals) / 4 else ("invariant" if all(x < tol for x in vals) else "small"))
            assert v["classification"] == want and (v["cells_material"], v["cells_moderate_or_more"]) == (n_mat, n_mod), (alt, m)
    rob = study["robustness"]["by_convention"]
    ref_cost = {e: x["mean_shift"] < 0 for e, x in rob["reference"]["R2_cost_focused"].items()}
    want = {"R1": all(rob[c]["R1_accepted_minus_intended"]["supported"] >= 50 for c in CONVENTIONS),
            "R2": all(sum(1 for e in ref_cost if (rob[c]["R2_cost_focused"][e]["mean_shift"] < 0) == ref_cost[e]) >= 7 for c in CONVENTIONS),
            "R3": all(rob[c]["R3_pc51_materially_changed"]["conclusion_changed"] for c in CONVENTIONS),
            "R4": all(rob[c]["R4_ordering"]["experiments_where_diversified_family_below_default"] >= 6 for c in CONVENTIONS),
            "R5": all((rob[c]["R5_overstatement"]["share_at_most_0.7"] or 0) >= 0.75 for c in CONVENTIONS)}
    assert study["robustness"]["verdict"] == {k: ("ROBUST" if v else "CONVENTION-SENSITIVE") for k, v in want.items()}
    assert study["robustness"]["verdict"] == {"R1": "CONVENTION-SENSITIVE", "R2": "CONVENTION-SENSITIVE", "R3": "ROBUST", "R4": "CONVENTION-SENSITIVE", "R5": "ROBUST"}


def test_the_runner_documents_its_pre_specified_plan_and_uses_the_frozen_definition():
    src = (pathlib.Path(__file__).resolve().parents[1] / "tools" / "run_intent_sensitivity_study.py").read_text(encoding="utf-8")
    assert "PRE-SPECIFIED" in src and "benchmark_ms12 as bm" in src and "12000-12029" in src and "CONVENTION-SENSITIVE" in src and "control re-run" in src
