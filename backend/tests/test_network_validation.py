"""Structured network validation: rules, stages, severities, backward compatibility, and both engines."""
import pytest

from conftest import specs
from supplymind.engine import (AgentSimulation, LaneSpec, NodeSpec, Simulation, blocking, is_ready, validate_network,
                               validate_network_issues)


def issues(mod_nodes=None, mod_lanes=None):
    return validate_network_issues(*specs(mod_nodes, mod_lanes))


def codes(iss, severity=None):
    return [i.code for i in iss if severity is None or i.severity == severity]


def by_code(iss, code):
    return [i for i in iss if i.code == code]


# ------------------------------------------------------------------ the sample network and compatibility
def test_sample_network_has_no_errors_or_warnings_and_is_ready():
    iss = issues()
    assert iss == [] and is_ready(iss)


def test_string_api_used_by_the_engines_is_unchanged_for_existing_rules():
    n = [NodeSpec("A", "A", "retailer"), NodeSpec("B", "B", "supplier")]
    msgs = validate_network(n, [LaneSpec("A", "B")])
    assert "lane A->B must flow downstream (retailer -> supplier is invalid)" in msgs
    assert "node 'A' (retailer) has no upstream lane" in validate_network([NodeSpec("A", "A", "retailer")], [])
    assert "duplicate node key 'A'" in validate_network([NodeSpec("A", "A", "supplier"), NodeSpec("A", "A", "supplier")], [])
    assert "lane S->X references an unknown node" in validate_network([NodeSpec("S", "S", "supplier")], [LaneSpec("S", "X")])


def test_engine_string_api_ignores_readiness_and_warnings():
    # a supplier-only network is "valid" for the engines; the API (not the engines) requires readiness
    assert validate_network([NodeSpec("S", "S", "supplier")], []) == []


def test_issue_serialises_with_location():
    (i,) = by_code(issues(mod_lanes=lambda ls: ls.append(dict(ls[0]))), "duplicate_lane")
    d = i.to_dict()
    assert d["severity"] == "error" and d["stage"] == "structure" and d["lane"] == ["S1", "M1"] and d["message"].startswith("duplicate lane S1->M1")


# ------------------------------------------------------------------ structural errors (stage: structure)
@pytest.mark.parametrize("name,mod_nodes,mod_lanes,code", [
    ("duplicate node key", lambda ns: ns.append(dict(ns[0])), None, "duplicate_key"),
    ("empty key", lambda ns: ns[0].update(key=""), None, "bad_key"),
    ("key over 40 chars", lambda ns: ns[0].update(key="K" * 41), None, "bad_key"),
    ("unknown node type", lambda ns: ns[0].update(type="teleporter"), None, "unknown_type"),
    ("order_up_to below reorder_point", lambda ns: ns[3].update(reorder_point=500, order_up_to=100), None, "bad_policy"),
    ("negative storage", lambda ns: ns[3].update(storage_capacity=-5), None, "bad_storage"),
    ("initial inventory above storage", lambda ns: ns[3].update(storage_capacity=100, initial_inventory=400), None, "storage_below_initial"),
    ("negative capacity", lambda ns: ns[0].update(capacity=-1), None, "invalid_value"),
    ("negative demand", lambda ns: ns[-1].update(demand_mean=-3), None, "invalid_value"),
    ("reliability above 1", lambda ns: ns[0].update(reliability=1.5), None, "invalid_value"),
    ("advertised reliability below 0", lambda ns: ns[0].update(advertised_reliability=-0.1), None, "invalid_value"),
    ("bom_ratio zero", lambda ns: ns[2].update(bom_ratio=0), None, "invalid_value"),
    ("lane to unknown node", None, lambda ls: ls.append({"source": "S1", "target": "NOPE"}), "unknown_endpoint"),
    ("lane from unknown node", None, lambda ls: ls.append({"source": "NOPE", "target": "M1"}), "unknown_endpoint"),
    ("same-tier lane", None, lambda ls: ls.append({"source": "D1", "target": "D2"}), "lane_direction"),
    ("upstream-flowing lane", None, lambda ls: ls.append({"source": "R1", "target": "D1"}), "lane_direction"),
    ("self loop", None, lambda ls: ls.append({"source": "M1", "target": "M1"}), "lane_direction"),
    ("zero lead time", None, lambda ls: ls[0].update(lead_time=0), "bad_lead_time"),
    ("zero lane capacity", None, lambda ls: ls[0].update(capacity=0), "invalid_value"),
    ("negative lane cost", None, lambda ls: ls[0].update(unit_cost=-1), "invalid_value"),
    ("duplicate lane", None, lambda ls: ls.append(dict(ls[0])), "duplicate_lane"),
    ("duplicate lane, different parameters", None, lambda ls: ls.append({"source": "S1", "target": "M1", "lead_time": 9}), "duplicate_lane"),
])
def test_structural_errors(name, mod_nodes, mod_lanes, code):
    iss = issues(mod_nodes, mod_lanes)
    found = [i for i in iss if i.code == code]
    assert found, (name, codes(iss))
    assert all(i.severity == "error" and i.stage == "structure" for i in found)
    assert not is_ready(iss)
    assert blocking(iss, for_save=True, allow_incomplete=True), "structural errors block saving even for drafts"


def test_errors_point_at_the_offending_node_lane_and_field():
    (i,) = by_code(issues(mod_nodes=lambda ns: ns[0].update(reliability=1.5)), "invalid_value")
    assert (i.node, i.field) == ("S1", "reliability")
    (i,) = by_code(issues(mod_lanes=lambda ls: ls[0].update(lead_time=0)), "bad_lead_time")
    assert (i.lane, i.field) == (("S1", "M1"), "lead_time")


# ------------------------------------------------------------------ completeness (drafts) and readiness
def drop_lanes_into(key):
    return lambda ls: [ls.remove(l) for l in list(ls) if l["target"] == key]


def test_node_nobody_supplies_is_a_completeness_error():
    iss = issues(mod_lanes=drop_lanes_into("W1"))
    (i,) = by_code(iss, "no_upstream")
    assert (i.severity, i.stage, i.node) == ("error", "completeness", "W1")
    assert blocking(iss, for_save=True)                                         # strict save: blocked (original behaviour)
    assert not blocking(iss, for_save=True, allow_incomplete=True)              # draft save: allowed
    assert blocking(iss, for_save=False)                                        # running: always blocked
    assert not is_ready(iss)


def test_missing_supplier_is_a_readiness_error_not_a_save_blocker():
    nodes, lanes = specs()
    nodes = [n for n in nodes if n.type != "supplier"]
    lanes = [l for l in lanes if l.source not in ("S1", "S2")]
    iss = validate_network_issues(nodes, lanes)
    (i,) = by_code(iss, "no_supplier")
    assert (i.severity, i.stage) == ("error", "readiness")
    assert not is_ready(iss)
    assert blocking(iss, for_save=False)
    assert "no_supplier" not in [b.code for b in blocking(iss, for_save=True)]    # saving is not blocked by readiness alone


def test_missing_demand_endpoints_no_retailers():
    nodes, lanes = specs()
    nodes = [n for n in nodes if n.type != "retailer"]
    lanes = [l for l in lanes if not l.target.startswith("R")]
    iss = validate_network_issues(nodes, lanes)
    (i,) = by_code(iss, "no_demand")
    assert (i.severity, i.stage) == ("error", "readiness")
    assert not is_ready(iss)
    assert not blocking(iss, for_save=True)                                      # still saveable
    assert blocking(iss, for_save=False)


def test_missing_demand_endpoints_all_retailers_have_zero_demand():
    iss = issues(mod_nodes=lambda ns: [n.update(demand_mean=0) for n in ns if n["type"] == "retailer"])
    assert "no_demand" in codes(iss, "error")
    assert len(by_code(iss, "zero_demand")) == 4 and all(i.severity == "warning" for i in by_code(iss, "zero_demand"))


def test_one_retailer_with_demand_is_enough():
    iss = issues(mod_nodes=lambda ns: [n.update(demand_mean=0) for n in ns if n["key"] in ("R2", "R3", "R4")])
    assert "no_demand" not in codes(iss) and is_ready(iss)


def test_empty_network_reports_both_readiness_problems():
    iss = validate_network_issues([], [])
    assert sorted(codes(iss, "error")) == ["no_demand", "no_supplier"]


# ------------------------------------------------------------------ unusual but valid structures are NOT rejected
@pytest.mark.parametrize("name,mod_lanes", [
    ("direct supplier -> retailer lane", lambda ls: ls.append({"source": "S1", "target": "R1", "lead_time": 4})),
    ("retailer sourced from two distributors", lambda ls: ls.append({"source": "D2", "target": "R1"})),
    ("tiny bottleneck lane capacity", lambda ls: [l.update(capacity=1) for l in ls if l["source"] == "M1"]),
    ("very long lead time", lambda ls: [l.update(lead_time=60) for l in ls if l["source"] == "S2"]),
    ("zero shipping cost", lambda ls: [l.update(unit_cost=0) for l in ls]),
])
def test_unusual_but_valid_structures_have_no_errors(name, mod_lanes):
    iss = issues(mod_lanes=mod_lanes)
    assert codes(iss, "error") == [], name
    assert is_ready(iss)


# ------------------------------------------------------------------ warnings (never block anything)
def test_unconnected_supplier_warns():
    iss = issues(mod_nodes=lambda ns: ns.append({"key": "S3", "name": "Spare", "type": "supplier"}))
    (w,) = by_code(iss, "no_downstream")
    assert (w.severity, w.node) == ("warning", "S3") and is_ready(iss)


def test_warehouse_without_outbound_lane_warns():
    iss = issues(mod_nodes=lambda ns: ns.append({"key": "W9", "name": "Dead end", "type": "warehouse", "order_up_to": 10}),
                 mod_lanes=lambda ls: ls.append({"source": "M1", "target": "W9"}))
    assert any(w.code == "no_downstream" and w.node == "W9" for w in iss)
    assert codes(iss, "error") == []


def test_node_fed_only_by_an_unsupplied_chain_warns_it_will_never_receive_stock():
    def add(ns):
        ns.append({"key": "M9", "name": "Orphan factory", "type": "manufacturer", "order_up_to": 10})
        ns.append({"key": "W9", "name": "Fed by orphan", "type": "warehouse", "order_up_to": 10})
    iss = issues(add, lambda ls: ls.append({"source": "M9", "target": "W9"}))
    assert [i.node for i in by_code(iss, "no_upstream")] == ["M9"]
    (w,) = by_code(iss, "no_supply_path")
    assert (w.severity, w.node) == ("warning", "W9")


def test_other_warnings():
    assert any(w.node == "R1" for w in by_code(issues(mod_nodes=lambda ns: [n.update(demand_mean=0) for n in ns if n["key"] == "R1"]), "zero_demand"))
    assert any(w.node == "W1" for w in by_code(issues(mod_nodes=lambda ns: [n.update(reorder_point=0, order_up_to=0) for n in ns if n["key"] == "W1"]), "no_stock_policy"))
    w = by_code(issues(mod_nodes=lambda ns: [n.update(storage_capacity=200, initial_inventory=100) for n in ns if n["key"] == "W1"]), "storage_below_policy")
    assert [x.node for x in w] == ["W1"]
    w = by_code(issues(mod_lanes=lambda ls: [ls.remove(l) for l in list(ls) if l["source"] == "S2"]), "single_source")
    assert [x.node for x in w] == ["M1"] and w[0].severity == "warning"
    k = by_code(issues(mod_nodes=lambda ns: ns[-1].update(key="R 4")), "unusual_key")
    assert k and k[0].node == "R 4"


def test_suppliers_have_no_inventory_policy_warning_and_retailers_have_no_capacity_rules():
    iss = issues(mod_nodes=lambda ns: [n.update(reorder_point=0, order_up_to=0, initial_inventory=0) for n in ns if n["type"] == "supplier"])
    assert "no_stock_policy" not in codes(iss)


def test_warnings_alone_never_make_a_network_unready():
    iss = issues(mod_nodes=lambda ns: [n.update(reorder_point=0, order_up_to=0) for n in ns if n["key"] == "W1"])
    assert codes(iss, "warning") and codes(iss, "error") == [] and is_ready(iss)
    assert blocking(iss, for_save=True) == [] and blocking(iss, for_save=False) == []


# ------------------------------------------------------------------ both simulation engines
ENGINES = [("legacy", Simulation, {}), ("agent", AgentSimulation, {"check_invariants": True})]


@pytest.mark.parametrize("engine,cls,kw", ENGINES)
def test_duplicate_lanes_are_refused_by_both_engines(engine, cls, kw):
    # Regression: this used to be accepted and silently changed legacy results (fill 1.00 -> 0.52).
    nodes, lanes = specs(mod_lanes=lambda ls: ls.append({"source": "S1", "target": "M1", "lead_time": 9}))
    with pytest.raises(ValueError, match="duplicate lane S1->M1"):
        cls(nodes, lanes, 30, 1, None, None, **kw)


@pytest.mark.parametrize("engine,cls,kw", ENGINES)
@pytest.mark.parametrize("name,mod_nodes,mod_lanes,match", [
    ("same-tier lane", None, lambda ls: ls.append({"source": "D1", "target": "D2"}), "must flow downstream"),
    ("unknown endpoint", None, lambda ls: ls.append({"source": "S1", "target": "NOPE"}), "unknown node"),
    ("node nobody supplies", None, drop_lanes_into("R4"), "has no upstream lane"),
    ("negative capacity", lambda ns: ns[0].update(capacity=-1), None, "capacity must be >= 0"),
])
def test_invalid_structures_are_refused_by_both_engines(engine, cls, kw, name, mod_nodes, mod_lanes, match):
    nodes, lanes = specs(mod_nodes, mod_lanes)
    with pytest.raises(ValueError, match=match):
        cls(nodes, lanes, 30, 1, None, None, **kw)


@pytest.mark.parametrize("engine,cls,kw", ENGINES)
def test_valid_network_still_simulates_correctly_on_both_engines(engine, cls, kw):
    nodes, lanes = specs()
    m = cls(nodes, lanes, 60, 1, None, None, **kw).run()["metrics"]
    c = m["conservation"]
    assert m["fill_rate"] > 0.9 and m["total_demand"] > 0
    assert c["initial_stock"] + c["supplied"] == c["served"] + c["final_stock"] + c["in_transit"]


@pytest.mark.parametrize("engine,cls,kw", ENGINES)
def test_engines_do_not_enforce_readiness_the_api_does(engine, cls, kw):
    # backward compatibility: a network with no demand still constructs and runs in the engines (zero demand)
    nodes, lanes = specs(mod_nodes=lambda ns: [n.update(demand_mean=0) for n in ns if n["type"] == "retailer"])
    m = cls(nodes, lanes, 20, 1, None, None, **kw).run()["metrics"]
    assert m["total_demand"] == 0
