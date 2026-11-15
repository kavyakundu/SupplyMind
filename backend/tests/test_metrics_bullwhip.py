"""Bullwhip: controlled synthetic series with known answers, then engine behaviour. Definitions: docs/METRICS_METHODOLOGY.md §4."""
import copy
import math
import random
import statistics

import pytest

from supplymind.engine import AgentSimulation, Disruption, LaneSpec, NodeSpec, Simulation, TEMPLATES
from supplymind.engine.metrics import compute_bullwhip

T = TEMPLATES["four_tier"]()
H = 120
NOISE = [(-1) ** d * (3 + (d % 4)) for d in range(H)]          # deterministic zero-mean-ish +/- fluctuation, 3..6 units


def bw(demand, orders, dis=(), horizon=H, **kw):
    return compute_bullwhip(demand, {"manufacturer": orders}, list(dis), horizon, **kw)


def old_cv_ratio(demand, orders, warmup=10):
    """The definition used until 2026-11-16: CV(orders) / CV(demand) over every day after warm-up."""
    d, o = demand[warmup:], orders[warmup:]
    return (statistics.pstdev(o) / statistics.fmean(o)) / (statistics.pstdev(d) / statistics.fmean(d))


# ======================================= controlled series (hand-checkable) ==============================
def test_stable_demand_has_no_defined_ratio_and_says_why():
    r = bw([100.0] * H, [100.0 + n for n in NOISE])
    assert r["ratio"]["manufacturer"] is None and r["variance_ratio"]["manufacturer"] is None and r["comparable"] is False
    assert any("no fluctuation" in n for n in r["notes"])
    assert r["order_sd"]["manufacturer"] > 0                              # the order variability is still reported, in absolute terms
    assert r["basis"]["demand_mean"] == 100.0 and r["basis"]["demand_sd"] == 0.0 and r["demand_cv"] == 0.0


def test_stable_demand_and_stable_orders_is_also_undefined_not_one():
    r = bw([100.0] * H, [100.0] * H)
    assert r["ratio"]["manufacturer"] is None and r["comparable"] is False


def test_short_horizon_is_not_estimated():
    r = bw([100.0 + n for n in NOISE[:25]], [100.0 + n for n in NOISE[:25]], horizon=25)             # 15 usable days < 20
    assert r["ratio"]["manufacturer"] is None and r["basis"]["days_used"] == 15
    assert any("only 15 undisturbed days" in n for n in r["notes"])


def test_orders_that_copy_demand_have_ratio_one():
    d = [100.0 + n for n in NOISE]
    r = bw(d, d)
    assert r["ratio"]["manufacturer"] == 1.0 and r["variance_ratio"]["manufacturer"] == 1.0 and r["comparable"] is True


def test_amplified_upstream_ordering_ratio_is_the_amplification_factor():
    """orders = mean + 3 x (demand - mean): fluctuations are three times as large -> ratio 3, variance ratio 9."""
    d = [100.0 + n for n in NOISE]
    r = bw(d, [100.0 + 3 * n for n in NOISE])
    assert r["ratio"]["manufacturer"] == 3.0 and r["variance_ratio"]["manufacturer"] == 9.0


def test_smoothed_upstream_ordering_is_below_one():
    d = [100.0 + n for n in NOISE]
    assert bw(d, [100.0 + 0.25 * n for n in NOISE])["ratio"]["manufacturer"] == 0.25
    assert bw(d, [100.0] * H)["ratio"]["manufacturer"] == 0.0              # perfectly level ordering: orders do not fluctuate at all
    ma = [statistics.fmean(d[max(0, t - 6): t + 1]) for t in range(H)]       # 7-day moving average of demand
    assert 0 < bw(d, ma)["ratio"]["manufacturer"] < 1.0


def test_increasing_demand_is_judged_after_removing_the_trend():
    """Demand ramps 50 -> 150 with fluctuations; orders follow the ramp but fluctuate twice as much -> ratio exactly 2.
    A raw coefficient-of-variation ratio would be driven by the ramp, not by the amplification."""
    ramp = [50.0 + d * 100.0 / (H - 1) for d in range(H)]
    d = [r + n for r, n in zip(ramp, NOISE)]
    o = [r + 2 * n for r, n in zip(ramp, NOISE)]
    r = bw(d, o)
    assert r["ratio"]["manufacturer"] == 2.0
    assert r["demand_cv"] > 0.25                                           # the ramp makes demand look very variable ...
    assert old_cv_ratio(d, o) < 1.9                                        # ... which hides the amplification in the old ratio


def test_demand_spike_does_not_distort_the_ratio_the_old_definition_failed_this():
    """Orders amplify fluctuations 2x everywhere; during a demand spike (days 40-69, x2) orders also double.
    New ratio: 2.0 regardless of the spike (those days are excluded). Old CV ratio: well below 2 because the spike inflates the
    demand variability in the denominator."""
    spike = Disruption("demand_spike", 40, 30, None, 2.0)
    d = [(200.0 if 40 <= t < 70 else 100.0) + n for t, n in enumerate(NOISE)]
    o = [(200.0 if 40 <= t < 70 else 100.0) + 2 * n for t, n in enumerate(NOISE)]
    r = bw(d, o, dis=[spike])
    assert r["ratio"]["manufacturer"] == 2.0 and r["comparable"] is True
    assert r["basis"]["days_excluded_for_disruption"] == 30 + 7            # the spike days plus 7 settling days
    assert r["basis"]["days_used"] == (H - 10) - 37
    assert old_cv_ratio(d, o) < 1.2                                        # the artefact of the old definition (measured here: ~0.8)
    # and it is the same as the ratio of the same system without any spike
    quiet = bw([100.0 + n for n in NOISE], [100.0 + 2 * n for n in NOISE])
    assert quiet["ratio"]["manufacturer"] == r["ratio"]["manufacturer"] == 2.0


def test_without_telling_which_days_are_disturbed_the_spike_dominates():
    """The same series with no disruption declared: the spike counts as demand variability and the ratio is distorted."""
    d = [(200.0 if 40 <= t < 70 else 100.0) + n for t, n in enumerate(NOISE)]
    o = [(200.0 if 40 <= t < 70 else 100.0) + 2 * n for t, n in enumerate(NOISE)]
    assert bw(d, o)["ratio"]["manufacturer"] == pytest.approx(1.0, abs=0.1)      # orders follow the spike one-for-one: looks like 1.0


def test_random_fluctuations_orders_equal_to_demand_give_one_and_extra_noise_amplifies():
    rng = random.Random(11)
    d = [100.0 + rng.gauss(0, 10) for _ in range(H)]
    assert bw(d, list(d))["ratio"]["manufacturer"] == 1.0
    noisy = [x + rng.gauss(0, 10) for x in d]                              # independent extra noise of the same size
    assert 1.2 < bw(d, noisy)["ratio"]["manufacturer"] < 1.7               # sqrt(2) = 1.41 expected, finite-sample tolerance
    smooth = [statistics.fmean(d[max(0, t - 9): t + 1]) for t in range(H)]
    assert bw(d, smooth)["ratio"]["manufacturer"] < 0.6


def test_ratio_is_invariant_to_the_units_and_to_a_constant_offset():
    d = [100.0 + n for n in NOISE]
    o = [100.0 + 2 * n for n in NOISE]
    base = bw(d, o)["ratio"]["manufacturer"]
    assert bw([x * 7 for x in d], [x * 7 for x in o])["ratio"]["manufacturer"] == base
    assert bw([x + 500 for x in d], [x - 40 for x in o])["ratio"]["manufacturer"] == base
    assert bw(d, [x * 3 for x in o])["ratio"]["manufacturer"] == pytest.approx(3 * base, abs=0.01)    # rescaling ORDERS scales fluctuations


def test_several_tiers_are_reported_independently_and_missing_tiers_stay_none():
    d = [100.0 + n for n in NOISE]
    r = compute_bullwhip(d, {"retailer": [100.0 + 1.5 * n for n in NOISE], "manufacturer": [100.0 + 4 * n for n in NOISE]}, [], H)
    assert r["ratio"] == {"retailer": 1.5, "manufacturer": 4.0}


def test_disruption_in_the_whole_horizon_leaves_nothing_to_measure():
    r = bw([100.0 + n for n in NOISE], [100.0 + n for n in NOISE], dis=[Disruption("supplier_outage", 0, 200, None)])
    assert r["ratio"]["manufacturer"] is None and r["basis"]["days_used"] == 0


def test_inputs_are_not_modified_and_results_are_deterministic():
    d = [100.0 + n for n in NOISE]
    o = [100.0 + 2 * n for n in NOISE]
    d0, o0 = list(d), list(o)
    assert bw(d, o) == bw(d, o) and d == d0 and o == o0


# ======================================= engine behaviour ===============================================
def nets():
    return [NodeSpec.from_dict(n) for n in copy.deepcopy(T["nodes"])], [LaneSpec.from_dict(l) for l in T["lanes"]]


def agent(H=150, dis=None, policy=None, seed=1):
    n, l = nets()
    return AgentSimulation(n, l, H, seed, dis or [], {"engine": "agent", **(policy or {})}).run()["metrics"]["bullwhip"]


def legacy(H=150, dis=None, seed=1):
    n, l = nets()
    return Simulation(n, l, H, seed, dis or [], {}).run()["metrics"]["bullwhip"]


def test_both_engines_report_the_same_structure():
    a, b = agent(), legacy()
    assert set(a) == set(b) and a["version"] == b["version"] == 2
    assert set(a["ratio"]) == set(b["ratio"]) == {"retailer", "distributor", "warehouse", "manufacturer"}
    assert a["comparable"] and b["comparable"] and a["basis"]["days_used"] == b["basis"]["days_used"] == 140


@pytest.mark.parametrize("engine", [agent, legacy])
def test_a_demand_spike_no_longer_makes_the_chain_look_calmer(engine):
    """Measured with the old definition: manufacturer 7.7 (calm) -> 2.7 (spike) for the agent engine. Now the undisturbed days are
    compared, so a spike elsewhere in the run leaves the figure within 30 % of the baseline."""
    base = engine()["ratio"]["manufacturer"]
    spike = engine(dis=[Disruption("demand_spike", 30, 30, None, 2.0)])["ratio"]["manufacturer"]
    assert base * 0.7 < spike < base * 1.3


def test_smoothed_ordering_is_measured_as_less_amplified_than_unsmoothed_in_the_engine():
    r = {p: statistics.mean(agent(seed=s, policy=pol)["ratio"]["manufacturer"] for s in (1, 2, 3))
         for p, pol in {"s_S": {"replenishment": "s_S"}, "base_stock": {}, "smooth6": {"smoothing_days": 6.0}, "smooth1": {"smoothing_days": 1.0}}.items()}
    assert r["base_stock"] < 0.5 * r["s_S"] and r["smooth6"] < r["smooth1"] and r["smooth6"] < r["base_stock"]


def test_amplification_grows_up_the_chain_in_the_agent_engine():
    t = agent()["ratio"]
    assert t["retailer"] < t["distributor"] < t["warehouse"] < t["manufacturer"]
    assert all(math.isfinite(v) and v > 0 for v in t.values())


def test_engine_bullwhip_is_reproducible():
    assert agent(seed=3) == agent(seed=3) and legacy(seed=3) == legacy(seed=3)


def test_short_engine_run_reports_unavailable_not_a_number():
    r = agent(H=25)
    assert all(v is None for v in r["ratio"].values()) and r["comparable"] is False and r["demand_cv"] is None
