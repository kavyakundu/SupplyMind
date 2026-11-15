"""PC-51 descriptive study (tools/run_concentration_study.py): the committed result file is immutable evidence from ONE run on the frozen benchmark v1.2.0 with fresh seeds
9000-9029; these tests check its integrity and that it did not touch any earlier benchmark or result."""
import hashlib
import json
import pathlib
import sys

import pytest

from supplymind import benchmark as B
from supplymind import benchmark_ms as M10
from supplymind import benchmark_ms11 as M11
from supplymind import benchmark_ms12 as M12
from supplymind import mcstats

DOCS = pathlib.Path(__file__).resolve().parents[2] / "docs"
FILE = DOCS / "concentration_study_v1.2_seeds9000.json"
DIGEST = "d15e708858b9b8ac"                                   # pinned when the study finished
SEEDS = [9000 + i for i in range(30)]


@pytest.fixture(scope="module")
def study():
    return json.loads(FILE.read_text(encoding="utf-8"))


def test_the_result_file_is_pinned_and_belongs_to_the_frozen_v120_definition(study):
    assert hashlib.sha256(FILE.read_bytes()).hexdigest()[:16] == DIGEST, "the study result was modified"
    assert study["benchmark"] == {"id": "multi_supplier_benchmark_v1_2", "version": "1.2.0", "definition_hash": "2208aec9ceb82e3f"} and M12.definition_hash() == "2208aec9ceb82e3f"
    assert study["seeds"] == SEEDS and study["window_days"] == 30


def test_the_study_seeds_are_disjoint_from_every_earlier_development_and_validation_set(study):
    taken = set(B.SEEDS) | set(range(2000, 2030)) | set(M10.DEVELOPMENT_SEEDS) | set(M10.VALIDATION_SEEDS) | set(M11.DEVELOPMENT_SEEDS) | set(M11.VALIDATION_SEEDS) \
        | set(M12.DEVELOPMENT_SEEDS) | set(M12.VALIDATION_SEEDS)
    assert taken.isdisjoint(SEEDS) and taken.isdisjoint(study["seeds"])


def test_the_earlier_v120_results_were_not_touched_by_the_study():
    for name, digest in (("ms_benchmark_development_v1.2.0.json", "ff3fa9ec15fc1f8f"), ("ms_benchmark_validation_v1.2.0.json", "0126699b5f226254"),
                         ("ms_benchmark_development_v1.1.0.json", "adc8c1a3397fda73"), ("ms_benchmark_validation_v1.1.0.json", "284be8776d1b7b9f")):
        assert hashlib.sha256((DOCS / name).read_bytes()).hexdigest()[:16] == digest, name
    assert sorted(p.name for p in DOCS.glob("concentration_study_*.json")) == ["concentration_study_v1.2_seeds9000.json"]      # one run, no alternatives kept or hidden


def test_every_arm_is_complete_and_every_run_reconciled_to_the_ledger(study):
    assert set(study["experiments"]) == set("ABCDEFHI")
    for eid, e in study["experiments"].items():
        assert set(e["policies"]) == {"shared", "single", "primary_backup", "diversified", "cost", "reliability", "risk_aware", "role"}, eid      # (keys are stored sorted)
        for p, d in e["policies"].items():
            assert d["all_reconciled"] is True and all(len(v) == 30 for v in d["per_trial"].values()), (eid, p)


def test_the_stored_statistics_can_be_recomputed_from_the_stored_trials_and_the_holm_counts_are_consistent(study):
    for fam, n_tests in (("family1_shift_within_trial", 64), ("family2_first_disruption_window_vs_before", 96)):
        f = study[fam]
        assert f["tests"] == len(f["results"]) == n_tests and f["significant"] == sum(1 for x in f["results"] if x["significant"])
        adj = mcstats.holm_adjust([x["p"] for x in f["results"]])
        assert [x["holm_p"] for x in f["results"]] == pytest.approx(adj, abs=1e-12)
        assert all(x["significant"] == (x["holm_p"] < 0.05) for x in f["results"])
    for x in study["family1_shift_within_trial"]["results"]:
        pt = study["experiments"][x["experiment"]]["policies"][x["policy"]]["per_trial"]
        t = mcstats.paired_t_test(zip(pt["conc_hhi_requested"], pt["conc_hhi_accepted"]))
        assert x["mean"] == pytest.approx(t["mean"], abs=1e-12) and x["p"] == pytest.approx(t["p"], rel=1e-9, abs=1e-15)
        assert x["mean"] == pytest.approx(sum(pt["conc_shift_hhi"]) / 30, abs=2e-4)                     # the within-trial shift equals the mean of the stored per-trial shifts


def test_the_cumulative_and_windowed_numbers_are_internally_consistent(study):
    for e in study["experiments"].values():
        for d in e["policies"].values():
            pt = d["per_trial"]
            assert all(0.0 < v <= 1.0 for k in ("conc_hhi_requested", "conc_hhi_accepted", "conc_hhi_received") for v in pt[k])
            assert all(0.0 <= v <= 1.0 for v in pt["rejection_rate"]) and all(a <= b + 1e-9 for a, b in zip(pt["rejection_rate"], pt["unserved_rate"]))
            assert all(1.0 <= v <= 4.0 for v in pt["conc_active_accepted"]) and all(t1 <= t2 + 1e-9 for t1, t2 in zip(pt["conc_top1_accepted"], pt["conc_top2_accepted"]))


def test_the_runner_documents_its_pre_specified_analyses_and_uses_the_frozen_definition():
    src = (pathlib.Path(__file__).resolve().parents[1] / "tools" / "run_concentration_study.py").read_text(encoding="utf-8")
    assert "Pre-specified analyses" in src and "benchmark_ms12" in src and "9000-9029" in src and "benchmark_ms12 as bm" in src
