"""PC-58 horizon study (tools/run_recovery_horizon_study.py): the committed result file is immutable evidence from ONE run on the frozen benchmark v1.2.0 with fresh seeds 14000-14029 and a
horizon of 240 days. Dimensions counted from the stored records, integrity, reconciliation of every cell, recomputation of the stored analysis, an independent plain-loop recomputation of selected
cells at every cutoff, the original observation windows against PC-52's stored study, and that no earlier file was touched."""
import hashlib
import importlib.util
import json
import pathlib

import pytest

from supplymind import benchmark as B
from supplymind import benchmark_ms as M10
from supplymind import benchmark_ms11 as M11
from supplymind import benchmark_ms12 as M12
from supplymind import mcstats

ROOT = pathlib.Path(__file__).resolve().parents[2]
DOCS = ROOT / "docs"
FILE = DOCS / "recovery_horizon_study_v1.2_seeds14000.json"
DIGEST = "7e11cb0d44e2fa37"                                           # pinned when the study finished
SEEDS = [14000 + i for i in range(30)]
EXPS = ["B", "C", "D", "E", "F", "H"]
POLICIES = ["shared", "single", "primary_backup", "diversified", "cost", "reliability", "risk_aware", "role"]
CUTS = [120, 150, 180, 240]


@pytest.fixture(scope="module")
def study():
    return json.loads(FILE.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def tool():
    spec = importlib.util.spec_from_file_location("run_recovery_horizon_study", ROOT / "backend" / "tools" / "run_recovery_horizon_study.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_the_result_file_is_pinned_and_belongs_to_the_frozen_v120_definition(study):
    assert hashlib.sha256(FILE.read_bytes()).hexdigest()[:16] == DIGEST, "the study result was modified"
    assert study["benchmark"] == {"id": "multi_supplier_benchmark_v1_2", "version": "1.2.0", "definition_hash": "2208aec9ceb82e3f", "original_horizon": 120} and M12.definition_hash() == "2208aec9ceb82e3f"
    assert study["seeds"] == SEEDS and study["engine"] == "agent" and study["horizon"] == 240 and study["cutoffs"] == CUTS


def test_the_study_seeds_are_disjoint_from_every_earlier_set_and_from_every_seed_in_every_result_file(study):
    taken = set(B.SEEDS) | set(range(2000, 2030)) | set(M10.DEVELOPMENT_SEEDS) | set(M10.VALIDATION_SEEDS) | set(M11.DEVELOPMENT_SEEDS) | set(M11.VALIDATION_SEEDS) \
        | set(M12.DEVELOPMENT_SEEDS) | set(M12.VALIDATION_SEEDS) | {s for lo in (9000, 10000, 11000, 12000, 13000) for s in range(lo, lo + 30)}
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
    assert stored >= set(range(13000, 13030)) and stored.isdisjoint(SEEDS)           # the scan really found the earlier studies' seeds (a later study may add larger ones), and none is shared


def test_no_earlier_result_file_was_touched_and_there_is_exactly_one_horizon_study_file():
    for name, digest in (("ms_benchmark_development_v1.2.0.json", "ff3fa9ec15fc1f8f"), ("ms_benchmark_validation_v1.2.0.json", "0126699b5f226254"),
                         ("ms_benchmark_development_v1.1.0.json", "adc8c1a3397fda73"), ("ms_benchmark_validation_v1.1.0.json", "284be8776d1b7b9f"),
                         ("concentration_study_v1.2_seeds9000.json", "d15e708858b9b8ac"), ("recovery_study_v1.2_seeds10000.json", "7190bbd163543a65"),
                         ("intent_study_v1.2_seeds11000.json", "5a5ac9bc56645a1b"), ("intent_sensitivity_study_v1.2_seeds12000.json", "034bb18389f8ea9a"),
                         ("recovery_calibration_study_v1.2_seeds13000.json", "80668c2a257734d4")):
        assert hashlib.sha256((DOCS / name).read_bytes()).hexdigest()[:16] == digest, name
    assert sorted(p.name for p in DOCS.glob("recovery_horizon_study_*.json")) == ["recovery_horizon_study_v1.2_seeds14000.json"]


def test_the_stored_dimensions_are_exactly_six_experiments_by_eight_policies_by_thirty_seeds_of_240_days(study):
    """Counts the stored records: 6 x 8 x 30 = 1,440 runs, 48 cells, 240 daily values per series; 96 control pairs (2 seeds in each of the 48 arms) are separate from the 1,440."""
    assert sorted(study["experiments"]) == EXPS and 6 * 8 * 30 == 1440
    runs = 0
    for e in study["experiments"].values():
        assert sorted(e["policies"]) == sorted(POLICIES) and len(e["policies"]) == 8
        for d in e["policies"].values():
            assert [t["seed"] for t in d["trials"]] == SEEDS
            for t in d["trials"]:
                assert len(t["inventory"]) == len(t["demand"]) == len(t["served"]) == 240
                runs += 1
    assert runs == 1440 == study["integrity"]["runs"]
    c = study["integrity"]["controls"]
    assert c["pairs"] == 96 == 6 * 8 * 2 and c["determinism_identical"] == c["prefix_identical"] == c["derived_120_equals_own_120_report"] == 96 and c["mismatches"] == []


def test_the_original_observation_windows_equal_the_ones_in_pc52s_stored_study(study):
    """The windows are computed from the stored disruption schedules by a plain loop and compared with the windows PC-52 stored for its own seeds."""
    old = json.loads((DOCS / "recovery_study_v1.2_seeds10000.json").read_text(encoding="utf-8"))
    for eid, e in study["experiments"].items():
        ws = sorted((d["start"], d["start"] + d["duration"]) for d in e["disruptions"])
        end = ws[0][1]
        for s, en in ws[1:]:
            assert s <= end                                        # one merged episode in every experiment
            end = max(end, en)
        assert 120 - end == old["experiments"][eid]["policies"]["shared"]["aggregate"]["episodes"][0]["observation_days"]
        for c in CUTS:
            assert study["analysis"]["cells"][eid]["shared"]["by_cutoff"][str(c)]["observation_days"] == c - end
    assert {e: 120 - max(d["start"] + d["duration"] for d in study["experiments"][e]["disruptions"]) for e in EXPS} == {"B": 30, "C": 30, "D": 50, "E": 43, "F": 50, "H": 60}


def test_the_production_path_equals_the_separate_instrument_at_every_cutoff_of_every_trial(study):
    c = study["integrity"]["production_vs_instrument"]
    assert c["trials"] == 1440 and c["comparisons"] == 5760 == 1440 * 4 and c["equal"] == 5760 and c["all_equal"] is True and c["mismatches"] == []


def test_every_trial_is_consistent_across_cutoffs(study):
    """I2 / I3 counted on all 1,440 trials: no recovery lost at a longer cutoff, the same recovery_days, measurability constant, first observable cutoff = end + days + 5."""
    assert study["analysis"]["consistency_problems"] == 0
    n = 0
    for eid, ps in study["analysis"]["trial_outcomes"].items():
        for p, trials in ps.items():
            for t in trials:
                first = None
                for c in CUTS:
                    o = t[str(c)]
                    if o["outcome"] == "recovered":
                        first = c if first is None else first
                        assert o["recovery_days"] == t[str(first)]["recovery_days"]
                    else:
                        assert first is None                          # never unrecovered after a recovery
                n += 1
    assert n == 1440


def test_the_stored_analysis_can_be_recomputed_from_the_stored_daily_series(study, tool):
    """Recomputation by the production analysis code (NOT an independent check: see the plain-loop recomputation below)."""
    again = tool.analyze(study)
    assert json.loads(json.dumps(again, sort_keys=True)) == json.loads(json.dumps(study["analysis"], sort_keys=True))


def _plain(series, windows, c):
    """A deliberately plain re-implementation (loops only, no module code): (recovered?, recovery_days) of the single merged episode observed for the first c days."""
    ws = sorted((s, s + d) for s, d in windows)
    s0, end_raw = ws[0]
    for s, e in ws[1:]:
        end_raw = max(end_raw, e)
    inv, dem, srv = series["inventory"], series["demand"], series["served"]
    n = s0 - 10
    sref = sum(inv[10:s0]) / n
    fref = sum(srv[10:s0]) / sum(dem[10:s0])
    theta = max(0.0, fref - 0.05)
    end = min(c, end_raw)
    if end_raw >= c or c - end < 5:
        return False, None
    for d in range(end, c - 5 + 1):
        if all((not (dem[x] > 0 and srv[x] / dem[x] < theta)) and not (inv[x] < 0.5 * sref) for x in range(d, d + 5)):
            return True, d - end
    return False, None


def test_selected_cells_equal_a_plain_loop_recomputation_at_every_cutoff(study):
    for eid, pol in (("B", "shared"), ("C", "single"), ("D", "diversified"), ("F", "risk_aware"), ("H", "role"), ("E", "cost")):
        exp = study["experiments"][eid]
        win = [(d["start"], d["duration"]) for d in exp["disruptions"]]
        trials = exp["policies"][pol]["trials"]
        for c in CUTS:
            res = [_plain(t, win, c) for t in trials]
            days = [d for ok, d in res if ok]
            cell = study["analysis"]["cells"][eid][pol]["by_cutoff"][str(c)]
            assert cell["recovered"] == len(days) and cell["not_recovered"] == 30 - len(days) and cell["unmeasurable"] == 0, (eid, pol, c)
            assert cell["recovered_days"]["n"] == len(days)
            if days:
                assert cell["recovered_days"]["mean"] == pytest.approx(sum(days) / len(days), abs=1e-4)
        iv = study["analysis"]["cells"][eid][pol]["intervals"]
        firsts = []
        for t in trials:
            hit = next((i for i, c in enumerate(CUTS) if _plain(t, win, c)[0]), None)
            firsts.append(hit)
        assert iv["recovered_by_interval"] == [sum(1 for h in firsts if h == i) for i in range(4)] and iv["still_unrecovered_at_last_cutoff"] == sum(1 for h in firsts if h is None)


def test_cell_counts_reconcile_at_every_cutoff_and_across_the_intervals(study):
    """PC-52 denominators and the four periods: eligible = recovered + not recovered + unmeasurable = 30; the periods plus 'still unrecovered' add up to the measurable trials; the recovered count at
    each cutoff equals the cumulative periods; the incidence curve never decreases."""
    n = 0
    for eid, ps in study["analysis"]["cells"].items():
        for p, cell in ps.items():
            iv = cell["intervals"]
            assert iv["trials"] == 30 and sum(iv["recovered_by_interval"]) + iv["still_unrecovered_at_last_cutoff"] == iv["measurable"] == 30 - iv["unmeasurable"]
            running = 0
            for k, c in enumerate(CUTS):
                a = cell["by_cutoff"][str(c)]
                running += iv["recovered_by_interval"][k]
                assert a["eligible_trials"] == a["recovered"] + a["not_recovered"] + a["unmeasurable"] == 30
                assert a["recovered"] == running and a["measurable_trials"] == a["recovered"] + a["not_recovered"]
                if a["measurable_trials"]:
                    assert a["recovery_rate_of_measurable"] == pytest.approx(a["recovered"] / a["measurable_trials"], abs=5e-5)
                shares = [a["recovery_by_day"][k2]["recovered_within"] for k2 in sorted(a["recovery_by_day"], key=int)]
                assert shares == sorted(shares) and (not shares or shares[-1] <= a["recovered"])
            assert cell["unrecovered_at_longest"]["count"] == iv["still_unrecovered_at_last_cutoff"]
            n += 1
    assert n == 48
    t = study["analysis"]["totals"]
    assert sum(t["recovered_by_interval"]) + t["still_unrecovered_at_longest"] + t["unmeasurable"] == t["trials"] == 1440


def test_the_families_and_the_classification_follow_the_stated_rules(study, tool):
    fams = study["analysis"]["families"]
    assert set(fams) == {"120", "150", "180", "240"}
    for c, f in fams.items():
        assert f["comparisons"] == 42 and len(f["rows"]) == 42
        assert f["tests_run"] == sum(1 for r in f["rows"] if r["only_shared_recovered"] + r["only_policy_recovered"] >= 10)
        run = [r for r in f["rows"] if r["p"] is not None]
        assert [r["holm_p"] for r in run] == pytest.approx(mcstats.holm_adjust([r["p"] for r in run]), abs=1e-12)
        assert all(r["both_recovered"] + r["only_shared_recovered"] + r["only_policy_recovered"] + r["neither_recovered"] + r["skipped_pairs"] == r["pairs"] for r in f["rows"])
    cls = study["analysis"]["classification"]
    assert sum(cls["counts"].values()) == 42
    for row in cls["rows"]:
        assert row["classification"] == tool.classify([row["statuses"][str(c)] for c in CUTS])
    assert tool.classify(["not_tested"] * 4) == "descriptive only" and tool.classify(["tested_not_supported"] * 4) == "robust to the cutoff" and tool.classify(["supported_less"] * 4) == "robust to the cutoff"
    assert tool.classify(["supported_less", "tested_not_supported", "tested_not_supported", "supported_less"]) == "cutoff-sensitive"
    assert tool.classify(["not_tested", "tested_not_supported", "not_tested", "tested_not_supported"]) == "descriptive only"


def test_the_rise_of_at_least_ten_points_is_recomputed_from_the_stored_rates(study):
    rows = study["analysis"]["recovery_beyond_original_window"]["rows"]
    assert len(rows) == 48 and study["analysis"]["recovery_beyond_original_window"]["of"] == 48
    n = 0
    for r in rows:
        c = study["analysis"]["cells"][r["experiment"]][r["policy"]]["by_cutoff"]
        assert r["rate_120"] == c["120"]["recovery_rate_of_measurable"] and r["rate_240"] == c["240"]["recovery_rate_of_measurable"]
        assert r["rise_at_least_0.10"] == (round(r["rate_240"] - r["rate_120"], 12) >= 0.10)
        n += int(r["rise_at_least_0.10"])
    assert n == study["analysis"]["recovery_beyond_original_window"]["cells_with_rise_at_least_0.10"]


def test_the_runner_documents_its_pre_specified_plan():
    src = (ROOT / "backend" / "tools" / "run_recovery_horizon_study.py").read_text(encoding="utf-8")
    assert "PRE-SPECIFIED" in src and "14000-14029" in src and "benchmark_ms12 as bm" in src and "1,440 runs" in src and "not extended whatever the result" in src


def test_cited_paired_duration_differences_equal_a_plain_loop_recomputation(study):
    """The duration differences quoted in the methodology (policy minus shared, days, over the pairs in which BOTH recovered by cutoff 240; PC-52's guard allows them because the recovery
    proportions are equal or nearly so) are recomputed with the plain loop and compared with the literal values written in the document."""
    cited = {("B", "role"): (30, -13.6667), ("C", "role"): (30, -12.6667), ("H", "role"): (30, -17.3333), ("D", "risk_aware"): (30, 7.0333), ("D", "diversified"): (30, 5.5), ("F", "cost"): (28, 26.4643)}
    for (eid, pol), (n_want, mean_want) in cited.items():
        exp = study["experiments"][eid]
        win = [(d["start"], d["duration"]) for d in exp["disruptions"]]
        diffs = []
        for ts, tp in zip(exp["policies"]["shared"]["trials"], exp["policies"][pol]["trials"]):
            (ok_s, ds), (ok_p, dp) = _plain(ts, win, 240), _plain(tp, win, 240)
            if ok_s and ok_p:
                diffs.append(dp - ds)
        assert len(diffs) == n_want and round(sum(diffs) / len(diffs), 4) == mean_want, (eid, pol)


def test_the_cited_service_baseline_figures_of_the_unrecovered_single_source_trials(study):
    """Exploratory figures quoted in the methodology (single-source trials still unrecovered at 240, recomputed with plain loops from the stored series): 146 trials; mean baseline fill 0.884 (days
    10 up to the disruption), fill 0.962 in days 10-19, 0.806 in days 20-29 and 0.535 in days 210-239; no trial within 0.05 of its baseline."""
    def fill(s, a, b):
        return sum(s["served"][a:b]) / sum(s["demand"][a:b])
    rows = []
    for eid in EXPS:
        exp = study["experiments"][eid]
        first = min(d["start"] for d in exp["disruptions"])
        win = [(d["start"], d["duration"]) for d in exp["disruptions"]]
        for t in exp["policies"]["single"]["trials"]:
            if not _plain(t, win, 240)[0]:
                rows.append((fill(t, 10, first), fill(t, 10, 20), fill(t, 20, 30), fill(t, 210, 240)))
    n = len(rows)
    assert n == 146
    got = [round(sum(r[i] for r in rows) / n, 3) for i in range(4)]
    assert got == [0.884, 0.962, 0.806, 0.535]
    assert sum(1 for r in rows if r[0] - r[3] < 0.05) == 0
