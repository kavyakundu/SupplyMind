"""PC-58 observation-horizon analysis (engine/recovery_horizon.py).

Expected values are written by hand from the series built in each test (baseline stock 200 and demand 10 a day over days 10-29, so PC-42's stock line is 100; the episode [30, 40) ends on
day 40; a recovery that starts on day d is first observable at cutoff d + 5) or are literal counts; none is computed with the module under test. The production path (PC-42's
`compute_resilience` and PC-52's `recovery.report`, also against a real 120-day simulation) is exercised directly. Each test names the defect it is meant to catch.
"""
import copy

import pytest

from supplymind import benchmark_ms12 as bm
from supplymind.engine import AgentSimulation, Disruption, LaneSpec, NodeSpec
from supplymind.engine import recovery as PC52
from supplymind.engine import recovery_calibration as CAL
from supplymind.engine import recovery_horizon as RH

N = 240
WIN = [{"type": "supplier_outage", "target": "S1", "start": 30, "duration": 10}]            # one episode [30, 40)
CUTS = (120, 150, 180, 240)


def build(post, start=30, dur=10, n=N, srv=None):
    """Days 0-(start-1): stock 200, demand 10, served 10; the window [start, start+dur): stock 0, served 0; then `post` = list of (days, stock) segments (days None = to the end)."""
    inv = [200] * start + [0] * dur
    for days, v in post:
        inv += [v] * ((n - len(inv)) if days is None else days)
    assert len(inv) == n
    served = [10] * start + [0] * dur + [10] * (n - start - dur) if srv is None else srv
    assert len(served) == n
    return {"inventory": inv, "demand": [10] * n, "served": served}


def ep(report, i=0):
    return report["episodes"][i]


# ------------------------------------------------------------------ the boundary of a cutoff ------------------------------------------------------------------------------------------
def test_a_recovery_is_observed_exactly_when_its_fifth_settled_day_is_inside_the_cutoff():
    """Catches an off-by-one at a cutoff boundary (a cutoff that reads one day too many or too few, or a four-day confirmation). Stock is 60 on days 40-129 and 200 from day 130: the
    first settled stretch starts on day 130 (recovery_days 90) and its fifth day is day 134, so it is observable from cutoff 135, not at 134."""
    s = build([(90, 60), (None, 200)])
    r = RH.reports_by_cutoff(s, WIN, (134, 135, 136))
    assert [ep(r[c])["outcome"] for c in (134, 135, 136)] == ["not_recovered", "recovered", "recovered"]
    assert ep(r[134])["recovery_days"] is None and ep(r[135])["recovery_days"] == 90 == ep(r[136])["recovery_days"]
    assert ep(r[134])["censoring"] == "horizon" and ep(r[135])["days_to_confirm"] == 94


def test_the_same_trial_at_the_four_study_cutoffs_recovers_after_the_original_120_day_horizon():
    """Catches a recovery after the original horizon being missed or counted early: the trial above is censored at 120 and recovered at 150, 180 and 240 with the same recovery_days."""
    r = RH.reports_by_cutoff(build([(90, 60), (None, 200)]), WIN, CUTS)
    assert [ep(r[c])["outcome"] for c in CUTS] == ["not_recovered", "recovered", "recovered", "recovered"]
    assert [ep(r[c])["recovery_days"] for c in CUTS] == [None, 90, 90, 90]
    assert ep(r[120])["observation_days"] == 80 and ep(r[240])["observation_days"] == 200      # window after the end (day 40)


@pytest.mark.parametrize("low_days,expect_first", [(10, 0), (90, 1), (120, 2), (170, 3)])
def test_a_recovery_is_attributed_to_the_interval_in_which_it_first_becomes_observable(low_days, expect_first):
    """Catches a trial being credited to the wrong interval. Stock is 60 for `low_days` days after day 40: recovery_days = low_days, observable at 45 + low_days: 55 (within 120), 135
    (120-150), 165 (150-180), 215 (180-240)."""
    r = RH.reports_by_cutoff(build([(low_days, 60), (None, 200)]), WIN, CUTS)
    counts = RH.interval_counts([r])
    want = [0, 0, 0, 0]
    want[expect_first] = 1
    assert counts["recovered_by_interval"] == want and counts["still_unrecovered_at_last_cutoff"] == 0 and counts["unmeasurable"] == 0
    assert RH.interval_index(RH.observable_at(40, low_days), CUTS) == expect_first


def test_recovery_on_the_last_possible_day_of_the_longest_cutoff_and_one_day_later():
    """Catches the 240-day edge: stock rebuilt from day 235 gives a stretch 235-239 (observable at 240); from day 236 the stretch would end on day 240, outside the first 240 days."""
    on = RH.reports_by_cutoff(build([(195, 60), (None, 200)]), WIN, (240,))
    late = RH.reports_by_cutoff(build([(196, 60), (None, 200)]), WIN, (240,))
    assert ep(on[240])["outcome"] == "recovered" and ep(on[240])["recovery_days"] == 195
    assert ep(late[240])["outcome"] == "not_recovered" and ep(late[240])["censoring"] == "horizon"


def test_a_trial_that_never_recovers_stays_censored_at_every_cutoff_including_240():
    """Catches an unrecovered trial being dropped or counted as recovered at the longest cutoff."""
    r = RH.reports_by_cutoff(build([(None, 60)]), WIN, CUTS)
    assert [ep(r[c])["outcome"] for c in CUTS] == ["not_recovered"] * 4 and all(ep(r[c])["censoring"] == "horizon" for c in CUTS)
    c = RH.interval_counts([r])
    assert c["recovered_by_interval"] == [0, 0, 0, 0] and c["still_unrecovered_at_last_cutoff"] == 1 and c["measurable"] == 1 and c["trials"] == 1


# ------------------------------------------------------------------ missing data and baselines ------------------------------------------------------------------------------------------
def test_too_few_pre_disruption_days_is_unmeasurable_at_every_cutoff_and_never_recovered():
    """Catches a fabricated baseline: the episode starts on day 15 (five days after the warm-up)."""
    r = RH.reports_by_cutoff(build([(None, 200)], start=15), [{"type": "supplier_outage", "target": "S1", "start": 15, "duration": 10}], CUTS)
    assert all(ep(r[c])["outcome"] == "unmeasurable" and ep(r[c])["reason"] == "no_pre_disruption_service_baseline" for c in CUTS)
    assert all(ep(r[c])["recovery_days"] is None for c in CUTS)
    c = RH.interval_counts([r])
    assert c["unmeasurable"] == 1 and c["measurable"] == 0 and c["still_unrecovered_at_last_cutoff"] == 0 and c["recovered_total"] == 0


def test_a_missing_stock_series_or_a_missing_stock_value_is_unmeasurable_not_service_only():
    """Catches PC-42's silent service-only fallback leaking into the study: without the stock series PC-52 reports unmeasurable (no stock baseline)."""
    s = build([(None, 200)])
    no_col = {k: v for k, v in s.items() if k != "inventory"}
    holes = dict(s, inventory=[None if d == 50 else x for d, x in enumerate(s["inventory"])])
    for bad in (no_col, holes):
        r = RH.reports_by_cutoff(bad, WIN, CUTS)
        assert all(ep(r[c])["outcome"] == "unmeasurable" and ep(r[c])["reason"] == "no_pre_disruption_stock_baseline" for c in CUTS)


def test_a_series_shorter_than_the_cutoff_is_refused_not_padded():
    """Catches an invented observation: asking for 240 days of a 120-day series."""
    s = build([(None, 200)], n=120)
    with pytest.raises(ValueError):
        RH.report_at(s, WIN, 240)
    assert ep(RH.report_at(s, WIN, 120))["outcome"] == "recovered"


def test_the_service_condition_still_decides_recovery_at_a_long_cutoff():
    """Catches stock-only judgement at longer cutoffs: stock is fine from day 40 but served is 5 of 10 (0.5 < 0.95) until day 139: recovery starts on day 140 (recovery_days 100), observable at 145."""
    srv = [10] * 30 + [0] * 10 + [5] * 100 + [10] * 100
    r = RH.reports_by_cutoff(build([(None, 200)], srv=srv), WIN, CUTS)
    assert [ep(r[c])["outcome"] for c in CUTS] == ["not_recovered", "recovered", "recovered", "recovered"] and ep(r[150])["recovery_days"] == 100
    assert ep(r[150])["binding_condition"] == "service"


# ------------------------------------------------------------------ repeated episodes ------------------------------------------------------------------------------------------------
def test_repeated_episodes_are_judged_separately_with_the_later_one_ending_after_day_120():
    """Catches merging episodes or applying one outcome to both. Windows [30,35) and [100,105); stock 200 on days 35-99 (the first episode recovers at once, recovery_days 0, observable
    at 40); after the second stock is 60 for days 105-140 and 200 from day 141 (recovery_days 36, observable at 146): censored at 120, recovered from cutoff 150."""
    w = [{"type": "supplier_outage", "target": "S1", "start": 30, "duration": 5}, {"type": "supplier_outage", "target": "S1", "start": 100, "duration": 5}]
    inv = [200] * 30 + [0] * 5 + [200] * 65 + [0] * 5 + [60] * 36 + [200] * (N - 141)
    srv = [10] * 30 + [0] * 5 + [10] * 65 + [0] * 5 + [10] * (N - 105)
    s = {"inventory": inv, "demand": [10] * N, "served": srv}
    assert len(inv) == N
    r = RH.reports_by_cutoff(s, w, CUTS)
    assert [ep(r[c], 0)["outcome"] for c in CUTS] == ["recovered"] * 4 and ep(r[120], 0)["recovery_days"] == 0
    assert [ep(r[c], 1)["outcome"] for c in CUTS] == ["not_recovered", "recovered", "recovered", "recovered"] and ep(r[150], 1)["recovery_days"] == 36
    assert RH.interval_counts([r], episode_index=0)["recovered_by_interval"] == [1, 0, 0, 0]
    assert RH.interval_counts([r], episode_index=1)["recovered_by_interval"] == [0, 1, 0, 0]
    assert [r[c]["outcome"] for c in CUTS] == ["not_recovered", "recovered", "recovered", "recovered"]            # the trial is recovered only when every episode is


# ------------------------------------------------------------------ the source series is only read ------------------------------------------------------------------------------------
def test_prefixes_are_identical_across_cutoffs_and_do_not_modify_the_source():
    """Catches a cutoff that reads the wrong days or changes the stored trajectory: every cutoff is the first c days of the same series, deep-copied before and compared after."""
    s = build([(90, 60), (None, 200)])
    before = copy.deepcopy(s)
    for c in CUTS:
        p = RH.prefix(s, c)
        assert all(len(p[k]) == c and list(p[k]) == s[k][:c] for k in s)
        RH.report_at(s, WIN, c)
    assert s == before
    assert RH.prefix(s, 120)["inventory"] == RH.prefix(s, 240)["inventory"][:120]


def test_only_the_three_series_columns_are_read_and_a_missing_required_column_is_refused():
    """Catches a crash (found by the smoke test on real study records) when the stored trial carries other fields such as the seed, and a silently invented column: extra keys are ignored, and a
    series without `demand` or `served` is refused (a missing `inventory` is allowed: PC-52 reports it as unmeasurable)."""
    s = dict(build([(90, 60), (None, 200)]), seed=14000, note="x")
    p = RH.prefix(s, 120)
    assert sorted(p) == ["demand", "inventory", "served"] and all(len(v) == 120 for v in p.values())
    assert RH.report_at(s, WIN, 150) == RH.report_at(build([(90, 60), (None, 200)]), WIN, 150)
    for missing in ("demand", "served"):
        with pytest.raises(ValueError):
            RH.prefix({k: v for k, v in build([(None, 200)]).items() if k != missing}, 120)
    assert sorted(RH.prefix({k: v for k, v in build([(None, 200)]).items() if k != "inventory"}, 120)) == ["demand", "served"]


def test_results_are_deterministic_and_tuples_are_accepted():
    """Catches hidden state or order dependence: the same trajectory in a different cutoff order, twice, and as frozen tuples."""
    s = build([(90, 60), (None, 200)])
    a = RH.reports_by_cutoff(s, WIN, CUTS)
    b = RH.reports_by_cutoff({k: tuple(v) for k, v in s.items()}, WIN, tuple(reversed(CUTS)))
    assert a == {c: b[c] for c in CUTS} and a == RH.reports_by_cutoff(s, WIN, CUTS)


# ------------------------------------------------------------------ interval accounting and PC-52 denominators --------------------------------------------------------------------------
def _six_trials():
    """Hand-built cell: A recovers within 120 (stock low 10 days), B in (120,150] (90 days), C in (150,180] (120 days), D in (180,240] (170 days), E never, F unmeasurable."""
    w_ok = WIN
    ts = [(build([(10, 60), (None, 200)]), w_ok), (build([(90, 60), (None, 200)]), w_ok), (build([(120, 60), (None, 200)]), w_ok),
          (build([(170, 60), (None, 200)]), w_ok), (build([(None, 60)]), w_ok),
          (build([(None, 200)], start=15), [{"type": "supplier_outage", "target": "S1", "start": 15, "duration": 10}])]
    return [RH.reports_by_cutoff(s, w, CUTS) for s, w in ts]


def test_interval_counts_add_up_and_follow_the_hand_attribution():
    """Catches a lost or double-counted trial: 6 trials -> [1, 1, 1, 1] recovered per interval, 1 still unrecovered, 1 unmeasurable, 5 measurable."""
    c = RH.interval_counts(_six_trials())
    assert c["labels"] == ["within_120", "120_to_150", "150_to_180", "180_to_240"]
    assert (c["recovered_by_interval"], c["still_unrecovered_at_last_cutoff"], c["unmeasurable"], c["trials"], c["measurable"], c["recovered_total"]) == ([1, 1, 1, 1], 1, 1, 6, 5, 4)
    assert sum(c["recovered_by_interval"]) + c["still_unrecovered_at_last_cutoff"] + c["unmeasurable"] + c["no_episode"] == c["trials"]


def test_pc52_denominators_at_every_cutoff_are_the_literal_hand_counts():
    """Catches censored trials leaving a denominator or unmeasurable ones entering the recovered / not-recovered counts. PC-52's own aggregate on the same trials: recovered 1 / 2 / 3 / 4,
    not recovered 4 / 3 / 2 / 1, unmeasurable 1, eligible 6 at the cutoffs 120 / 150 / 180 / 240; rates of measurable 0.2 / 0.4 / 0.6 / 0.8, of all eligible 1/6 / 2/6 / 3/6 / 4/6."""
    trials = _six_trials()
    want = {120: (1, 4, 0.2, 0.1667), 150: (2, 3, 0.4, 0.3333), 180: (3, 2, 0.6, 0.5), 240: (4, 1, 0.8, 0.6667)}
    for c, (rec, nrec, r_meas, r_all) in want.items():
        e = PC52.aggregate([t[c] for t in trials])["episodes"][0]
        assert (e["eligible_trials"], e["recovered"], e["not_recovered"], e["unmeasurable"], e["measurable_trials"]) == (6, rec, nrec, 1, rec + nrec)
        assert (e["recovery_rate_of_measurable"], e["recovery_rate_of_all_eligible"]) == (r_meas, r_all)


def test_incidence_grid_and_durations_use_the_cutoff_specific_window():
    """Catches the original 30-day window leaking into longer cutoffs: at cutoff 120 the observation window is 80 days (all of 0 / 5 / 10 / 20 / 30 observable), recovered-only durations are
    from the recovered trials only: A 10 days -> mean 10 at cutoff 120 (n = 1), and 10, 90 -> mean 50 at cutoff 150 (n = 2)."""
    trials = _six_trials()
    e120 = PC52.aggregate([t[120] for t in trials])["episodes"][0]
    e150 = PC52.aggregate([t[150] for t in trials])["episodes"][0]
    assert e120["observation_days"] == 80 and sorted(e120["recovery_by_day"], key=int) == ["0", "5", "10", "20", "30"]
    assert (e120["recovered_days"]["n"], e120["recovered_days"]["mean"]) == (1, 10.0) and (e150["recovered_days"]["n"], e150["recovered_days"]["mean"]) == (2, 50.0)
    assert e120["recovery_by_day"]["10"]["recovered_within"] == 1 and e120["recovery_by_day"]["5"]["recovered_within"] == 0


def test_observability_and_interval_index_hand_values():
    """Catches the confirmation offset (five days, not four) and the boundary operator of the interval lookup: (end 70, days 28) -> 103; (40, 90) -> 135; boundaries 120 / 121 / 150 / 151 / 180 / 240 / 241."""
    assert RH.observable_at(70, 28) == 103 and RH.observable_at(40, 90) == 135 and RH.observable_at(40, 0) == 45
    assert [RH.interval_index(x, CUTS) for x in (103, 120, 121, 150, 151, 180, 181, 240, 241)] == [0, 0, 1, 1, 2, 2, 3, 3, None]


# ------------------------------------------------------------------ consistency checks ------------------------------------------------------------------------------------------------
def test_consistency_check_accepts_consistent_trials_and_rejects_each_kind_of_inconsistency():
    """Catches a consistency check that cannot fail: every hand-built trial is consistent; four hand-made inconsistent reports are each rejected for the right reason."""
    assert all(RH.check_consistency(t) == [] for t in _six_trials())

    def rep(outcome, days=None, end=40):
        return {"episodes": [{"index": 0, "outcome": outcome, "recovery_days": days, "end": end}]}
    cuts = CUTS
    def problems(a, b, c, d):
        return RH.check_consistency({120: a, 150: b, 180: c, 240: d}, cuts)
    p1 = problems(rep("recovered", 10), rep("not_recovered"), rep("not_recovered"), rep("not_recovered"))
    assert p1 == ["recovered at 120 but not_recovered at 150", "recovered at 120 but not_recovered at 180", "recovered at 120 but not_recovered at 240"]
    p2 = problems(rep("not_recovered"), rep("recovered", 90), rep("recovered", 91), rep("recovered", 90))
    assert p2 == ["recovery_days changes with the cutoff"]
    p3 = problems(rep("unmeasurable"), rep("not_recovered"), rep("not_recovered"), rep("not_recovered"))
    assert p3 == ["measurability changes with the cutoff"]
    p4 = problems(rep("not_recovered"), rep("not_recovered"), rep("recovered", 90), rep("recovered", 90))          # end 40 + 90 + 5 = 135 is observable at 150 (index 1), not first at 180
    assert len(p4) == 1 and "says index 1" in p4[0]


# ------------------------------------------------------------------ the unrecovered at the longest cutoff ------------------------------------------------------------------------------
def test_late_state_of_a_trial_that_is_still_unrecovered_at_240():
    """Catches a wrong description of the last 30 days. Three trials, all unrecovered at 240, baseline 200 (50 % = 100): stock 60 throughout and service fine -> ratio 0.3, 'service met, stock
    below half'; stock alternating 150 / 60 (mean 105, ratio 0.525, never five days at 100 or more) -> 'at or above half'; service degraded on day 230 -> 'service unmet'."""
    W = [(30, 10)]
    low = build([(None, 60)])
    st = RH.late_state(low, W, 240)
    assert st["category"] == "service_met_stock_below_half" and st["stock_ratio"] == pytest.approx(0.3, abs=1e-12) and st["service_condition_unmet"] is False
    alt = build([(None, 60)])
    alt["inventory"] = alt["inventory"][:40] + [150 if d % 2 == 0 else 60 for d in range(40, N)]
    assert ep(RH.report_at(alt, WIN, 240))["outcome"] == "not_recovered"
    assert RH.late_state(alt, W, 240)["category"] == "service_met_stock_at_or_above_half" and RH.late_state(alt, W, 240)["stock_ratio"] == pytest.approx(0.525, abs=1e-12)
    bad = build([(None, 60)])
    bad["served"][230] = 5
    assert RH.late_state(bad, W, 240)["category"] == "service_unmet"
    assert RH.late_state(build([(None, 200)], start=15), [(15, 10)], 240) is None                  # unmeasurable baseline: no description


# ------------------------------------------------------------------ the production path on a real run ---------------------------------------------------------------------------------
def _simulate(exp_id, policy, seed, horizon):
    exp = next(e for e in bm.EXPERIMENTS if e["id"] == exp_id)
    net = bm.network(exp["network"])
    sim = AgentSimulation([NodeSpec.from_dict(n) for n in net["nodes"]], [LaneSpec.from_dict(l) for l in net["lanes"]], horizon, seed,
                          [Disruption.from_dict(d) for d in exp["disruptions"]], {"engine": "agent", **bm.POLICIES[policy]})
    res = sim.run()
    ts = res["timeseries"]
    return exp, {"inventory": [t["inventory"] for t in ts], "demand": [t["demand"] for t in ts], "served": [t["served"] for t in ts]}, res


@pytest.mark.parametrize("exp_id,policy", [("D", "shared"), ("B", "role"), ("F", "diversified")])
def test_a_240_day_run_reproduces_the_120_day_run_and_the_derived_120_day_outcome_is_the_frozen_one(exp_id, policy):
    """Catches any horizon dependence of the engine and any difference between a derived cutoff and a real shorter run: the first 120 days of the 240-day trajectory equal the 120-day run
    value for value, and the PC-52 report derived at cutoff 120 equals the report the 120-day run produced itself."""
    exp, s240, _ = _simulate(exp_id, policy, 14950, 240)
    _, s120, res120 = _simulate(exp_id, policy, 14950, 120)
    assert all(len(s240[k]) == 240 and s240[k][:120] == s120[k] for k in s240)
    assert RH.report_at(s240, exp["disruptions"], 120) == res120["metrics"]["recovery"]
    # the separate instrument (PC-57) and the production path agree at every cutoff of this real run
    win = [(d["start"], d["duration"]) for d in exp["disruptions"]]
    for c in CUTS:
        prod = RH.report_at(s240, exp["disruptions"], c)
        mine = CAL.to_report(CAL.evaluate({k: v[:c] for k, v in s240.items()}, c, win, 0.5))
        assert [(x["outcome"], x["recovery_days"], x["censoring"], x["binding_condition"]) for x in prod["episodes"]] == [(x["outcome"], x["recovery_days"], x["censoring"], x["binding_condition"]) for x in mine["episodes"]]
    assert RH.check_consistency(RH.reports_by_cutoff(s240, exp["disruptions"], CUTS)) == []
