import pytest

from supplymind.engine import Disruption, LaneSpec, NodeSpec, Simulation, TEMPLATES, validate_network


def build(horizon=120, seed=1, disruptions=None, policy=None):
    t = TEMPLATES["four_tier"]()
    nodes = [NodeSpec.from_dict(n) for n in t["nodes"]]
    lanes = [LaneSpec.from_dict(l) for l in t["lanes"]]
    return Simulation(nodes, lanes, horizon, seed, disruptions, policy)


def test_deterministic():
    a = build(seed=7).run()
    b = build(seed=7).run()
    assert a["metrics"] == b["metrics"]
    assert a["events"] == b["events"]


def test_seed_changes_outcome():
    assert build(seed=1).run()["metrics"]["total_demand"] != build(seed=2).run()["metrics"]["total_demand"]


def test_unit_conservation():
    c = build().run()["metrics"]["conservation"]
    assert c["initial_stock"] + c["supplied"] == c["served"] + c["final_stock"] + c["in_transit"]


def test_conservation_under_disruption():
    d = [Disruption("supplier_outage", 20, 30, "S1"), Disruption("transport_delay", 10, 15, None, 3)]
    c = build(disruptions=d).run()["metrics"]["conservation"]
    assert c["initial_stock"] + c["supplied"] == c["served"] + c["final_stock"] + c["in_transit"]


def test_baseline_service_is_healthy():
    m = build().run()["metrics"]
    assert m["fill_rate"] > 0.9, m


def test_supplier_outage_hurts_without_backup_and_rerouting_helps():
    d = [Disruption("supplier_outage", 20, 40, "S1")]
    base = build().run()["metrics"]
    reroute = build(disruptions=d).run()["metrics"]
    blind = build(disruptions=d, policy={"rerouting": False}).run()["metrics"]
    assert blind["fill_rate"] < base["fill_rate"]
    assert reroute["fill_rate"] > blind["fill_rate"]


def test_outage_triggers_supplier_switch_event():
    r = build(disruptions=[Disruption("supplier_outage", 20, 40, "S1")]).run()
    sw = [e for e in r["events"] if e["type"] == "SUPPLIER_SWITCH"]
    assert sw and sw[0]["target"] == "S2" and sw[0]["day"] >= 20


def test_demand_spike_increases_demand_and_lost_sales():
    base = build().run()["metrics"]
    spike = build(disruptions=[Disruption("demand_spike", 30, 20, None, 3.0)]).run()["metrics"]
    assert spike["total_demand"] > base["total_demand"]
    assert spike["lost_sales"] > base["lost_sales"]


def test_transport_delay_lowers_on_time_rate():
    d = [Disruption("transport_delay", 10, 40, None, 4)]
    r = build(disruptions=d).run()["metrics"]["supplier_reliability"]
    assert any(v["on_time_pct"] < 0.9 for v in r.values())


def test_events_have_reasons():
    r = build().run()
    orders = [e for e in r["events"] if e["type"] == "ORDER_PLACED"]
    assert orders and all("inventory position" in e["reason"] for e in orders)


def test_validation_catches_bad_networks():
    nodes = [NodeSpec("A", "A", "retailer"), NodeSpec("B", "B", "supplier")]
    errs = validate_network(nodes, [LaneSpec("A", "B")])
    assert any("downstream" in e for e in errs)
    assert any("no upstream" in e for e in validate_network([NodeSpec("A", "A", "retailer")], []))
    with pytest.raises(ValueError):
        Simulation(nodes, [LaneSpec("A", "B")])
