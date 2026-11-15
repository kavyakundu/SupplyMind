"""Resilience: hand-calculated series first (pure function), then behaviour in both engines.
Definitions: docs/METRICS_METHODOLOGY.md §3."""
import copy
import random
from types import SimpleNamespace

import pytest

from supplymind.engine import AgentSimulation, Disruption, LaneSpec, NodeSpec, Simulation, TEMPLATES
from supplymind.engine.metrics import compute_resilience, disruption_episodes

T = TEMPLATES["four_tier"]()


def series(H, served, demand=100):
    """Daily time series with constant demand and `served(day)` units served."""
    return [{"day": d, "demand": demand, "served": min(demand, served(d))} for d in range(H)]


def D(start, duration, typ="supplier_outage", magnitude=1.0, target=None):
    return Disruption(typ, start, duration, target, magnitude)


# ======================================= hand-calculated cases (pure function) ===========================
def test_no_disruption_is_not_applicable_and_says_so():
    r = compute_resilience(series(100, lambda d: 95), 100, [])
    assert r["outcome"] == "no_disruption" and r["applicable"] is False and r["index"] is None
    assert r["score"] == 0.95                                       # compatibility: the overall fill rate, nothing more
    assert r["episodes"] == [] and any("says nothing about resilience" in n for n in r["notes"])


def test_absorbed_disruption_is_distinguishable_from_no_disruption():
    """Disruption on days 30-39, service unaffected (always 100 %)."""
    absorbed = compute_resilience(series(100, lambda d: 100), 100, [D(30, 10)])
    none = compute_resilience(series(100, lambda d: 100), 100, [])
    assert absorbed["outcome"] == "absorbed" and none["outcome"] == "no_disruption"
    assert absorbed["applicable"] is True and none["applicable"] is False
    assert absorbed["index"] == 1.0 and none["index"] is None
    assert absorbed["recovery_days"] == 0 and absorbed["recovered"] is True
    assert absorbed["totals"]["shortfall_units"] == 0 and absorbed["episodes"][0]["absorbed"] is True
    assert absorbed["episodes"][0]["during_fill"] == 1.0 and absorbed["episodes"][0]["trough_fill"] == 1.0
    assert absorbed != none


def test_severe_disruption_hand_calculation():
    """100 units/day demand. Days 10-29: 100 % served (reference 1.0). Disruption 30-39: 50 served/day. Days 40-44: 80/day
    (fill 0.8 < 0.95: still degraded). From day 45: 100/day.
      recovery: first day >= 40 starting 5 consecutive good days = 45  -> recovery time 45 - 40 = 5
      evaluation window [30, 45): demand 1,500; disruption window [30, 40): normal service 1,000
      shortfall = 10 x (100-50) + 5 x (100-80) = 500 + 100 = 600
      loss ratio = 600 / 1,000 = 0.6          index = 1 - 0.6 = 0.4
      lost units = 600; during-fill = 500/1000 = 0.5; trough (3-day) = 150/300 = 0.5"""
    served = lambda d: 50 if 30 <= d < 40 else (80 if 40 <= d < 45 else 100)
    r = compute_resilience(series(100, served), 100, [D(30, 10)])
    e = r["episodes"][0]
    assert r["outcome"] == "recovered" and r["recovered"] is True and r["recovery_days"] == 5
    assert (e["start"], e["end"], e["evaluation_end"], e["recovery_days"]) == (30, 40, 45, 5)
    assert e["reference_units"] == 1500.0 and e["disruption_reference_units"] == 1000.0
    assert e["shortfall_units"] == 600.0 and e["lost_units"] == 600 and e["loss_ratio"] == 0.6 and r["loss_ratio"] == 0.6
    assert e["during_fill"] == 0.5 and e["trough_fill"] == 0.5
    assert r["index"] == r["score"] == 0.4
    assert r["reference"] == {"fill_rate": 1.0, "basis": "pre_disruption", "degraded_below": 0.95, "inventory": None, "depleted_below": None}
    assert r["impact_window"] == [30, 45] and r["impact_window_fill_rate"] == pytest.approx(900 / 1500)


def test_a_single_good_day_is_not_a_recovery():
    """Relapse: good on day 40 only, bad again 41-43, durably good from 44. Recovery = 44 (needs 5 consecutive good days)."""
    served = lambda d: 50 if 30 <= d < 40 else (100 if d == 40 else (60 if 41 <= d < 44 else 100))
    r = compute_resilience(series(100, served), 100, [D(30, 10)])
    assert r["episodes"][0]["evaluation_end"] == 44 and r["recovery_days"] == 4


def test_censored_disruption_has_no_recovery_time():
    """Disruption 90-99 in a 100-day run: recovery cannot be observed. Window = [90, 100)."""
    r = compute_resilience(series(100, lambda d: 40 if d >= 90 else 100), 100, [D(90, 10)])
    e = r["episodes"][0]
    assert r["outcome"] == "not_recovered" and r["recovered"] is False and r["recovery_days"] is None
    assert e["censored"] is True and e["recovery_days"] is None and e["evaluation_end"] == 100
    assert r["index"] == 0.4 and 0 <= r["score"] <= 1
    assert any("not observable" in n for n in r["notes"])


def test_too_few_days_left_to_observe_recovery_is_censored_too():
    """Disruption ends on day 97 of 100: only 3 days remain, fewer than the 5 needed to call it recovered."""
    r = compute_resilience(series(100, lambda d: 100), 100, [D(90, 7)])
    assert r["episodes"][0]["censored"] is True and r["recovered"] is False


def test_reference_service_is_measured_before_the_disruption():
    """Normal service is 90 % (not 100 %). A disruption that keeps it at 90 % is absorbed; one that drops it to 60 % is not."""
    base = lambda d: 90
    absorbed = compute_resilience(series(100, base), 100, [D(30, 10)])
    assert absorbed["reference"]["fill_rate"] == 0.9 and absorbed["reference"]["degraded_below"] == 0.85
    assert absorbed["outcome"] == "absorbed" and absorbed["index"] == 1.0
    dip = compute_resilience(series(100, lambda d: 60 if 30 <= d < 40 else 90), 100, [D(30, 10)])
    # disruption window [30, 40): normal service 900, served 600 -> shortfall 300 -> index 1 - 300/900
    assert dip["index"] == pytest.approx(1 - 300 / 900, abs=1e-4) and dip["outcome"] == "recovered"


def test_early_disruption_falls_back_to_an_assumed_reference_and_says_so():
    r = compute_resilience(series(100, lambda d: 90), 100, [D(12, 5)])      # < 7 undisturbed days after the 10-day warm-up
    assert r["reference"] == {"fill_rate": 1.0, "basis": "assumed_full_service", "degraded_below": 0.95, "inventory": None, "depleted_below": None}
    assert any("assumed to be 100 %" in n for n in r["notes"])


def test_two_separate_episodes_are_pooled_and_reported_separately():
    """Episodes 30-34 and 70-74, each: 50 served for 5 days, then 100 (recovered immediately after the window... plus 5 good days).
      each window = disruption window only (service is normal the day it ends): demand 500, shortfall 250
      pooled index = 1 - 500/1000 = 0.5; recovery times 0 and 0."""
    served = lambda d: 50 if (30 <= d < 35 or 70 <= d < 75) else 100
    r = compute_resilience(series(120, served), 120, [D(30, 5), D(70, 5)])
    assert [e["start"] for e in r["episodes"]] == [30, 70] and len(r["episodes"]) == 2
    assert [e["shortfall_units"] for e in r["episodes"]] == [250.0, 250.0]
    assert r["totals"]["shortfall_units"] == 500.0 and r["totals"]["disruption_reference_units"] == 1000.0
    assert r["index"] == 0.5 and r["recovery_days"] == 0 and r["outcome"] == "recovered"


def test_overlapping_and_touching_disruptions_form_one_episode():
    assert [(e["start"], e["end"]) for e in disruption_episodes([D(30, 10), D(35, 15)], 100)] == [(30, 50)]
    assert [(e["start"], e["end"]) for e in disruption_episodes([D(30, 10), D(40, 5)], 100)] == [(30, 45)]
    assert [(e["start"], e["end"]) for e in disruption_episodes([D(30, 10), D(41, 5)], 100)] == [(30, 40), (41, 46)]
    assert disruption_episodes([D(100, 5), D(150, 5)], 100) == []                         # starts after the horizon: never happened
    r = compute_resilience(series(100, lambda d: 100), 100, [D(100, 5)])
    assert r["outcome"] == "no_disruption"


def test_second_disruption_before_recovery_is_marked_interrupted():
    served = lambda d: 50 if 30 <= d < 40 else (70 if 40 <= d < 52 else 100)       # slow recovery
    r = compute_resilience(series(100, served), 100, [D(30, 10), D(44, 3)])
    # touching rule does not merge them (gap of 4 days); episode 1 never gets 5 good days before day 44
    assert len(r["episodes"]) == 2
    assert r["episodes"][0]["interrupted"] is True and r["episodes"][0]["recovered"] is False
    assert any("began before the earlier episode recovered" in n for n in r["notes"])
    assert r["outcome"] == "not_recovered"


def test_deeper_damage_always_scores_lower():
    scores = []
    for level in (100, 90, 75, 50, 25, 0):
        served = lambda d, lv=level: lv if 30 <= d < 50 else 100
        scores.append(compute_resilience(series(100, served), 100, [D(30, 20)])["index"])
    assert scores == sorted(scores, reverse=True) and scores[0] == 1.0 and scores[-1] == pytest.approx(0.0, abs=1e-9)


def test_longer_recovery_always_scores_lower():
    scores = []
    for slow in (0, 3, 8, 20):
        served = lambda d, s=slow: 100 if d < 30 else (50 if d < 40 else (70 if d < 40 + s else 100))
        scores.append(compute_resilience(series(150, served), 150, [D(30, 10)])["index"])
    # shortfall 500, 590, 740, 1,100 against 1,000 of normal service in the disruption window -> 0.5, 0.41, 0.26, 0 (clipped)
    assert scores == pytest.approx([0.5, 0.41, 0.26, 0.0], abs=1e-9)
    losses = [compute_resilience(series(150, lambda d, s=slow: 100 if d < 30 else (50 if d < 40 else (70 if d < 40 + s else 100))), 150, [D(30, 10)])["loss_ratio"]
              for slow in (0, 3, 8, 20)]
    assert losses == pytest.approx([0.5, 0.59, 0.74, 1.1])          # the unclipped ratio keeps ordering beyond the clip


def test_index_is_bounded_for_random_series():
    rng = random.Random(7)
    for _ in range(200):
        H = rng.randint(20, 150)
        dis = [D(rng.randint(0, H + 10), rng.randint(1, 40)) for _ in range(rng.randint(1, 3))]
        ts = [{"day": d, "demand": rng.randint(0, 120), "served": 0} for d in range(H)]
        for t in ts:
            t["served"] = rng.randint(0, t["demand"])
        r = compute_resilience(ts, H, dis)
        assert 0.0 <= r["score"] <= 1.0
        if r["applicable"]:
            assert 0.0 <= r["index"] <= 1.0 and r["totals"]["shortfall_units"] >= -1e-9


def test_days_without_demand_never_count_as_degraded():
    ts = [{"day": d, "demand": 0 if 30 <= d < 36 else 100, "served": 0 if 30 <= d < 36 else 100} for d in range(80)]
    r = compute_resilience(ts, 80, [D(30, 6)])
    assert r["outcome"] == "absorbed" and r["index"] == 1.0


def test_partial_and_full_disruptions_are_judged_by_their_effect_not_their_label():
    """The same service dip under a 30 %-magnitude and a 100 %-magnitude disruption gets the same score; magnitude only
    matters through its effect on service (documented limitation)."""
    served = lambda d: 80 if 30 <= d < 40 else 100
    a = compute_resilience(series(100, served), 100, [D(30, 10, magnitude=0.3)])
    b = compute_resilience(series(100, served), 100, [D(30, 10, magnitude=1.0)])
    assert a["index"] == b["index"] < 1.0


def test_result_is_deterministic_and_does_not_mutate_inputs():
    ts = series(100, lambda d: 60 if 30 <= d < 40 else 100)
    before = copy.deepcopy(ts)
    assert compute_resilience(ts, 100, [D(30, 10)]) == compute_resilience(ts, 100, [D(30, 10)])
    assert ts == before


# ======================================= engine behaviour ================================================
def nets():
    return [NodeSpec.from_dict(n) for n in copy.deepcopy(T["nodes"])], [LaneSpec.from_dict(l) for l in T["lanes"]]


def agent(H=150, dis=None, policy=None, seed=1):
    n, l = nets()
    return AgentSimulation(n, l, H, seed, dis or [], {"engine": "agent", **(policy or {})}, check_invariants=True).run()["metrics"]


def legacy(H=150, dis=None, policy=None, seed=1):
    n, l = nets()
    return Simulation(n, l, H, seed, dis or [], policy or {}, check_invariants=True).run()["metrics"]


@pytest.mark.parametrize("engine", [agent, legacy])
def test_engines_tell_apart_no_disruption_absorbed_recovered(engine):
    none = engine()["resilience"]
    absorbed = engine(dis=[D(30, 20, target="S1")])["resilience"]               # backup supplier + buffers absorb a 20-day outage
    severe = engine(dis=[D(30, 30)])["resilience"]                              # all suppliers down for 30 days
    assert (none["outcome"], absorbed["outcome"], severe["outcome"]) == ("no_disruption", "absorbed", "recovered")
    assert none["index"] is None and absorbed["index"] == 1.0 and absorbed["loss_ratio"] == 0.0
    assert severe["index"] < 0.6 and severe["loss_ratio"] > 0.5            # lost over half of the 30 outage days' normal service
    assert severe["recovery_days"] > 0 and severe["totals"]["shortfall_units"] > 1000
    assert none["score"] >= 0.98 and absorbed["score"] == 1.0                   # compatibility values remain numbers (UI reads them)


@pytest.mark.parametrize("engine", [agent, legacy])
def test_a_longer_outage_does_more_damage(engine):
    loss = [engine(dis=[D(30, n)])["resilience"]["totals"]["shortfall_units"] for n in (10, 30, 60)]
    assert loss[0] <= loss[1] <= loss[2] and loss[0] < loss[2]


def test_rerouting_is_visible_in_the_legacy_engine_index():
    d = [D(30, 50, target="S1")]
    handled, blind = legacy(dis=d)["resilience"], legacy(dis=d, policy={"rerouting": False})["resilience"]
    assert handled["outcome"] == "absorbed" and blind["outcome"] == "recovered"
    assert blind["index"] < 0.5 and blind["episodes"][0]["recovery_days"] > 0


def test_capacity_loss_and_demand_spike_are_judged_by_their_service_effect():
    cap = agent(dis=[Disruption("capacity_loss", 30, 30, "M1", 0.2)])["resilience"]
    spike = agent(dis=[Disruption("demand_spike", 30, 25, "R1", 3.0)])["resilience"]
    assert cap["outcome"] == "recovered" and cap["index"] < 1.0 and cap["episodes"][0]["types"] == ["capacity_loss"]
    assert spike["episodes"][0]["types"] == ["demand_spike"] and 0.0 <= spike["index"] <= 1.0


def test_simultaneous_disruptions_form_one_episode_in_the_engine():
    dis = [D(30, 30), Disruption("demand_spike", 35, 20, None, 2.0), Disruption("transport_delay", 30, 30, None, 3)]
    r = agent(dis=dis)["resilience"]
    assert len(r["episodes"]) == 1 and r["episodes"][0]["disruptions"] == 3
    assert r["episodes"][0]["types"] == ["demand_spike", "supplier_outage", "transport_delay"]
    assert r["loss_ratio"] > agent(dis=[D(30, 30)])["resilience"]["loss_ratio"]     # compounding hurts more than the outage alone
    assert r["totals"]["shortfall_units"] > agent(dis=[D(30, 30)])["resilience"]["totals"]["shortfall_units"]


def test_two_episodes_in_the_engine_and_an_unobserved_recovery():
    r = agent(H=200, dis=[Disruption("capacity_loss", 30, 20, "W1", 0.1), Disruption("capacity_loss", 120, 20, "W1", 0.1)])["resilience"]
    assert [e["start"] for e in r["episodes"]] == [30, 120] and r["recovered"] is True
    dead = agent(H=60, dis=[D(20, 100)])["resilience"]
    assert dead["recovered"] is False and dead["recovery_days"] is None and dead["episodes"][0]["censored"] is True
    assert 0 <= dead["score"] <= 1


def test_resilience_is_reproducible():
    d = [D(30, 30)]
    assert agent(dis=d, seed=4)["resilience"] == agent(dis=d, seed=4)["resilience"]
    assert legacy(dis=d, seed=4)["resilience"] == legacy(dis=d, seed=4)["resilience"]
