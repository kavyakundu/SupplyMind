"""PC-52 descriptive study (tools/run_recovery_study.py): the committed result file is immutable evidence from ONE run on the frozen benchmark v1.2.0 with fresh seeds 10000-10029.
These tests check its integrity, that every trial is accounted for, that the stored statistics can be recomputed from the stored trials, and that no earlier file was touched."""
import hashlib
import json
import pathlib

import pytest

from supplymind import benchmark as B
from supplymind import benchmark_ms as M10
from supplymind import benchmark_ms11 as M11
from supplymind import benchmark_ms12 as M12
from supplymind import mcstats
from supplymind.engine import recovery as R

DOCS = pathlib.Path(__file__).resolve().parents[2] / "docs"
FILE = DOCS / "recovery_study_v1.2_seeds10000.json"
DIGEST = "7190bbd163543a65"                                  # pinned when the study finished
SEEDS = [10000 + i for i in range(30)]
POLICIES = {"shared", "single", "primary_backup", "diversified", "cost", "reliability", "risk_aware", "role"}


@pytest.fixture(scope="module")
def study():
    return json.loads(FILE.read_text(encoding="utf-8"))


def test_the_result_file_is_pinned_and_belongs_to_the_frozen_v120_definition(study):
    assert hashlib.sha256(FILE.read_bytes()).hexdigest()[:16] == DIGEST, "the study result was modified"
    assert study["benchmark"] == {"id": "multi_supplier_benchmark_v1_2", "version": "1.2.0", "definition_hash": "2208aec9ceb82e3f"} and M12.definition_hash() == "2208aec9ceb82e3f"
    assert study["seeds"] == SEEDS and study["engine"] == "agent"


def test_the_study_seeds_are_disjoint_from_every_earlier_set_including_the_concentration_study(study):
    taken = set(B.SEEDS) | set(range(2000, 2030)) | set(M10.DEVELOPMENT_SEEDS) | set(M10.VALIDATION_SEEDS) | set(M11.DEVELOPMENT_SEEDS) | set(M11.VALIDATION_SEEDS) \
        | set(M12.DEVELOPMENT_SEEDS) | set(M12.VALIDATION_SEEDS) | set(range(9000, 9030))
    assert taken.isdisjoint(SEEDS) and taken.isdisjoint(study["seeds"])


def test_no_earlier_result_file_was_touched_and_there_is_exactly_one_study_file():
    for name, digest in (("ms_benchmark_development_v1.2.0.json", "ff3fa9ec15fc1f8f"), ("ms_benchmark_validation_v1.2.0.json", "0126699b5f226254"),
                         ("ms_benchmark_development_v1.1.0.json", "adc8c1a3397fda73"), ("ms_benchmark_validation_v1.1.0.json", "284be8776d1b7b9f"),
                         ("concentration_study_v1.2_seeds9000.json", "d15e708858b9b8ac")):
        assert hashlib.sha256((DOCS / name).read_bytes()).hexdigest()[:16] == digest, name
    assert sorted(p.name for p in DOCS.glob("recovery_study_*.json")) == ["recovery_study_v1.2_seeds10000.json"]        # one run: no alternatives kept or hidden


def test_every_trial_is_accounted_for_in_every_arm(study):
    assert set(study["experiments"]) == set("BCDEFH")                          # the disrupted experiments only: A, G and I have nothing to recover from
    for eid, e in study["experiments"].items():
        assert set(e["policies"]) == POLICIES, eid
        for p, d in e["policies"].items():
            a, t = d["aggregate"], d["trials"]
            assert len(t) == 30 and [x["seed"] for x in t] == SEEDS and a["trials"] == 30 and a["trials_without_recovery_record"] == 0 and a["trials_not_applicable"] == 0
            ep = a["episodes"][0]
            assert ep["eligible_trials"] == 30 == ep["recovered"] + ep["not_recovered"] + ep["unmeasurable"], (eid, p)              # nobody dropped
            assert ep["measurable_trials"] == ep["recovered"] + ep["not_recovered"]
            assert sum(ep["not_recovered_censoring"].values()) == ep["not_recovered"] and sum(ep["unmeasurable_reasons"].values()) == ep["unmeasurable"]
            if ep["recovered"] == 0:                                                                                              # no recovery: no duration, not zero
                assert ep["recovered_days"]["mean"] is None and ep["recovered_days"]["median"] is None and ep["recovery_rate_of_measurable"] == 0.0


def test_the_stored_aggregates_can_be_recomputed_from_the_stored_trials(study):
    for e in study["experiments"].values():
        for d in e["policies"].values():
            reports = [{"applicable": True, "outcome": t["outcome"], "episodes": t["episodes"]} for t in d["trials"]]
            assert R.aggregate(reports) == d["aggregate"]
    for e in study["experiments"].values():
        for p in POLICIES - {"shared"}:
            sh = [{"applicable": True, "outcome": t["outcome"], "episodes": t["episodes"]} for t in e["policies"]["shared"]["trials"]]
            pol = [{"applicable": True, "outcome": t["outcome"], "episodes": t["episodes"]} for t in e["policies"][p]["trials"]]
            assert R.compare(sh, pol) == e["comparisons_vs_shared"][p]


def test_the_holm_family_is_consistent_and_only_includes_tests_with_enough_discordant_pairs(study):
    f = study["family1_recovery_proportion_vs_shared"]
    assert f["comparisons_total"] == 42 and f["tests_run"] == len(f["results"]) and f["tests_run"] + f["tests_not_run_for_lack_of_discordant_pairs"] == 42
    assert f["significant"] == sum(1 for x in f["results"] if x["significant"])
    assert all(x["only_shared_recovered"] + x["only_policy_recovered"] >= 10 for x in f["results"])
    assert [x["holm_p"] for x in f["results"]] == pytest.approx(mcstats.holm_adjust([x["p"] for x in f["results"]]), abs=1e-12)
    assert all(x["significant"] == (x["holm_p"] < 0.05) for x in f["results"])


def test_every_comparison_states_whether_durations_may_be_compared(study):
    n_valid = n_invalid = 0
    for e in study["experiments"].values():
        for cs in e["comparisons_vs_shared"].values():
            for c in cs:
                assert c["duration_comparison_valid"] in (True, False)
                if c["duration_comparison_valid"]:
                    n_valid += 1
                    assert c["rate_gap_abs"] < 0.10 and c["both_recovered"] >= 10 and c["duration_comparison_note"] is None
                else:
                    n_invalid += 1
                    assert c["duration_comparison_note"]
                assert c["recovered_only_n_first"] is not None and c["recovered_only_n_second"] is not None                    # recovered-only means always come with their n
    assert n_valid > 0 and n_invalid > n_valid                                                                                # most pairs have materially different recovery rates


def test_the_runner_documents_its_pre_specified_plan_and_uses_the_frozen_definition():
    src = (pathlib.Path(__file__).resolve().parents[1] / "tools" / "run_recovery_study.py").read_text(encoding="utf-8")
    assert "Pre-specified reporting" in src and "benchmark_ms12 as bm" in src and "10000-10029" in src and "AGENT engine only" in src
