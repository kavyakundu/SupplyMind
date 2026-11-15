"""Regression and verification tests added after an engineering review of the first vertical slice (engine, API and frontend)."""
import copy
import re
import statistics
from collections import defaultdict

import pytest

from supplymind.engine import Disruption, LaneSpec, NodeSpec, Simulation, TEMPLATES, validate_disruptions
from supplymind.engine.simulation import poisson_ppf

T = TEMPLATES["four_tier"]()


def build(horizon=120, seed=1, disruptions=None, policy=None, mod=None, check=True):
    nodes = [NodeSpec.from_dict(n) for n in copy.deepcopy(T["nodes"])]
    if mod:
        mod(nodes)
    lanes = [LaneSpec.from_dict(l) for l in T["lanes"]]
    return Simulation(nodes, lanes, horizon, seed, disruptions, policy, check_invariants=check)


# ---- BUG 1: outage with no target silently did nothing ---------------------------------------
def test_outage_without_target_disables_all_suppliers():
    base = build().run()["metrics"]
    r = build(disruptions=[Disruption("supplier_outage", 20, 40, None)]).run()
    assert r["metrics"]["fill_rate"] < base["fill_rate"]
    assert any(e["type"] == "ORDER_BLOCKED" for e in r["events"])


def test_outage_target_none_does_not_disable_non_suppliers():
    sim = build(disruptions=[Disruption("supplier_outage", 0, 10, None)])
    assert sim._disabled("S1", 5) and sim._disabled("S2", 5)
    assert not sim._disabled("M1", 5) and not sim._disabled("W1", 5)


@pytest.mark.parametrize("d", [
    Disruption("supplier_outage", 5, 5, "R1"),        # outage on a retailer
    Disruption("demand_spike", 5, 5, "S1", 2.0),      # spike on a supplier
    Disruption("capacity_loss", 5, 5, "W1", 1.5),     # >100% capacity remaining
    Disruption("transport_delay", 5, 5, None, -1),    # negative delay
    Disruption("supplier_outage", 5, 5, "NOPE"),      # unknown node
    Disruption("supplier_outage", 5, 0, "S1"),        # zero duration
])
def test_invalid_disruptions_rejected(d):
    nodes = [NodeSpec.from_dict(n) for n in T["nodes"]]
    assert validate_disruptions(nodes, [d])
    with pytest.raises(ValueError):
        build(disruptions=[d])


# ---- BUG 2: supplier on-time was ~100% during an outage that starved the chain ------------------
def test_supplier_lateness_visible_when_outage_delays_orders():
    base = build().run()["metrics"]["supplier_reliability"]["S1"]
    blind = build(disruptions=[Disruption("supplier_outage", 20, 40, "S1")],
                  policy={"rerouting": False}).run()["metrics"]["supplier_reliability"]["S1"]
    assert base["on_time_units_pct"] > 0.9
    assert blind["on_time_units_pct"] < 0.85 < base["on_time_units_pct"]


def test_cancelled_orders_are_counted_against_supplier():
    cancelled = 0
    for seed in range(1, 8):
        r = build(seed=seed, disruptions=[Disruption("supplier_outage", 20, 30, "S1")]).run()
        cancelled += r["metrics"]["supplier_reliability"]["S1"]["cancelled_units"]
        assert r["metrics"]["supplier_reliability"]["S1"]["cancelled_units"] == sum(
            e["qty"] for e in r["events"] if e["type"] == "ORDER_CANCELLED")
    assert cancelled > 0


# ---- BUG 3: shared RNG stream decoupled demand between scenarios -------------------------------
def test_common_random_numbers_across_scenarios():
    a = build().run()["timeseries"]
    b = build(disruptions=[Disruption("demand_spike", 30, 5, "R1", 2.0)]).run()["timeseries"]
    assert [r["demand"] for r in a[:30]] == [r["demand"] for r in b[:30]]
    assert [r["demand"] for r in a[36:]] == [r["demand"] for r in b[36:]]      # untouched after the spike
    assert sum(r["demand"] for r in b[30:35]) > sum(r["demand"] for r in a[30:35])


def test_supplier_lateness_draws_independent_of_other_events():
    # S2 draws must not shift because S1 failed earlier: compare S2 lateness draw for a fixed (day, buyer)
    s1 = build(seed=3)
    s2 = build(seed=3, disruptions=[Disruption("supplier_outage", 5, 20, "S1")])
    assert s1._u("late", "S2", 40, "M1") == s2._u("late", "S2", 40, "M1")


# ---- BUG 4: resilience score inflated / inconsistent --------------------------------------------
def test_resilience_without_disruption_equals_fill_rate():
    def cold(nodes):
        for n in nodes:
            if n.type != "supplier":
                n.initial_inventory = 0
    m = build(mod=cold).run()["metrics"]
    assert m["fill_rate"] < 0.98
    assert m["resilience"]["score"] == pytest.approx(m["fill_rate"], abs=1e-4)


def test_resilience_penalises_real_damage_and_slow_recovery():
    d = [Disruption("supplier_outage", 30, 50, "S1")]
    handled = build(horizon=150, disruptions=d).run()["metrics"]["resilience"]
    blind = build(horizon=150, disruptions=d, policy={"rerouting": False}).run()["metrics"]["resilience"]
    assert handled["score"] > 0.95
    assert blind["score"] < 0.5 and blind["recovered"] and blind["recovery_days"] > 0
    assert blind["impact_window_fill_rate"] < 0.5


def test_resilience_score_bounded_and_unobserved_recovery():
    r = build(horizon=60, disruptions=[Disruption("supplier_outage", 20, 100, None)]).run()["metrics"]["resilience"]
    assert r["recovered"] is False and r["recovery_days"] is None and 0 <= r["score"] <= 1


def test_operating_cost_excludes_purchases():
    c = build(disruptions=[Disruption("supplier_outage", 20, 40, "S1")],
              policy={"rerouting": False}).run()["metrics"]["costs"]
    assert c["operating"] == pytest.approx(c["holding"] + c["transport"] + c["stockout"], abs=0.02)
    assert c["total"] == pytest.approx(c["operating"] + c["purchase"], abs=0.02)


# ---- invariants over many seeds / disruption mixes ---------------------------------------------
COMBOS = [
    [],
    [Disruption("supplier_outage", 10, 40, "S1")],
    [Disruption("supplier_outage", 10, 30, None)],
    [Disruption("supplier_outage", 10, 30, "S1"), Disruption("demand_spike", 15, 30, None, 2.5)],
    [Disruption("transport_delay", 5, 50, None, 5), Disruption("capacity_loss", 20, 30, "W1", 0.05)],
    [Disruption("capacity_loss", 10, 60, "M1", 0.0), Disruption("supplier_outage", 30, 30, "S2")],
]


@pytest.mark.parametrize("seed", [1, 2, 3])
@pytest.mark.parametrize("combo", range(len(COMBOS)))
@pytest.mark.parametrize("rerouting", [True, False])
def test_invariants_hold_every_day(seed, combo, rerouting):
    # check_invariants=True raises AssertionError on: negative stock, on_order != queued+in-transit, conservation
    build(horizon=100, seed=seed, disruptions=COMBOS[combo], policy={"rerouting": rerouting}).run()


def test_bom_ratio_two_never_goes_negative():
    def two(nodes):
        for n in nodes:
            if n.type == "manufacturer":
                n.bom_ratio = 2.0
    sim = build(mod=two, horizon=120)
    sim.run()
    m1 = sim.agents["M1"]
    assert m1.raw >= 0 and m1.inv >= 0 and m1.on_order >= 0


# ---- mathematical reconciliation from the raw event log ----------------------------------------
@pytest.fixture(scope="module")
def mixed_run():
    d = [Disruption("supplier_outage", 30, 25, "S1"), Disruption("transport_delay", 60, 15, None, 3),
         Disruption("demand_spike", 90, 15, None, 1.8)]
    sim = build(horizon=150, seed=4, disruptions=d)
    return sim.run(), {n.key: n for n in (NodeSpec.from_dict(x) for x in T["nodes"])}, \
        {(l["source"], l["target"]): LaneSpec.from_dict(l) for l in T["lanes"]}


def test_costs_reconcile_with_events(mixed_run):
    r, spec, lane = mixed_run
    c, ev = r["metrics"]["costs"], r["events"]
    sent = [e for e in ev if e["type"] == "SHIPMENT_SENT"]
    hold = sum(row["inventory_by_node"][k] * spec[k].holding_cost for row in r["timeseries"] for k in row["inventory_by_node"])
    assert c["holding"] == pytest.approx(hold, abs=0.01)
    assert c["transport"] == pytest.approx(sum(e["qty"] * lane[(e["node"], e["target"])].unit_cost for e in sent), abs=0.01)
    assert c["purchase"] == pytest.approx(sum(e["qty"] * spec[e["node"]].unit_cost for e in sent if spec[e["node"]].type == "supplier"), abs=0.01)
    assert c["stockout"] == pytest.approx(sum(e["qty"] * spec[e["node"]].stockout_penalty for e in ev if e["type"] == "STOCKOUT"), abs=0.01)


def test_service_level_reconciles(mixed_run):
    r, _, _ = mixed_run
    ts, m = r["timeseries"], r["metrics"]
    dem, srv = sum(x["demand"] for x in ts), sum(x["served"] for x in ts)
    lost = sum(e["qty"] for e in r["events"] if e["type"] == "STOCKOUT")
    assert (m["total_demand"], m["total_served"]) == (dem, srv)
    assert dem - srv == lost == m["lost_sales"]
    assert m["fill_rate"] == pytest.approx(srv / dem, abs=1e-4)
    assert m["stockout_days"] == sum(e["type"] == "STOCKOUT" for e in r["events"])


def test_every_shipment_arrives_exactly_when_promised(mixed_run):
    r, _, lane = mixed_run
    H = 150
    pending = defaultdict(int)
    for e in r["events"]:
        if e["type"] == "SHIPMENT_RECEIVED":
            pending[(e["day"], e["node"], e["target"], e["qty"])] += 1
    in_flight = 0
    for e in r["events"]:
        if e["type"] != "SHIPMENT_SENT":
            continue
        arr = int(re.search(r"arrives day (\d+)", e["reason"]).group(1))
        assert arr - e["day"] >= lane[(e["node"], e["target"])].lead_time      # never faster than the lane
        if arr < H:
            key = (arr, e["target"], e["node"], e["qty"])
            assert pending[key] > 0, f"no receipt for {key}"
            pending[key] -= 1
        else:
            in_flight += e["qty"]
    assert sum(pending.values()) == 0                                           # no phantom receipts
    assert in_flight == r["metrics"]["conservation"]["in_transit"]


def test_event_log_is_chronological(mixed_run):
    days = [e["day"] for e in mixed_run[0]["events"]]
    assert days == sorted(days)


# ---- demand generator -------------------------------------------------------------------------
@pytest.mark.parametrize("lam", [3, 18, 54, 200, 700])
def test_poisson_inversion_has_right_mean_and_variance(lam):
    N = 4000
    xs = [poisson_ppf(lam, (i + 0.5) / N) for i in range(N)]
    assert statistics.mean(xs) == pytest.approx(lam, rel=0.01)
    assert statistics.pvariance(xs) == pytest.approx(lam, rel=0.08)


def test_poisson_edge_cases():
    assert poisson_ppf(0, 0.7) == 0 and poisson_ppf(-1, 0.5) == 0
    assert poisson_ppf(5, 0.0) == 0
    assert poisson_ppf(5, 0.999999) >= 10


# ---- behavioural checks of the difficult scenarios --------------------------------------------
def test_throughput_restriction_only_bites_below_flow():
    base = build(horizon=150).run()["metrics"]["fill_rate"]
    mild = build(horizon=150, disruptions=[Disruption("capacity_loss", 30, 40, "W1", 0.3)]).run()["metrics"]["fill_rate"]
    severe = build(horizon=150, disruptions=[Disruption("capacity_loss", 30, 40, "W1", 0.05)]).run()["metrics"]["fill_rate"]
    assert mild >= base - 0.01 and severe < base - 0.05


def test_cold_start_causes_early_stockouts():
    def cold(nodes):
        for n in nodes:
            if n.type != "supplier":
                n.initial_inventory = 0
    r = build(mod=cold).run()
    assert r["events"] and any(e["type"] == "STOCKOUT" and e["day"] <= 1 for e in r["events"])


def test_outage_plus_spike_worse_than_either_alone():
    o = [Disruption("supplier_outage", 30, 40, "S1")]
    s = [Disruption("demand_spike", 30, 40, None, 2.0)]
    kw = dict(horizon=150, policy={"rerouting": False})
    both = build(disruptions=o + s, **kw).run()["metrics"]["lost_sales"]
    assert both > build(disruptions=o, **kw).run()["metrics"]["lost_sales"]
    assert both > build(disruptions=s, **kw).run()["metrics"]["lost_sales"]


def test_alternative_supplier_recovery_beats_blind_ordering():
    d = [Disruption("supplier_outage", 30, 50, "S1")]
    on = build(horizon=150, disruptions=d).run()
    off = build(horizon=150, disruptions=d, policy={"rerouting": False}).run()
    assert on["metrics"]["fill_rate"] > off["metrics"]["fill_rate"] + 0.1
    assert on["metrics"]["supplier_reliability"]["S2"]["units"] > 0
    sw = [e["day"] for e in on["events"] if e["type"] == "SUPPLIER_SWITCH"]
    assert sw and 30 <= sw[0] <= 32 and any(x > 80 for x in sw)               # switches out, then back after recovery
