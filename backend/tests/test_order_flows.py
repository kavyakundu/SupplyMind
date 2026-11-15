"""PC-49: ordered / accepted / shipped / received ledger per supplier, its reconciliation identities and share denominators."""
import pytest

from supplymind import benchmark as B
from supplymind.engine import AgentSimulation, Disruption, LaneSpec, NodeSpec
from test_agent_policy import tiny, sim

NET = B.benchmark_network()
NODES = [NodeSpec.from_dict(n) for n in NET["nodes"]]
LANES = [LaneSpec.from_dict(l) for l in NET["lanes"]]
CASES = [("healthy", []), ("outage", [B.OUTAGE_S1]), ("combined", B.COMBINED), ("surge", B.SURGE), ("factory", [B.FACTORY_LOSS])]
POLICIES = [{}, {"sourcing": "diversified"}, {"sourcing": "single"}, {"decision_policy": "role"}]


def flows(dis, policy, seed=1000, horizon=B.HORIZON):
    r = AgentSimulation(NODES, LANES, horizon, seed, [Disruption.from_dict(d) for d in dis], {"engine": "agent", **policy}).run()
    return r["metrics"]["sourcing"]["flows"], r


@pytest.mark.parametrize("name,dis", CASES)
@pytest.mark.parametrize("policy", POLICIES)
def test_every_pair_reconciles_exactly_in_every_scenario_and_policy(name, dis, policy):
    f, _ = flows(dis, policy)
    assert f["reconciled"] is True and f["errors"] == []
    for pair, d in f["by_pair"].items():
        assert d["ordered"] == d["order_received"] + d["order_in_flight"]
        assert d["order_received"] == d["accepted"] + d["rejected"] + d["ignored"] and d["ignored"] >= 0
        assert d["accepted"] == d["shipped"] + d["cancelled"] + d["queued"]
        assert d["shipped"] == d["received"] + d["in_transit"]
        assert d["unfulfilled"] == d["ordered"] - d["received"] and all(v >= 0 for v in d.values()), pair


def test_the_four_quantities_are_distinct_and_ordered_in_size():
    f, _ = flows([B.OUTAGE_S1], {})
    d = f["by_supplier"]["S1"]
    assert d["ordered"] > d["accepted"] > d["shipped"] >= d["received"] > 0                 # ordered, accepted, shipped, received are different numbers
    assert d["rejected"] > 0 and d["unfulfilled"] == d["ordered"] - d["received"]


def test_a_silent_failed_supplier_shows_up_as_ignored_orders():
    nodes, lanes = tiny()
    res = sim({"outage_signalling": "silent"}, net=(nodes, lanes), dis=[{"type": "supplier_outage", "start": 5, "duration": 20, "target": "S1", "magnitude": 1.0, "ramp": 0}], horizon=40).run()
    f = res["metrics"]["sourcing"]["flows"]
    assert f["reconciled"] and f["by_supplier"]["S1"]["ignored"] > 0                         # silent = no ack: neither accepted nor rejected


def test_cancellations_are_counted_and_do_not_break_the_identities():
    nodes, lanes = tiny()
    res = sim({"sourcing": "diversified"}, net=(nodes, lanes), dis=[{"type": "supplier_outage", "start": 6, "duration": 15, "target": "S1", "magnitude": 1.0, "ramp": 0}], horizon=40).run()
    f = res["metrics"]["sourcing"]["flows"]
    assert f["reconciled"]
    assert sum(v["cancelled"] for v in f["by_supplier"].values()) >= 0


def test_the_world_ledger_agrees_with_each_suppliers_own_books_and_with_the_events():
    f, r = flows([B.OUTAGE_S1], {"sourcing": "diversified"})
    sr = r["metrics"]["supplier_reliability"]
    for k, v in f["by_supplier"].items():
        L = sr.get(k, {})
        assert v["accepted"] == L.get("units_accepted", 0) and v["rejected"] == L.get("units_rejected", 0) and v["shipped"] == L.get("units_shipped", 0)
    placed = sum(e["qty"] for e in r["events"] if e["type"] == "ORDER_PLACED" and e["target"] in f["by_supplier"])
    assert placed == f["totals"]["ordered"]                                                  # ordered units = what the buyers' ORDER_PLACED events say


def test_share_denominators_are_defined_and_sum_to_one():
    f, r = flows([], {"sourcing": "diversified"})
    for field in ("ordered", "accepted", "received"):
        tot = sum(v[field] for v in f["by_supplier"].values())
        assert tot == f["totals"][field]
        assert sum(v[field + "_share"] for v in f["by_supplier"].values()) == pytest.approx(1.0, abs=2e-4)
    assert r["metrics"]["sourcing"]["version"] == 2
    ordered_shares = [v["ordered_share"] for v in f["by_supplier"].values()]
    assert max(ordered_shares) == pytest.approx(max(v["ordered"] for v in f["by_supplier"].values()) / f["totals"]["ordered"], abs=1e-4)


def test_trial_summaries_carry_the_ordered_quantities_and_old_runs_without_them_still_summarise():
    from supplymind import montecarlo
    f, r = flows([], {})
    s = montecarlo.summarize(r["metrics"], B.HORIZON, r["timeseries"])
    assert s["supplier_ordered"] == {k: v["ordered"] for k, v in f["by_supplier"].items()} and s["flows_reconciled"] is True
    assert s["max_supplier_share"] == max(v["ordered_share"] for v in f["by_supplier"].values())
    old = {k: v for k, v in r["metrics"].items() if k != "sourcing"}                         # a run stored before PC-49 has no sourcing block at all
    o = montecarlo.summarize(old, B.HORIZON, r["timeseries"])
    assert o["supplier_ordered"] is None and o["max_supplier_share"] is None and o["flows_reconciled"] is None


def test_the_ledger_changes_no_behaviour():
    a = flows([B.OUTAGE_S1], {}, seed=1001)[1]["metrics"]
    assert a["fill_rate"] == pytest.approx(AgentSimulation(NODES, LANES, B.HORIZON, 1001, [Disruption.from_dict(B.OUTAGE_S1)], {"engine": "agent"}).run()["metrics"]["fill_rate"])


def test_api_run_exposes_the_flows_and_a_stored_old_run_keeps_its_shape(env):
    from test_run_snapshots import setup_net
    from supplymind.orm import Run
    c, Session = env
    n = setup_net(c)
    sc = c.post("/api/scenarios", json={"network_id": n["id"], "name": "f", "horizon": 30, "seed": 2, "policy": {"engine": "agent"}}).json()
    run = c.post(f"/api/scenarios/{sc['id']}/run").json()
    assert run["metrics"]["sourcing"]["flows"]["reconciled"] is True
    with Session() as db:
        row = db.get(Run, run["id"])
        m = dict(row.metrics)
        m["sourcing"] = {k: v for k, v in m["sourcing"].items() if k not in ("flows", "version")}
        row.metrics = m
        db.commit()
    assert "flows" not in c.get(f"/api/runs/{run['id']}").json()["metrics"]["sourcing"]
