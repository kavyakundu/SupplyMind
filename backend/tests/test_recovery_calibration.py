"""PC-57 recovery stock-threshold calibration instrument (engine/recovery_calibration.py).

Every expected value below is written by hand from the series built in the test (baseline stock 200, so 25 / 50 / 75 / 100 % are 50 / 100 / 150 / 200; demand 10 a day) or comes from a
separate calculation (Wilson bounds solved from their definition, exact binomial enumeration); none is computed with the module under test. The two cross-checks against the PRODUCTION
rule (PC-42's `compute_resilience`, also with its threshold patched to 25 / 75 / 100 %) use a real simulation. Each test names the defect it is meant to catch.
"""
import copy
import random

import pytest

from supplymind import benchmark_ms12 as bm
from supplymind.engine import AgentSimulation, Disruption, LaneSpec, NodeSpec
from supplymind.engine import metrics as PC42
from supplymind.engine import recovery as PC52
from supplymind.engine import recovery_calibration as C

H = 60


def build(post_inv=200, post_srv=10, pre_inv=200, horizon=H, start=30, dur=10, window_inv=0, window_srv=0):
    """Daily series: days 0-29 stock `pre_inv`, demand 10, served 10; the disruption window [start, start+dur) is `window_inv` / `window_srv`; later days follow `post_inv` / `post_srv`
    (a number, or a list for the days after the window). Demand is always 10."""
    end = start + dur
    n_after = horizon - end
    inv = [pre_inv] * start + [window_inv] * dur + (list(post_inv) if isinstance(post_inv, (list, tuple)) else [post_inv] * n_after)
    srv = [10] * start + [window_srv] * dur + (list(post_srv) if isinstance(post_srv, (list, tuple)) else [post_srv] * n_after)
    assert len(inv) == len(srv) == horizon
    return {"inventory": inv, "demand": [10] * horizon, "served": srv}


def ep0(res):
    return res["episodes"][0]


W = [(30, 10)]                                    # one episode [30, 40): the search runs over d = 40 ... 55


# ---------------------------------------------------------------- exact thresholds, on / below / above -----------------------------------------------------------------------
@pytest.mark.parametrize("fraction,at,below", [(0.25, 50, 49), (0.5, 100, 99), (0.75, 150, 149), (1.0, 200, 199)])
def test_a_stock_exactly_on_the_threshold_is_not_depleted_and_one_unit_below_is(fraction, at, below):
    """Catches a wrong threshold value, a `<=` instead of `<`, and a shifted boundary (baseline 200: thresholds 50 / 100 / 150 / 200)."""
    ok = C.evaluate(build(post_inv=at), H, W, fraction)
    bad = C.evaluate(build(post_inv=below), H, W, fraction)
    assert ep0(ok)["outcome"] == "recovered" and ep0(ok)["recovery_days"] == 0
    assert ep0(bad)["outcome"] == "not_recovered" and ep0(bad)["stock_day"] is None and ep0(bad)["combined_day"] is None
    assert ep0(bad)["service_day"] == 0                                        # service is fine: only the stock condition fails


def test_the_same_stock_level_passes_or_fails_by_the_threshold():
    """Catches the four thresholds being mixed up: stock 120 of a baseline 200 (60 %) passes 25 % and 50 % but not 75 % and 100 %."""
    s = build(post_inv=120)
    got = {f: ep0(C.evaluate(s, H, W, f))["outcome"] for f in (0.25, 0.5, 0.75, 1.0)}
    assert got == {0.25: "recovered", 0.5: "recovered", 0.75: "not_recovered", 1.0: "not_recovered"}


def test_a_ramp_recovers_at_the_day_a_five_day_stretch_above_the_threshold_begins():
    """Catches an off-by-one in the settled stretch. Stock 60 on days 40-44, then 120: T25 (>= 50) settled from day 40 -> 0; T50 (>= 100) from day 45 -> 5; T75 (>= 150) never."""
    s = build(post_inv=[60] * 5 + [120] * 15)
    assert [ep0(C.evaluate(s, H, W, f))["stock_day"] for f in (0.25, 0.5, 0.75)] == [0, 5, None]
    r = ep0(C.evaluate(s, H, W, 0.5))
    assert (r["service_day"], r["stock_day"], r["combined_day"], r["recovery_days"], r["binding_condition"]) == (0, 5, 5, 5, "stock")


# ---------------------------------------------------------------- baselines: different, and the same normalised stock ----------------------------------------------------------
def test_equal_normalised_stock_gives_equal_outcomes_whatever_the_absolute_stock():
    """Catches an absolute (not baseline-relative) comparison: baseline 200 with stock 100 and baseline 400 with stock 200 are both exactly 50 %."""
    a = build(pre_inv=200, post_inv=100)
    b = build(pre_inv=400, post_inv=200)
    for f, want in ((0.25, "recovered"), (0.5, "recovered"), (0.75, "not_recovered")):
        assert ep0(C.evaluate(a, H, W, f))["outcome"] == ep0(C.evaluate(b, H, W, f))["outcome"] == want


def test_equal_absolute_stock_with_different_baselines_gives_different_outcomes():
    """Catches ignoring the baseline: stock 100 is 50 % of 200 (passes T50) but 25 % of 400 (fails T50, passes T25 exactly)."""
    low = build(pre_inv=200, post_inv=100)
    high = build(pre_inv=400, post_inv=100)
    assert ep0(C.evaluate(low, H, W, 0.5))["outcome"] == "recovered"
    assert ep0(C.evaluate(high, H, W, 0.5))["outcome"] == "not_recovered"
    assert ep0(C.evaluate(high, H, W, 0.25))["outcome"] == "recovered"


def test_a_common_reference_replaces_the_own_baseline():
    """Catches the CR50 reference being ignored: own baseline 400 would need 200, the common reference 200 needs only 100."""
    high = build(pre_inv=400, post_inv=100)
    assert ep0(C.evaluate(high, H, W, 0.5))["outcome"] == "not_recovered"
    assert ep0(C.evaluate(high, H, W, 0.5, stock_reference=200.0))["outcome"] == "recovered"
    assert C.evaluate(high, H, W, 0.5, stock_reference=200.0)["stock_reference"] == 200.0


# ---------------------------------------------------------------- the two conditions are separate and the combined one needs both ----------------------------------------------
def test_service_recovered_but_stock_not():
    """Catches the stock condition being dropped from the combined rule, or the service-only day being lost."""
    r = ep0(C.evaluate(build(post_inv=40), H, W, 0.5))
    assert (r["service_day"], r["stock_day"], r["combined_day"], r["outcome"], r["binding_condition"]) == (0, None, None, "not_recovered", "stock")
    assert r["censoring"] == "horizon"


def test_stock_recovered_but_service_not():
    """Catches the service condition being dropped: served 5 of 10 on days 40-49 (0.5 < 0.95), full afterwards."""
    r = ep0(C.evaluate(build(post_inv=200, post_srv=[5] * 10 + [10] * 10), H, W, 0.5))
    assert (r["service_day"], r["stock_day"], r["combined_day"], r["binding_condition"]) == (10, 0, 10, "service")


def test_both_conditions_recovering_on_the_same_day():
    """Catches a combined day that is not the first day with BOTH on five consecutive days. Degraded and depleted on days 40-42 (stock 50 < 100, served 5), normal from day 43."""
    r = ep0(C.evaluate(build(post_inv=[50] * 3 + [200] * 17, post_srv=[5] * 3 + [10] * 17), H, W, 0.5))
    assert (r["service_day"], r["stock_day"], r["combined_day"], r["recovery_days"]) == (3, 3, 3, 3)
    assert r["binding_condition"] == "service"                                 # neither delayed the other


def test_the_conditions_must_hold_together_on_every_one_of_the_five_days():
    """Catches combined = max(service day, stock day), i.e. two separate five-day streaks: stock is bad on days 40-41 only and service is bad on day 45 only. Service alone is settled from
    day 40 (days 40-44), stock alone from day 42 (days 42-46), but the first five days with NEITHER failure are days 46-50 -> 6."""
    s = build(post_inv=[50, 50] + [200] * 18, post_srv=[10] * 5 + [5] + [10] * 14)
    r = ep0(C.evaluate(s, H, W, 0.5))
    assert (r["service_day"], r["stock_day"], r["combined_day"], r["recovery_days"], r["binding_condition"]) == (0, 2, 6, 6, "stock")


# ---------------------------------------------------------------- five days ------------------------------------------------------------------------------------------------------
def test_four_good_days_are_not_a_recovery_and_five_are():
    """Catches a four-day (or six-day) requirement: stock fine for exactly four days, then depleted for one, then fine again."""
    four = ep0(C.evaluate(build(post_inv=[200] * 4 + [50] + [200] * 15), H, W, 0.5))
    assert four["stock_day"] == 5                                              # the first five-day streak begins after the bad day
    five = ep0(C.evaluate(build(post_inv=[200] * 5 + [50] + [200] * 14), H, W, 0.5))
    assert five["stock_day"] == 0 and five["combined_day"] == 0


def test_the_search_ends_five_days_before_the_horizon():
    """Catches a search window that runs past the horizon: good days only 56-59 (four days left) are never a recovery; good days 55-59 are (day 55 is the last start)."""
    short = ep0(C.evaluate(build(post_inv=[50] * 16 + [200] * 4), H, W, 0.5))
    assert short["combined_day"] is None
    last = ep0(C.evaluate(build(post_inv=[50] * 15 + [200] * 5), H, W, 0.5))
    assert last["combined_day"] == 15 and last["recovery_days"] == 15


# ---------------------------------------------------------------- missing and zero baselines --------------------------------------------------------------------------------------
def test_too_few_undisturbed_days_is_unmeasurable_and_never_a_number():
    """Catches a fabricated baseline: the first episode starts on day 15 (only 5 days after the warm-up)."""
    s = build(start=15, dur=10)
    r = C.evaluate(s, H, [(15, 10)], 0.5)
    assert r["outcome"] == "unmeasurable" and ep0(r)["outcome"] == "unmeasurable" and ep0(r)["reason"] == "no_pre_disruption_service_baseline"
    assert ep0(r)["recovery_days"] is None and ep0(r)["combined_day"] is None and ep0(r)["stock_day"] is None


def test_a_zero_stock_baseline_is_unmeasurable_not_a_free_pass():
    """Catches a missing / zero baseline treated as zero (every day would count as fully stocked)."""
    r = C.evaluate(build(pre_inv=0, post_inv=0), H, W, 0.5)
    assert ep0(r)["outcome"] == "unmeasurable" and ep0(r)["reason"] == "no_pre_disruption_stock_baseline" and ep0(r)["recovery_days"] is None


def test_a_series_without_stock_is_unmeasurable():
    """Catches a crash or a service-only fallback when the stock series is absent (PC-52 also reports unmeasurable)."""
    s = build()
    del s["inventory"]
    r = C.evaluate(s, H, W, 0.5)
    assert ep0(r)["outcome"] == "unmeasurable" and ep0(r)["reason"] == "no_pre_disruption_stock_baseline"
    s2 = dict(build(), inventory=[None] * H)
    assert ep0(C.evaluate(s2, H, W, 0.5))["outcome"] == "unmeasurable"


def test_no_pre_disruption_demand_is_unmeasurable_for_service():
    """Catches a division by zero or an assumed 100 % service baseline: no demand at all before the disruption."""
    s = build()
    s["demand"] = [0] * 30 + [10] * 30
    r = C.evaluate(s, H, W, 0.5)
    assert ep0(r)["outcome"] == "unmeasurable" and ep0(r)["reason"] == "no_pre_disruption_service_baseline"


def test_a_common_reference_that_is_missing_or_zero_is_unmeasurable():
    """Catches a missing common reference falling back to a number."""
    assert ep0(C.evaluate(build(), H, W, 0.5, stock_reference=0.0))["outcome"] == "unmeasurable"
    s = build(pre_inv=0)
    assert ep0(C.evaluate(s, H, W, 0.5))["outcome"] == "unmeasurable"
    assert ep0(C.evaluate(s, H, W, 0.5, stock_reference=200.0))["outcome"] == "recovered"      # a supplied positive reference is used as given


def test_no_disruption_is_not_applicable():
    """Catches a no-disruption run being reported as a recovery."""
    r = C.evaluate(build(), H, [], 0.5)
    assert r["outcome"] == "not_applicable" and r["episodes"] == [] and r["applicable"] is False


# ---------------------------------------------------------------- right-censoring ------------------------------------------------------------------------------------------------
def test_an_episode_reaching_the_horizon_is_censored_not_recovered_and_not_searched():
    """Catches a censored episode being searched (or dropped): the disruption is still active on the last day."""
    r = ep0(C.evaluate(build(start=50, dur=10, post_inv=[], post_srv=[]), H, [(50, 10)], 0.5))
    assert r["outcome"] == "not_recovered" and r["censoring"] == "disruption_active_at_horizon" and r["combined_day"] is None and r["observation_days"] == 0


def test_four_days_left_after_the_end_is_censored_whatever_the_stock():
    """Catches an episode with too little observation time counting as recovered or unrecovered by the data: the episode ends on day 56, four days remain."""
    r = ep0(C.evaluate(build(start=46, dur=10, post_inv=200), H, [(46, 10)], 0.5))
    assert r["outcome"] == "not_recovered" and r["censoring"] == "horizon_too_close" and r["service_day"] is None


def test_censored_trials_stay_in_the_denominators_and_unmeasurable_ones_are_in_neither_count():
    """Catches an unrecovered (censored) trial being dropped, or an unmeasurable one being counted as unrecovered. Hand count of the 5 trials: recovered 0 days, recovered 5 days,
    not recovered (stock), censored at the horizon, unmeasurable (baseline). eligible 5, recovered 2, not recovered 2, unmeasurable 1, measurable 4."""
    trials = [build(post_inv=200),
              build(post_inv=[60] * 5 + [120] * 15),
              build(post_inv=40),
              build(start=50, dur=10, post_inv=[], post_srv=[]),
              build(start=15, dur=10)]
    wins = [W, W, W, [(50, 10)], [(15, 10)]]
    evs = [C.evaluate(s, H, w, 0.5) for s, w in zip(trials, wins)]
    c = C.cell_summary(evs)
    assert (c["eligible_trials"], c["recovered"], c["not_recovered"], c["unmeasurable"], c["measurable_trials"]) == (5, 2, 2, 1, 4)
    assert c["recovery_rate_of_measurable"] == 0.5 and c["recovery_rate_of_all_eligible"] == 0.4
    assert c["recovered_days"]["n"] == 2 and c["recovered_days"]["mean"] == 2.5 and c["recovered_days"]["median"] == 2.5
    assert c["wilson_95_of_measurable"] == [pytest.approx(0.15, abs=1e-3), pytest.approx(0.85, abs=1e-3)]      # 2 of 4: bounds solved separately from the definition


# ---------------------------------------------------------------- repeated and overlapping episodes ------------------------------------------------------------------------------
def test_overlapping_and_touching_windows_form_one_episode_and_a_gap_forms_two():
    """Catches wrong episode merging (hand: (30,10)+(40,5) touch -> [30,45); (30,10)+(35,20) overlap -> [30,55); (30,5)+(36,5) leave a gap -> two episodes; a window at the horizon is dropped)."""
    assert C.episodes([(30, 10), (40, 5)], H) == [{"start": 30, "end_raw": 45, "end": 45, "censored": False}]
    assert C.episodes([(35, 20), (30, 10)], H) == [{"start": 30, "end_raw": 55, "end": 55, "censored": False}]
    assert [(e["start"], e["end"]) for e in C.episodes([(30, 5), (36, 5)], H)] == [(30, 35), (36, 41)]
    assert C.episodes([(60, 5)], H) == []
    assert C.episodes([(50, 20)], H) == [{"start": 50, "end_raw": 70, "end": 60, "censored": True}]


def test_repeated_episodes_are_judged_separately_with_the_baseline_of_the_first():
    """Catches merging episodes or re-estimating the baseline: episodes [30,35) and [50,55); stock 120 after day 55 (60 %): T50 recovers, T75 does not. Episode 0 is searched only until
    day 45 (next start 50 - 5), days 35-49 are 50 -> not recovered (next episode began); episode 1 recovers on day 55."""
    # days 0-29 baseline (stock 200); window 30-34; days 35-49 stock 50 and full service; window 50-54; days 55-59 stock 120 and full service
    s = {"inventory": [200] * 30 + [0] * 5 + [50] * 15 + [0] * 5 + [120] * 5, "demand": [10] * H, "served": [10] * 30 + [0] * 5 + [10] * 15 + [0] * 5 + [10] * 5}
    assert len(s["inventory"]) == len(s["served"]) == H
    r = C.evaluate(s, H, [(30, 5), (50, 5)], 0.5)
    e0, e1 = r["episodes"]
    assert (e0["outcome"], e0["censoring"], e0["stock_day"]) == ("not_recovered", "next_episode_began", None)
    assert (e1["outcome"], e1["recovery_days"], e1["observation_days"]) == ("recovered", 0, 5)
    assert r["outcome"] == "not_recovered"
    r75 = C.evaluate(s, H, [(30, 5), (50, 5)], 0.75)
    assert r75["episodes"][1]["outcome"] == "not_recovered" and r75["episodes"][1]["censoring"] == "horizon"
    c0, c1 = C.cell_summary([r], 0), C.cell_summary([r], 1)
    assert (c0["eligible_trials"], c0["recovered"], c1["recovered"]) == (1, 0, 1)


# ---------------------------------------------------------------- the source series is only read ---------------------------------------------------------------------------------
def test_evaluation_does_not_modify_the_series_and_accepts_tuples():
    """Catches a threshold evaluation that changes a source trajectory: lists are deep-copied before and compared after, and frozen tuples give the same answer."""
    s = build(post_inv=[60] * 5 + [120] * 15, post_srv=[5] * 3 + [10] * 17)
    before = copy.deepcopy(s)
    for f in (0.25, 0.5, 0.75, 1.0):
        C.evaluate(s, H, W, f)
        C.evaluate(s, H, W, f, stock_reference=150.0)
        C.stock_state(s, H, W, f)
        assert s == before
    frozen = {k: tuple(v) for k, v in s.items()}
    assert C.evaluate(frozen, H, W, 0.5) == C.evaluate(s, H, W, 0.5)


def test_every_threshold_reads_identical_observations_and_results_are_deterministic():
    """Catches order dependence or hidden state: the evaluation of one series in a different order of thresholds, twice, gives identical results."""
    s = build(post_inv=[60] * 5 + [120] * 15)
    first = {f: C.evaluate(s, H, W, f) for f in (0.25, 0.5, 0.75, 1.0)}
    second = {f: C.evaluate(s, H, W, f) for f in (1.0, 0.75, 0.5, 0.25)}
    assert first == second


# ---------------------------------------------------------------- invariants on varied series (property checks) --------------------------------------------------------------------
def test_combined_never_precedes_either_condition_and_is_monotone_in_the_threshold():
    """Catches a combined day earlier than a single condition's day, or a higher threshold recovering earlier than a lower one (I2, I3), on 300 varied hand-generated series."""
    rnd = random.Random(7)
    checked = 0
    for _ in range(300):
        post_inv = [rnd.choice([30, 80, 110, 160, 210]) for _ in range(20)]
        post_srv = [rnd.choice([5] + [10] * 9) for _ in range(20)]               # service is degraded on about one day in ten (5 of 10 < 0.95)
        s = build(post_inv=post_inv, post_srv=post_srv)
        evs = [ep0(C.evaluate(s, H, W, f)) for f in (0.25, 0.5, 0.75, 1.0)]
        for e in evs:
            if e["combined_day"] is not None:
                assert e["service_day"] is not None and e["stock_day"] is not None and e["combined_day"] >= max(e["service_day"], e["stock_day"])
                checked += 1
        for lo, hi in zip(evs, evs[1:]):
            for k in ("stock_day", "combined_day"):
                assert not (lo[k] is None and hi[k] is not None)
                if lo[k] is not None and hi[k] is not None:
                    assert hi[k] >= lo[k]
        assert len({e["service_day"] for e in evs}) == 1                       # the service-only day does not depend on the threshold
    assert checked > 100                                                       # the property was actually exercised


# ---------------------------------------------------------------- statistics -----------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("k,n,lo,hi", [(2, 3, 0.2077, 0.9385), (15, 30, 0.3315, 0.6685), (0, 10, 0.0, 0.2775), (10, 10, 0.7225, 1.0), (1, 30, 0.0059, 0.1667)])
def test_wilson_interval_matches_the_bounds_solved_from_its_definition(k, n, lo, hi):
    """Catches a wrong score interval (expected bounds solved separately from n (p - c)^2 = z^2 c (1 - c))."""
    got = C.wilson(k, n)
    assert got == (pytest.approx(lo, abs=6e-5), pytest.approx(hi, abs=6e-5))


def test_wilson_with_no_trials_is_none():
    """Catches an interval invented for an empty denominator."""
    assert C.wilson(0, 0) is None


def test_incidence_curve_counts_only_windows_that_can_be_observed():
    """Catches grid points beyond the observation window and a non-cumulative curve: observation 20 days (episode ends at 40, horizon 60) -> k = 0, 5, 10 observable (k <= 20 - 5 = 15);
    three trials recovering at 0, 7 and never."""
    evs = [C.evaluate(build(post_inv=200), H, W, 0.5), C.evaluate(build(post_inv=[60] * 7 + [200] * 13), H, W, 0.5), C.evaluate(build(post_inv=40), H, W, 0.5)]
    c = C.cell_summary(evs)
    assert sorted(c["recovery_by_day"]) == ["0", "10", "5"]
    assert [c["recovery_by_day"][k]["recovered_within"] for k in ("0", "5", "10")] == [1, 1, 2]
    assert c["observation_days"] == 20


def test_an_unmeasurable_first_trial_does_not_remove_the_observation_window_of_the_cell():
    """Catches the incidence grid losing its observation limit when the FIRST trial is unmeasurable (it carries no observation window): the measurable trials ended on day 40 of 60, so only
    k = 0, 5, 10 are observable and k = 20, 30 must not appear."""
    evs = [C.evaluate(build(start=15), H, [(15, 10)], 0.5), C.evaluate(build(post_inv=200), H, W, 0.5)]
    c = C.cell_summary(evs)
    assert c["observation_days"] == 20 and sorted(c["recovery_by_day"]) == ["0", "10", "5"]
    assert (c["eligible_trials"], c["unmeasurable"], c["measurable_trials"], c["recovered"]) == (2, 1, 1, 1)


def test_service_only_stock_only_combined_and_binding_shares():
    """Catches the shares being conflated. Three trials: A recovers at 0 (both fine); B service fine, stock only from day 5 (stock binding); C service fine, stock never.
    Hand counts at T50: service-only 3, stock-only 2, combined 2; stock binding in B and C = 2 of 3."""
    evs = [C.evaluate(build(post_inv=200), H, W, 0.5), C.evaluate(build(post_inv=[60] * 5 + [120] * 15), H, W, 0.5), C.evaluate(build(post_inv=40), H, W, 0.5)]
    c = C.cell_summary(evs)
    assert (c["service_only_recovered"], c["stock_only_recovered"], c["combined_recovered"]) == (3, 2, 2)
    assert (c["stock_binding_trials"], c["stock_binding_among_recovered"]) == (2, 1)
    assert c["stock_binding_share_of_measurable"] == pytest.approx(2 / 3, abs=1e-4)


def test_cell_summary_reconciles_with_pc52_aggregate_on_the_same_outcomes():
    """Catches a different treatment of censoring/denominators than PC-52: the PC-52 aggregate of the same outcomes must show the same literal counts (4 eligible: recovered at 0, recovered at 5,
    not recovered, unmeasurable)."""
    evs = [C.evaluate(build(post_inv=200), H, W, 0.5), C.evaluate(build(post_inv=[60] * 5 + [120] * 15), H, W, 0.5), C.evaluate(build(post_inv=40), H, W, 0.5), C.evaluate(build(start=15), H, [(15, 10)], 0.5)]
    mine = C.cell_summary(evs)
    agg = PC52.aggregate([C.to_report(e) for e in evs])["episodes"][0]
    assert (mine["eligible_trials"], mine["recovered"], mine["not_recovered"], mine["unmeasurable"], mine["measurable_trials"]) == (4, 2, 1, 1, 3)
    assert (agg["eligible_trials"], agg["recovered"], agg["not_recovered"], agg["unmeasurable"], agg["measurable_trials"]) == (4, 2, 1, 1, 3)
    assert mine["recovery_rate_of_measurable"] == agg["recovery_rate_of_measurable"] == 0.6667
    assert mine["recovery_rate_of_all_eligible"] == agg["recovery_rate_of_all_eligible"] == 0.5
    assert mine["recovered_days"]["mean"] == agg["recovered_days"]["mean"] == 2.5
    assert mine["recovery_by_day"] == agg["recovery_by_day"]
    assert agg["recovered_binding_condition"] == {"service": 1, "stock": 1} and mine["stock_binding_among_recovered"] == 1


def test_stock_state_at_the_end_of_an_episode():
    """Catches wrong descriptive numbers: stock 150 at the end of the episode against a baseline of 200 is 0.75; to reach 100 % it still needs 50 units; to reach 50 % none (never negative)."""
    s = build(post_inv=150)                                                    # the episode ends on day 40 (the first day after the window), whose stock is 150
    st = C.stock_state(s, H, W, 1.0)[0]
    assert st["end"] == 40 and st["stock_share_at_end"] == 0.75 and st["units_to_rebuild"] == 50.0
    assert C.stock_state(s, H, W, 0.5)[0]["units_to_rebuild"] == 0.0
    assert C.stock_state(build(start=15), H, [(15, 10)], 0.5)[0]["stock_share_at_end"] is None


def test_the_module_constants_equal_the_production_ones():
    """Catches a silent change of PC-42's conventions that this instrument mirrors (a changed production constant must be noticed here)."""
    assert (C.WARMUP_DAYS, C.REF_MIN_DAYS, C.RECOVERY_DELTA, C.RECOVERY_DAYS_REQUIRED) == (PC42.WARMUP_DAYS, PC42.REF_MIN_DAYS, PC42.RECOVERY_DELTA, PC42.RECOVERY_DAYS_REQUIRED) == (10, 7, 0.05, 5)
    assert PC42.DEPLETION_FRACTION == C.PRIMARY_FRACTIONS["T50"] == 0.5
    assert C.PRIMARY_FRACTIONS == {"T25": 0.25, "T50": 0.5, "T75": 0.75, "T100": 1.0}


# ---------------------------------------------------------------- the production path: real runs against PC-42 / PC-52 -------------------------------------------------------------
def _run(exp_id, policy, seed):
    exp = next(e for e in bm.EXPERIMENTS if e["id"] == exp_id)
    net = bm.network(exp["network"])
    sim = AgentSimulation([NodeSpec.from_dict(n) for n in net["nodes"]], [LaneSpec.from_dict(l) for l in net["lanes"]], bm.HORIZON, seed,
                          [Disruption.from_dict(d) for d in exp["disruptions"]], {"engine": "agent", **bm.POLICIES[policy]})
    res = sim.run()
    ts = res["timeseries"]
    return exp, {"inventory": [t["inventory"] for t in ts], "demand": [t["demand"] for t in ts], "served": [t["served"] for t in ts]}, sim, res


@pytest.mark.parametrize("exp_id,policy", [("D", "shared"), ("F", "diversified"), ("E", "single")])
def test_the_instrument_equals_the_production_rule_at_every_threshold_on_real_runs(monkeypatch, exp_id, policy):
    """Catches any disagreement with PC-42: its `compute_resilience` is run on the same real series with its depletion fraction set to 25 / 50 / 75 / 100 %, and the stored recovery day, the
    service-only day and the PC-52 classification must equal this instrument's (two separate implementations of the rule)."""
    exp, s, sim, res = _run(exp_id, policy, 13950)
    win = [(d["start"], d["duration"]) for d in exp["disruptions"]]
    ts = sim.timeseries
    for f in (0.25, 0.5, 0.75, 1.0):
        monkeypatch.setattr(PC42, "DEPLETION_FRACTION", f)
        prod = PC42.compute_resilience(ts, bm.HORIZON, sim.disruptions)
        mine = C.evaluate(s, bm.HORIZON, win, f)
        assert prod["version"] == 3 and len(prod["episodes"]) == len(mine["episodes"])
        for p, m in zip(prod["episodes"], mine["episodes"]):
            assert m["recovery_days"] == p["recovery_days"], (f, p, m)
            assert (None if p["service_quiet_day"] is None else p["service_quiet_day"] - p["end"]) == m["service_day"]
        rep52 = PC52.report(prod, bm.HORIZON)
        rep = C.to_report(mine)
        assert [(x["outcome"], x["recovery_days"], x["censoring"], x["binding_condition"]) for x in rep["episodes"]] == [(x["outcome"], x["recovery_days"], x["censoring"], x["binding_condition"]) for x in rep52["episodes"]]
    monkeypatch.undo()
    assert PC42.DEPLETION_FRACTION == 0.5                                                      # the shipped default is restored (and was never edited by this module)
