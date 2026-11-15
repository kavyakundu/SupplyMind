"""PC-55 follow-up study (tools/run_intent_study.py): the committed result file is immutable evidence from ONE run on the frozen benchmark v1.2.0 with fresh seeds 11000-11029.
Integrity, completeness, recomputation of the stored statistics from the stored trials, and that no earlier file was touched."""
import hashlib
import json
import pathlib

import pytest

from supplymind import benchmark as B
from supplymind import benchmark_ms as M10
from supplymind import benchmark_ms11 as M11
from supplymind import benchmark_ms12 as M12
from supplymind import mcstats

DOCS = pathlib.Path(__file__).resolve().parents[2] / "docs"
FILE = DOCS / "intent_study_v1.2_seeds11000.json"
DIGEST = "5a5ac9bc56645a1b"                                  # pinned when the study finished
SEEDS = [11000 + i for i in range(30)]
POLICIES = {"shared", "single", "primary_backup", "diversified", "cost", "reliability", "risk_aware", "role"}


@pytest.fixture(scope="module")
def study():
    return json.loads(FILE.read_text(encoding="utf-8"))


def test_the_result_file_is_pinned_and_belongs_to_the_frozen_v120_definition(study):
    assert hashlib.sha256(FILE.read_bytes()).hexdigest()[:16] == DIGEST, "the study result was modified"
    assert study["benchmark"] == {"id": "multi_supplier_benchmark_v1_2", "version": "1.2.0", "definition_hash": "2208aec9ceb82e3f"} and M12.definition_hash() == "2208aec9ceb82e3f"
    assert study["seeds"] == SEEDS and study["material_difference_hhi"] == 0.02


def test_the_study_seeds_are_disjoint_from_every_earlier_set(study):
    taken = set(B.SEEDS) | set(range(2000, 2030)) | set(M10.DEVELOPMENT_SEEDS) | set(M10.VALIDATION_SEEDS) | set(M11.DEVELOPMENT_SEEDS) | set(M11.VALIDATION_SEEDS) \
        | set(M12.DEVELOPMENT_SEEDS) | set(M12.VALIDATION_SEEDS) | set(range(9000, 9030)) | set(range(10000, 10030))
    assert taken.isdisjoint(SEEDS) and taken.isdisjoint(study["seeds"])


def test_no_earlier_result_file_was_touched_and_there_is_exactly_one_study_file():
    for name, digest in (("ms_benchmark_development_v1.2.0.json", "ff3fa9ec15fc1f8f"), ("ms_benchmark_validation_v1.2.0.json", "0126699b5f226254"),
                         ("ms_benchmark_development_v1.1.0.json", "adc8c1a3397fda73"), ("ms_benchmark_validation_v1.1.0.json", "284be8776d1b7b9f"),
                         ("concentration_study_v1.2_seeds9000.json", "d15e708858b9b8ac"), ("recovery_study_v1.2_seeds10000.json", "7190bbd163543a65")):
        assert hashlib.sha256((DOCS / name).read_bytes()).hexdigest()[:16] == digest, name
    assert sorted(p.name for p in DOCS.glob("intent_study_*.json")) == ["intent_study_v1.2_seeds11000.json"]


def test_every_arm_is_complete_and_every_run_reconciled(study):
    assert set(study["experiments"]) == set("ABCDEFHI")
    for eid, e in study["experiments"].items():
        assert set(e["policies"]) == POLICIES, eid
        for p, d in e["policies"].items():
            pt = d["per_trial"]
            assert d["all_reconciled"] is True and all(len(v) == 30 for v in pt.values()), (eid, p)
            assert all(v is not None and v > 0 for v in pt["hhi_intended"]) and all(i <= o for i, o in zip(pt["intended_units"], pt["ordered_units"])), (eid, p)
            assert all(0.0 <= v <= 1.0 for v in pt["reorder_share"])


def test_the_stored_statistics_can_be_recomputed_from_the_stored_trials(study):
    for key, (a, b) in (("family1_accepted_minus_intended", ("hhi_intended", "hhi_accepted")), ("family2_requested_minus_intended", ("hhi_intended", "hhi_requested"))):
        f = study[key]
        assert f["tests"] == len(f["results"]) == 64 and f["significant"] == sum(1 for x in f["results"] if x["significant"])
        assert [x["holm_p"] for x in f["results"]] == pytest.approx(mcstats.holm_adjust([x["p"] for x in f["results"]]), abs=1e-12)
        for x in f["results"]:
            pt = study["experiments"][x["experiment"]]["policies"][x["policy"]]["per_trial"]
            t = mcstats.paired_t_test(zip(pt[a], pt[b]))
            assert x["mean"] == pytest.approx(t["mean"], abs=1e-12) and x["p"] == pytest.approx(t["p"], rel=1e-9, abs=1e-15) and x["significant"] == (x["holm_p"] < 0.05)
    for x in study["experiments"].values():
        for d in x["policies"].values():
            pt = d["per_trial"]                                                                   # the within-trial shifts equal the differences of the stored HHIs
            assert pt["shift_pc55_accepted_minus_intended"] == pytest.approx([round(a - i, 4) for a, i in zip(pt["hhi_accepted"], pt["hhi_intended"])], abs=2e-4)
            assert pt["shift_pc51_accepted_minus_requested"] == pytest.approx([round(a - r, 4) for a, r in zip(pt["hhi_accepted"], pt["hhi_requested"])], abs=2e-4)


def test_the_materially_changed_verdict_follows_the_pre_specified_rule(study):
    c = study["does_the_pc51_conclusion_change"]
    assert c["cells"] == len(c["detail"]) == 64 and c["materially_changed_cells"] == sum(1 for x in c["detail"] if x["materially_changed"])
    for x in c["detail"]:
        rule = abs(x["pc55_effect_accepted_minus_intended"] - x["pc51_effect_accepted_minus_requested"]) >= 0.02 - 1e-9 or \
            (x["pc55_effect_accepted_minus_intended"] > 0) != (x["pc51_effect_accepted_minus_requested"] > 0) or bool(x["pc51_supported"]) != bool(x["pc55_supported"])
        assert x["materially_changed"] == rule, x
    assert c["materially_changed"] == (c["materially_changed_cells"] > c["cells"] / 4) and c["share"] == round(c["materially_changed_cells"] / 64, 4)


def test_the_runner_documents_its_pre_specified_plan_and_uses_the_frozen_definition():
    src = (pathlib.Path(__file__).resolve().parents[1] / "tools" / "run_intent_study.py").read_text(encoding="utf-8")
    assert "Pre-specified analyses" in src and "benchmark_ms12 as bm" in src and "11000-11029" in src and "MATERIALLY CHANGED" in src
