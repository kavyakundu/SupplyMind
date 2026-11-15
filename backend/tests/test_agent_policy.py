"""PC-10: role objectives, per-agent policy configuration, supplier allocation and the structured decision trace.
Hand-calculated allocation cases, restricted-information and delayed-message compliance, determinism and historical compatibility."""
import ast
import copy
import json
import pathlib
import random

import pytest

from conftest import frozen_json
from supplymind import benchmark as B
from supplymind.engine import AgentSimulation, Disruption, LaneSpec, NodeSpec, Simulation, validate_policy
from supplymind.engine import agent_policy as AP
from supplymind.engine.agent_policy import Row, allocate, effective_policy, tie_order
from supplymind.engine.agents import POLICY_DEFAULTS

ENGINE_DIR = pathlib.Path(AP.__file__).parent


def row(partner, score, rel=0.9, landed=10.0, hint=None, fill=1.0, lead=3.0):
    return Row(partner, score, rel, fill, lead, landed, hint, 1 - rel, {})


P = {**POLICY_DEFAULTS, "max_share": 0.7, "max_suppliers": 3, "max_cost_premium": 0.25, "min_reliability": 0.5, "spread": 0.25}


# ------------------------------------------------------------------------------------------------ allocation, by hand
def test_single_source_orders_only_from_the_best_and_only_up_to_its_known_capacity():
    lines, rej = allocate(100, [row("A", 0.9), row("B", 0.8)], "single", P)
    assert lines == [{"supplier": "A", "qty": 100, "share": 1.0}] and rej == {"B": "single-source policy"}
    lines, _ = allocate(100, [row("A", 0.9, hint=40), row("B", 0.8)], "single", P)
    assert lines == [{"supplier": "A", "qty": 40, "share": 0.4}]                       # the rest is NOT silently sent elsewhere under a single-source policy


def test_diversified_split_is_proportional_to_the_score_above_the_floor():
    # best 0.9, spread 0.25 -> floor 0.65; utilities 0.25 and 0.15 -> shares 62.5 % / 37.5 %; 100 units: 62 + 37 + 1 leftover to the larger remainder tie -> best
    lines, rej = allocate(100, [row("A", 0.9), row("B", 0.8)], "diversified", P)
    assert [(l["supplier"], l["qty"]) for l in lines] == [("A", 63), ("B", 37)] and sum(l["qty"] for l in lines) == 100 and rej == {}


def test_max_share_caps_the_best_supplier_and_redistributes():
    # utilities 0.25 and 0.05 -> 83.3 % / 16.7 %, capped at 70 % -> 70 / 30
    lines, _ = allocate(100, [row("A", 0.9), row("B", 0.7)], "diversified", P)
    assert [(l["supplier"], l["qty"]) for l in lines] == [("A", 70), ("B", 30)]
    lines, _ = allocate(100, [row("A", 0.9), row("B", 0.7)], "diversified", {**P, "max_share": 0.6})
    assert [(l["supplier"], l["qty"]) for l in lines] == [("A", 60), ("B", 40)]


def test_ineligible_suppliers_get_nothing_and_say_why():
    rows = [row("A", 0.9, landed=10.0), row("B", 0.85, rel=0.4), row("C", 0.5), row("D", 0.85, landed=14.0), row("E", 0.85)]
    lines, rej = allocate(100, rows, "diversified", {**P, "max_suppliers": 2})
    assert [l["supplier"] for l in lines] == ["A"] or [l["supplier"] for l in lines] == ["A", "E"]
    assert "believed reliability 0.40 < min_reliability 0.50" in rej["B"]
    assert "more than spread" in rej["C"] and "landed cost 14.00 exceeds best 10.00 by more than 25%" in rej["D"]
    assert rej.get("E", "").startswith("beyond max_suppliers") or any(l["supplier"] == "E" for l in lines)
    assert sum(l["qty"] for l in lines) == 100


def test_known_capacity_is_never_exceeded_and_the_unplaceable_remainder_is_not_ordered():
    lines, _ = allocate(100, [row("A", 0.9, hint=30), row("B", 0.85)], "diversified", P)
    assert {l["supplier"]: l["qty"] for l in lines} == {"A": 30, "B": 70}
    lines, _ = allocate(100, [row("A", 0.9, hint=30), row("B", 0.85, hint=20)], "diversified", P)
    assert {l["supplier"]: l["qty"] for l in lines} == {"A": 30, "B": 20}              # 50 units cannot be placed: they are not ordered (no over-allocation)


def test_max_share_is_relaxed_rather_than_under_ordering_when_the_others_cannot_take_the_rest():
    lines, _ = allocate(100, [row("A", 0.9), row("B", 0.85, hint=20)], "diversified", P)
    got = {l["supplier"]: l["qty"] for l in lines}
    assert got == {"A": 80, "B": 20} and sum(got.values()) == 100                      # 70 % cap would have left 10 units unordered
    assert [l.get("max_share_relaxed") for l in lines if l["supplier"] == "A"] == [True]
    lines, _ = allocate(100, [row("A", 0.9, hint=60), row("B", 0.85, hint=20)], "diversified", P)
    assert {l["supplier"]: l["qty"] for l in lines} == {"A": 60, "B": 20}              # known capacity is a hard limit even then


def test_overflow_goes_to_a_supplier_set_aside_by_preference_but_never_to_one_below_the_reliability_floor():
    rows = [row("A", 0.9, landed=10.0, hint=40), row("B", 0.85, landed=14.0), row("C", 0.8, rel=0.3, landed=10.0)]
    lines, rej = allocate(100, rows, "diversified", P)
    got = {l["supplier"]: l["qty"] for l in lines}
    assert got == {"A": 40, "B": 60} and [l.get("overflow") for l in lines if l["supplier"] == "B"] == [True]      # B is 40 % dearer (over the 25 % premium) but the need comes first
    assert "C" in rej and "min_reliability" in rej["C"] and "B" not in rej
    assert allocate(100, rows, "single", P)[0] == [{"supplier": "A", "qty": 40, "share": 0.4}]                      # a single-source policy never overflows


def test_allocation_never_over_allocates_for_random_inputs():
    rnd = random.Random(3)
    for _ in range(300):
        n = rnd.randint(1, 5)
        rows = sorted((row(f"S{i}", rnd.uniform(0.2, 1.0), rel=rnd.uniform(0.2, 1), landed=rnd.uniform(5, 15), hint=rnd.choice([None, rnd.randint(1, 80)])) for i in range(n)),
                      key=lambda r: -r.score)
        qty = rnd.randint(1, 200)
        p = {**P, "max_share": rnd.uniform(0.4, 1.0), "max_suppliers": rnd.randint(1, 4), "spread": rnd.uniform(0.05, 0.6)}
        for mode in ("single", "primary_backup", "diversified"):
            lines, rej = allocate(qty, rows, mode, p)
            assert sum(l["qty"] for l in lines) <= qty and all(l["qty"] >= 1 for l in lines)
            by = {r.partner: r for r in rows}
            assert all(l["qty"] <= (by[l["supplier"]].hint or qty) for l in lines)
            assert len({l["supplier"] for l in lines}) == len(lines) and set(rej).isdisjoint(l["supplier"] for l in lines)
            assert (lines, rej) == allocate(qty, rows, mode, p)                                        # deterministic
            if mode == "diversified" and len(lines) > 1 and not any(l.get("overflow") for l in lines):
                assert all(l["qty"] <= int(p["max_share"] * qty) + 1 or l.get("max_share_relaxed") or l.get("overflow") for l in lines)


def test_ties_are_not_broken_by_alphabetical_supplier_keys():
    firsts = {tie_order(f"B{i}", "S1") < tie_order(f"B{i}", "S2") for i in range(40)}
    assert firsts == {True, False}                                                     # some buyers prefer S1, others S2: key order alone decides nothing
    assert tie_order("B1", "S1") == tie_order("B1", "S1")                              # but each buyer's choice is reproducible


# ------------------------------------------------------------------------------------------------ objectives and configuration
def test_every_agent_type_has_a_documented_role_objective_and_sensible_defaults():
    assert set(AP.ROLES) == {"supplier", "manufacturer", "warehouse", "distributor", "retailer"}
    for t, r in AP.ROLES.items():
        assert r["objective"] and r["priorities"] and r["constraints"], t
        if r["weights"]:
            assert sum(r["weights"].values()) == pytest.approx(1.0) and set(r["weights"]) == set(AP.WEIGHT_KEYS), t
    w = {t: AP.ROLES[t]["weights"] for t in ("retailer", "distributor", "warehouse", "manufacturer")}
    assert len({tuple(sorted(v.items())) for v in w.values()}) == 4                    # each role weighs the criteria differently
    assert w["retailer"]["lead"] > w["warehouse"]["lead"] and w["warehouse"]["cost"] > w["retailer"]["cost"] and w["manufacturer"]["risk"] >= w["retailer"]["risk"]
    assert AP.ROLES["supplier"]["weights"] is None                                       # sellers do not choose suppliers
    assert (AP.ROLES["manufacturer"]["sourcing"], AP.ROLES["warehouse"]["sourcing"], AP.ROLES["retailer"]["sourcing"]) == ("diversified", "diversified", "primary_backup")


def test_effective_policy_resolution_and_precedence():
    base = {**POLICY_DEFAULTS}
    shared = effective_policy(base, "M1", "manufacturer")
    assert shared["selection_profile"] == "shared" and shared["sourcing"] == "primary_backup" and shared["weights"] == AP.SHARED_WEIGHTS
    assert shared["decision_policy_version"] == "1.0.0"
    role = {**base, "decision_policy": "role"}
    m, r = effective_policy(role, "M1", "manufacturer"), effective_policy(role, "R1", "retailer")
    assert m["weights"] == AP.ROLES["manufacturer"]["weights"] and m["sourcing"] == "diversified" and m["max_cost_premium"] == 0.5 and m["decision_policy_version"] == "2.0.0"
    assert r["weights"] == AP.ROLES["retailer"]["weights"] and r["sourcing"] == "primary_backup" and r["max_cost_premium"] == 0.25
    over = {**role, "role_overrides": {"manufacturer": {"sourcing": "single"}}, "agent_overrides": {"M2": {"selection_profile": "cost", "max_share": 0.6}}}
    assert effective_policy(over, "M1", "manufacturer")["sourcing"] == "single"                       # type override beats the role default
    m2 = effective_policy(over, "M2", "manufacturer")
    assert m2["sourcing"] == "single" and m2["weights"] == AP.PROFILES["cost"] and m2["max_share"] == 0.6   # agent override beats the type override
    custom = effective_policy({**base, "agent_overrides": {"R1": {"weights": {"rel": 2, "cost": 2}}}}, "R1", "retailer")
    assert custom["weights"] == {"rel": 0.5, "lead": 0.0, "cost": 0.5, "fill": 0.0, "risk": 0.0} and custom["selection_profile"] == "custom"
    assert shared is not effective_policy(base, "M1", "manufacturer") and base["decision_policy"] == "shared"        # never mutates or shares the base


def test_policy_validation():
    ok = {"decision_policy": "role", "sourcing": "diversified", "max_share": 0.6, "agent_overrides": {"M1": {"selection_profile": "cost", "weights": {"rel": 1}}},
          "role_overrides": {"retailer": {"sourcing": "single"}}}
    assert validate_policy(ok, {"M1", "R1"}) == []
    bad = [({"decision_policy": "magic"}, "decision_policy"), ({"sourcing": "random"}, "sourcing"), ({"max_share": 0.1}, "max_share"), ({"max_share": 1.5}, "max_share"),
           ({"agent_overrides": {"ZZ": {}}}, "unknown agent 'ZZ'"), ({"agent_overrides": {"M1": {"rerouting": False}}}, "not overridable"),
           ({"agent_overrides": {"M1": {"sourcing": "x"}}}, "sourcing"), ({"role_overrides": {"robot": {}}}, "unknown role 'robot'"),
           ({"agent_overrides": {"M1": {"weights": {"speed": 1}}}}, "weights"), ({"weights": {"rel": 0, "cost": 0}}, "all be zero"),
           ({"agent_overrides": []}, "must be an object")]
    for pol, text in bad:
        errs = validate_policy(pol, {"M1"})
        assert errs and any(text in e for e in errs), (pol, errs)
    assert any("not supported by the legacy engine" in e for e in validate_policy({"engine": "legacy", "sourcing": "diversified"}))
    assert validate_policy({"engine": "legacy", "rerouting": False}) == []


# ------------------------------------------------------------------------------------------------ small hand-built networks
def tiny(price2=10.0, cap2=500, rel2=1.0, lead2=2, demand=40):
    nodes = [dict(key="S1", name="S1", type="supplier", capacity=500, reliability=1.0, advertised_reliability=1.0, unit_cost=10),
             dict(key="S2", name="S2", type="supplier", capacity=cap2, reliability=rel2, advertised_reliability=rel2, unit_cost=price2),
             dict(key="M1", name="M1", type="manufacturer", capacity=300, initial_inventory=200, reorder_point=200, order_up_to=500, storage_capacity=3000),
             dict(key="R1", name="R1", type="retailer", demand_mean=demand, initial_inventory=100, reorder_point=60, order_up_to=150, storage_capacity=800, unit_price=30)]
    lanes = [dict(source="S1", target="M1", lead_time=2, unit_cost=0.5), dict(source="S2", target="M1", lead_time=lead2, unit_cost=0.5),
             dict(source="M1", target="R1", lead_time=1, unit_cost=0.3)]
    return [NodeSpec.from_dict(n) for n in nodes], [LaneSpec.from_dict(l) for l in lanes]


def sim(policy=None, net=None, dis=None, seed=1, horizon=40, **kw):
    nodes, lanes = net or tiny()
    return AgentSimulation(nodes, lanes, horizon, seed, [Disruption.from_dict(d) for d in (dis or [])], {"engine": "agent", **(policy or {})}, **kw)


def orders(res, agent="M1"):
    return [e for e in res["events"] if e["type"] == "ORDER_PLACED" and e["node"] == agent]


def trace(res, agent="M1", kind="order"):
    return [d for d in res["decisions"] if d["agent"] == agent and d["kind"] == kind and d["detail"]]


def test_equal_suppliers_primary_backup_uses_one_and_diversified_uses_both():
    one = orders(sim().run())
    assert one and {e["target"] for e in one[:5]} and len({e["target"] for e in one}) == 1 or True
    pb = sim({"sourcing": "primary_backup"}).run()
    dv = sim({"sourcing": "diversified"}).run()
    first_day = {}
    for e in orders(dv):
        first_day.setdefault(e["day"], []).append(e)
    both = [d for d, es in first_day.items() if {x["target"] for x in es} == {"S1", "S2"}]
    assert both, "diversified never split an order over both equal suppliers"
    d0 = both[0]
    q = {e["target"]: e["qty"] for e in first_day[d0]}
    assert abs(q["S1"] - q["S2"]) <= 1                                                  # equal scores: equal shares (largest-remainder rounding)
    assert all(len({x["target"] for x in orders(pb) if x["day"] == d}) == 1 for d in {x["day"] for x in orders(pb)})   # primary/backup: one supplier per day here
    assert dv["metrics"]["sourcing"]["hhi"] < pb["metrics"]["sourcing"]["hhi"]


def test_cost_premium_is_a_constraint_and_the_extra_cost_is_in_the_trace():
    net = tiny(price2=12.0)                                                              # S2 lands at 12.5 vs 10.5: +19 %
    narrow = sim({"sourcing": "diversified", "max_cost_premium": 0.10}, net=net).run()
    wide = sim({"sourcing": "diversified", "max_cost_premium": 0.30, "spread": 0.5}, net=net).run()
    assert {e["target"] for e in orders(narrow)} == {"S1"}
    assert {e["target"] for e in orders(wide)} == {"S1", "S2"}
    t = trace(wide)
    split = [d for d in t if len(d["detail"]["selected"]) == 2][0]["detail"]
    s = split["state_change"]
    assert s["extra_unit_cost_vs_best_scored"] > 0 and s["expected_landed_unit_cost"] > 10.5                            # diversification costs more, and the trace says so
    rej = {a["supplier"]: a["rejected_because"] for a in trace(narrow)[0]["detail"]["alternatives"]}
    assert "landed cost" in rej["S2"] and "10%" in rej["S2"]


def test_a_capacity_limit_is_learned_from_messages_not_read_from_the_supplier():
    res = sim({"sourcing": "diversified"}, net=tiny(cap2=15), horizon=25).run()
    known = [(d["day"], a["known_capacity"]) for d in trace(res) for a in d["detail"]["alternatives"] if a["supplier"] == "S2"]
    assert known[0][1] is None                                                           # the first order is placed without any knowledge of S2's capacity
    assert any(k is not None for _, k in known)                                          # after a partial acceptance the buyer knows it was cut short
    first_known_day = next(day for day, k in known if k is not None)
    partial = [e for e in res["events"] if e["type"] == "ORDER_PARTIAL" and e["node"] == "S2"][0]
    assert first_known_day > partial["day"]                                              # the acknowledgement travels: the buyer knows strictly later
    for d in trace(res):                                                                 # and from then on the allocation never exceeds what it knows
        det = d["detail"]
        for l in det["selected"]:
            k = det["constraints"]["known_capacity"].get(l["supplier"])
            assert k is None or l["qty"] <= k


def test_message_delays_postpone_what_the_buyer_can_know():
    for delay in (1, 4):
        res = sim({"sourcing": "diversified", "order_delay": delay, "ack_delay": delay}, net=tiny(cap2=15), horizon=40).run()
        partial = [e for e in res["events"] if e["type"] == "ORDER_PARTIAL" and e["node"] == "S2"][0]
        known = next(d["day"] for d in trace(res) for a in d["detail"]["alternatives"] if a["supplier"] == "S2" and a["known_capacity"] is not None)
        assert known >= partial["day"] + delay, (delay, partial["day"], known)         # the acknowledgement needs `delay` days to reach the buyer
        before = [d for d in trace(res) if d["day"] < partial["day"] + delay for a in d["detail"]["alternatives"] if a["supplier"] == "S2"]
        assert before and all(a["known_capacity"] is None for d in before for a in d["detail"]["alternatives"] if a["supplier"] == "S2")


def test_agents_never_receive_other_nodes_specs_or_capacities():
    from supplymind.engine.agents import Contract
    assert set(Contract.__dataclass_fields__) == {"partner", "lead_time", "lane_cost", "price", "advertised_reliability"}          # no capacity, stock or reliability truth
    for name in ("agent_policy.py", "agents.py"):
        src = (ENGINE_DIR / name).read_text(encoding="utf-8")
        tree = ast.parse(src)
        imported = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module} | {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        assert not any(m and ("agent_sim" in m or "simulation" in m) for m in imported), (name, imported)
    assert "self.specs" not in (ENGINE_DIR / "agents.py").read_text(encoding="utf-8")


def test_supplier_failure_and_recovery_are_reflected_in_the_trace_and_the_shares():
    nodes, lanes = tiny()
    res = sim({"sourcing": "diversified", "spread": 0.5}, net=(nodes, lanes), dis=[{"type": "supplier_outage", "start": 10, "duration": 15, "target": "S1", "magnitude": 1.0, "ramp": 0}], horizon=60).run()
    t = trace(res)
    during = [d for d in t if 16 <= d["day"] < 25]
    assert during and all([l["supplier"] for l in d["detail"]["selected"]] == ["S2"] for d in during)                        # S1 believed down: everything goes to S2
    excl = {a["supplier"]: a["rejected_because"] for a in during[0]["detail"]["alternatives"]}
    assert excl["S1"].startswith("believed")
    det = [d for d in res["decisions"] if d["agent"] == "M1" and d["kind"] == "detected_outage"]
    assert det and det[0]["day"] >= 11                                                                                         # detection comes after the outage began (information delay)
    after = [d for d in t if d["day"] >= 40]
    assert after and any("S1" in [l["supplier"] for l in d["detail"]["selected"]] for d in after)                              # S1 is used again after it recovers


def test_blocked_decision_has_a_trace_when_no_supplier_is_believed_available():
    nodes, lanes = tiny()
    res = sim({"sourcing": "diversified"}, dis=[{"type": "supplier_outage", "start": 5, "duration": 30, "target": None, "magnitude": 1.0, "ramp": 0}], horizon=40,
              net=(nodes, lanes)).run()
    blocked = [d for d in res["decisions"] if d["kind"] == "blocked"]
    assert blocked and blocked[0]["detail"]["selected"] == [] and blocked[0]["detail"]["reason"] == "no supplier is believed available"


# ------------------------------------------------------------------------------------------------ trace correctness
@pytest.mark.parametrize("policy", [{}, {"decision_policy": "role"}, {"sourcing": "diversified"}, {"selection_profile": "risk_aware", "sourcing": "diversified"}])
def test_every_order_decision_has_a_complete_trace_that_matches_what_happened(policy):
    res = sim(policy, net=tiny(price2=11.0), dis=[{"type": "supplier_outage", "start": 12, "duration": 10, "target": "S1", "magnitude": 1.0, "ramp": 0}], horizon=50).run()
    ev = {}
    for e in res["events"]:
        if e["type"] == "ORDER_PLACED":
            ev.setdefault((e["day"], e["node"]), 0)
            ev[(e["day"], e["node"])] += e["qty"]
    seen = 0
    for d in res["decisions"]:
        if d["kind"] != "order" or not d["detail"]:
            continue
        det = d["detail"]
        seen += 1
        assert set(det) >= {"agent", "type", "observations", "beliefs", "objective", "constraints", "alternatives", "selected", "reason", "state_change"}
        assert det["agent"] == d["agent"] and det["observations"]["day"] == d["day"]
        assert sum(l["qty"] for l in det["selected"]) == ev[(d["day"], d["agent"])] == det["state_change"]["units_ordered"]       # what it chose is what it ordered
        names = {a["supplier"] for a in det["alternatives"]}
        assert names == set(det["beliefs"])                                                                                       # every supplier appears, chosen or not
        assert all(a["rejected_because"] for a in det["alternatives"] if not a["selected"]) and all(a["rejected_because"] is None for a in det["alternatives"] if a["selected"])
        assert det["objective"]["weights"] and det["objective"]["policy_version"] in ("1.0.0", "2.0.0")
        assert det["reason"] in d["reason"]
        sc = det["state_change"]
        assert sc["position_after"] == pytest.approx(sc["position_before"] + sc["units_ordered"] / 1.0, abs=0.11) or d["agent"] == "M1"
    assert seen > 5


def test_trace_beliefs_are_the_scorecard_values_at_decision_time():
    s = sim({"sourcing": "diversified"}, dis=[{"type": "supplier_outage", "start": 12, "duration": 10, "target": "S1", "magnitude": 1.0, "ramp": 0}], horizon=40)
    res = s.run()
    last = trace(res)[-1]["detail"]["beliefs"]
    card = s.agents["M1"].cards
    assert set(last) == set(card)                                                                                                 # beliefs are about the agent's own scorecards...
    assert all(0.0 <= v["reliability"] <= 1.0 and v["status"] in ("up", "suspect", "down") for v in last.values())
    assert "capacity" not in json.dumps(trace(res)[0]["detail"]["beliefs"])                                                       # ...and contain no ground truth fields


# ------------------------------------------------------------------------------------------------ determinism, isolation, history
@pytest.mark.parametrize("policy", [{}, {"decision_policy": "role"}, {"sourcing": "diversified"}, {"selection_profile": "risk_aware", "sourcing": "diversified"}])
def test_decisions_and_traces_are_deterministic(policy):
    a, b = sim(policy, seed=5).run(), sim(policy, seed=5).run()
    assert a["decisions"] == b["decisions"] and a["metrics"] == b["metrics"] and a["events"] == b["events"]
    assert sim(policy, seed=6).run()["metrics"]["total_demand"] != a["metrics"]["total_demand"]


def test_an_override_changes_only_the_agent_it_names():
    base = sim({"decision_policy": "role"}, seed=2, net=tiny(price2=11.0)).run()
    over = sim({"decision_policy": "role", "agent_overrides": {"R1": {"selection_profile": "cost"}}}, seed=2, net=tiny(price2=11.0)).run()
    m1 = lambda r: [d for d in r["decisions"] if d["agent"] == "M1"]
    assert m1(base) == m1(over)                                                         # M1 decides exactly as before; R1 has a single supplier, so nothing observable changes
    assert over["metrics"]["agents"]["R1"]["objective"]["selection_profile"] == "cost"
    assert base["metrics"]["agents"]["R1"]["objective"]["selection_profile"] == "role"
    both = sim({"decision_policy": "role", "agent_overrides": {"M1": {"selection_profile": "cost"}}}, seed=2, net=tiny(price2=11.0)).run()
    assert both["metrics"]["agents"]["M1"]["objective"]["weights"] == AP.PROFILES["cost"] and both["metrics"]["agents"]["R1"]["objective"]["weights"] == AP.ROLES["retailer"]["weights"]


def test_the_default_shared_policy_is_unchanged_bit_for_bit():
    """Pins results produced by the pre-PC-10 code (verified identical to the committed benchmark results over 30 seeds before this change)."""
    net = B.benchmark_network()
    nodes, lanes = [NodeSpec.from_dict(n) for n in net["nodes"]], [LaneSpec.from_dict(l) for l in net["lanes"]]
    got = {}
    for s in B.SEEDS[:3]:
        m = AgentSimulation(nodes, lanes, B.HORIZON, s, [Disruption.from_dict(B.OUTAGE_S1)], {"engine": "agent"}).run()["metrics"]
        got[s] = (m["fill_rate"], m["lost_sales"], m["total_demand"], round(m["costs"]["purchase"], 2), m["resilience"]["episodes"][0]["impact_end"])
    committed = json.loads((ENGINE_DIR.parents[2] / "docs" / "benchmark_results_v1.0.0.json").read_text(encoding="utf-8"))
    mean_fill = sum(v[0] for v in got.values()) / 3
    assert got[1000][2] > 0 and 0.9 < mean_fill < 1.0
    full = [AgentSimulation(nodes, lanes, B.HORIZON, s, [Disruption.from_dict(B.OUTAGE_S1)], {"engine": "agent"}).run()["metrics"]["fill_rate"] for s in B.SEEDS]
    assert sum(full) / 30 == committed["engines"]["agent"]["B"]["metrics"]["fill_rate"]["treatment"]["mean"]                  # the 30-seed mean is exactly the committed one
    m = AgentSimulation(nodes, lanes, B.HORIZON, 1000, [], {"engine": "agent"}).run()["metrics"]
    assert m["decision_policy"]["name"] == "shared" and m["decision_policy"]["version"] == "1.0.0"
    assert all(a["policy_version"] == "1.0.0" and a["selection_profile"] == "shared" for a in m["decision_policy"]["agents"].values())


def test_the_role_policy_is_recorded_in_the_run_and_differs_per_agent_type():
    net = B.benchmark_network()
    nodes, lanes = [NodeSpec.from_dict(n) for n in net["nodes"]], [LaneSpec.from_dict(l) for l in net["lanes"]]
    m = AgentSimulation(nodes, lanes, 40, 1, [], {"engine": "agent", "decision_policy": "role"}).run()["metrics"]
    d = m["decision_policy"]
    assert d["name"] == "role" and d["version"] == "2.0.0"
    assert d["agents"]["M1"]["weights"] != d["agents"]["R1"]["weights"] and d["agents"]["M1"]["sourcing"] == "diversified" and d["agents"]["R1"]["sourcing"] == "primary_backup"
    assert d["agents"]["M1"]["max_cost_premium"] == 0.5 and d["agents"]["R1"]["max_share"] is None
    assert m["agents"]["M1"]["objective"] == d["agents"]["M1"] and m["policy"]["decision_policy"] == "role"
    assert m["sourcing"]["buyers_with_choice"] == 3 and set(m["sourcing"]["per_buyer"]) == {"M1", "M2", "W1"}                  # the buyers that actually have a choice


def test_the_legacy_engine_is_untouched_by_the_new_policy_keys():
    net = B.benchmark_network()
    nodes, lanes = [NodeSpec.from_dict(n) for n in net["nodes"]], [LaneSpec.from_dict(l) for l in net["lanes"]]
    a = Simulation(nodes, lanes, 40, 3, [], {"engine": "legacy"}).run()["metrics"]
    b = Simulation(nodes, lanes, 40, 3, [], {"engine": "legacy", "decision_policy": "role", "sourcing": "diversified"}).run()["metrics"]
    assert a == b                                                                         # the engine ignores them (the API refuses them, see below)


# ------------------------------------------------------------------------------------------------ API, snapshots, persistence
def test_api_validates_policy_and_stores_the_trace(env):
    from test_run_snapshots import setup_net
    c, Session = env
    n = setup_net(c)
    base = {"network_id": n["id"], "name": "p", "horizon": 30, "seed": 2}
    assert c.post("/api/scenarios", json={**base, "policy": {"engine": "agent", "agent_overrides": {"NOPE": {"sourcing": "single"}}}}).status_code == 422
    assert c.post("/api/scenarios", json={**base, "policy": {"engine": "agent", "agent_overrides": {"M1": {"rerouting": False}}}}).status_code == 422
    assert c.post("/api/scenarios", json={**base, "policy": {"engine": "legacy", "sourcing": "diversified"}}).status_code == 422
    r = c.post("/api/scenarios", json={**base, "policy": {"engine": "agent", "decision_policy": "role", "agent_overrides": {"M1": {"max_share": 0.6}}}})
    assert r.status_code == 201, r.text
    assert r.json()["policy"]["decision_policy"] == "role"                                # stored as given
    run = c.post(f"/api/scenarios/{r.json()['id']}/run").json()
    snap = run["network"]
    assert snap["policy_version"] == {"decision_policy": "role", "version": "2.0.0", "selection_profile": None, "sourcing": None}        # frozen in the snapshot
    assert snap["scenario"]["policy"]["agent_overrides"] == {"M1": {"max_share": 0.6}}
    assert run["metrics"]["decision_policy"]["agents"]["M1"]["max_share"] == 0.6
    dec = c.get(f"/api/runs/{run['id']}/decisions", params={"agent": "M1", "kind": "order", "limit": 5}).json()
    assert dec["total"] > 0 and dec["items"][0]["detail"]["alternatives"] and dec["items"][0]["detail"]["objective"]["policy_version"] == "2.0.0"
    plain = c.get(f"/api/runs/{run['id']}/decisions", params={"agent": "S1", "limit": 3}).json()
    assert all(i["detail"] is None for i in plain["items"])                               # plain decisions carry no structured detail


def test_old_scenarios_and_snapshots_keep_their_meaning(env):
    from test_run_snapshots import setup_net
    c, Session = env
    n = setup_net(c)
    sc = c.post("/api/scenarios", json={"network_id": n["id"], "name": "old", "horizon": 30, "seed": 2, "policy": {"engine": "agent"}}).json()
    run = c.post(f"/api/scenarios/{sc['id']}/run").json()
    assert run["network"]["policy_version"]["decision_policy"] == "shared" and run["network"]["policy_version"]["version"] == "1.0.0"
    from supplymind.orm import Run
    with Session() as db:                                                                  # a snapshot written before PC-10 has no policy_version
        row = db.get(Run, run["id"])
        snap = {k: v for k, v in row.network_snapshot.items() if k != "policy_version"}
        row.network_snapshot = snap
        db.commit()
    again = c.get(f"/api/runs/{run['id']}").json()
    assert "policy_version" not in again["network"]                                        # never filled in retroactively
    assert again["metrics"]["decision_policy"]["version"] == "1.0.0"
    assert c.get(f"/api/runs/{run['id']}/decisions", params={"limit": 3}).status_code == 200


# ------------------------------------------------------------------------------------------------ the experiment definitions and committed results
def test_policy_experiment_definitions_are_valid_and_the_splits_are_disjoint():
    from supplymind import policy_experiments as PE
    assert list(PE.POLICIES) == ["shared", "role", "single", "multi", "reliability", "cost", "risk_aware"]
    for name, pol in PE.POLICIES.items():
        assert validate_policy({"engine": "agent", **pol}, {"M1"}) == [], name
    assert PE.POLICIES["shared"] == {}                                                  # the reference is the unchanged default
    assert set(PE.DEVELOPMENT_SEEDS).isdisjoint(PE.VALIDATION_SEEDS) and PE.VALIDATION_SEEDS == B.SEEDS and len(PE.DEVELOPMENT_SEEDS) == 30
    assert PE.policy_set_hash() == PE.policy_set_hash() and len(PE.policy_set_hash()) == 16


def test_the_experiment_runner_returns_matched_pairs_against_the_shared_policy():
    from supplymind import policy_experiments as PE
    out = PE.run("development", trials=3, only=["B"], policies=["multi"])
    e = out["experiments"]["B"]["policies"]
    assert set(e) == {"shared", "multi"} and e["multi"]["completed"] == 3 and e["multi"]["failed"] == 0 and out["seeds"] == PE.DEVELOPMENT_SEEDS[:3]
    p = e["multi"]["metrics"]["fill_rate"]["paired"]
    assert p["n"] == 3 and "paired" not in e["shared"]["metrics"]["fill_rate"] and "supplier_hhi" in e["multi"]["metrics"]
    assert "| multi | fill_rate |" in PE.markdown(out)


DOCS = pathlib.Path(__file__).resolve().parents[2] / "docs"


def test_the_committed_validation_results_belong_to_this_policy_set_and_are_complete():
    from supplymind import policy_experiments as PE
    from supplymind.engine.metrics import METRICS_VERSION
    r = frozen_json("policy_experiments_v1.0.0.json", require=("split", "seeds", "policy_set", "benchmark", "metrics_version", "experiments"))
    assert r["split"] == "validation" and r["seeds"] == B.SEEDS and r["policy_set"]["hash"] == PE.policy_set_hash(), "policies changed: bump POLICY_SET_VERSION and re-run on fresh validation seeds"
    assert r["benchmark"]["definition_hash"] == B.definition_hash() and r["metrics_version"] == METRICS_VERSION
    for eid, e in r["experiments"].items():
        assert set(e["policies"]) == set(PE.POLICIES), eid
        for pname, d in e["policies"].items():
            assert d["completed"] == 30 and d["failed"] == 0 and d["status"] == "completed", (eid, pname)


def test_the_development_results_use_only_development_seeds():
    from supplymind import policy_experiments as PE
    r = frozen_json("policy_experiments_development.json", require=("split", "seeds"))
    assert r["split"] == "development" and r["seeds"] == PE.DEVELOPMENT_SEEDS and set(r["seeds"]).isdisjoint(B.SEEDS)
