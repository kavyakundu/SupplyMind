"""Tests for the agent engine: independence, restricted information, messaging, learning, storage, recovery."""
import ast
import copy
import inspect
import statistics
from collections import Counter
from pathlib import Path

import pytest

import supplymind.engine.agents as agents_module
from supplymind.engine import AgentSimulation, Disruption, LaneSpec, NodeSpec, TEMPLATES, validate_disruptions, validate_policy
from supplymind.engine.agents import (Agent, AgentEnv, Distributor, Logistics, Retailer, SaleLine, Supplier, Warehouse)
from supplymind.engine.messages import Message

T = TEMPLATES["four_tier"]()


def build(horizon=120, seed=1, disruptions=None, policy=None, mod=None, lane_mod=None, check=True, step_order=None):
    nodes = [NodeSpec.from_dict(n) for n in copy.deepcopy(T["nodes"])]
    lanes = [LaneSpec.from_dict(l) for l in T["lanes"]]
    if mod:
        mod(nodes)
    if lane_mod:
        lane_mod(lanes)
    return AgentSimulation(nodes, lanes, horizon, seed, disruptions, policy, check_invariants=check, step_order=step_order)


def run(**kw):
    sim = build(**kw)
    return sim, sim.run()


OUT = lambda: [Disruption("supplier_outage", 30, 50, "S1")]


# =============================== independent agents =================================================
def test_every_node_is_its_own_agent_with_own_state_and_history():
    sim, r = run()
    kinds = {k: type(a).__name__ for k, a in sim.agents.items()}
    assert kinds["S1"] == "Supplier" and kinds["M1"] == "Manufacturer" and kinds["W1"] == "Warehouse"
    assert kinds["D1"] == "Distributor" and kinds["R1"] == "Retailer"
    assert isinstance(sim.logistics, Logistics)
    assert len({id(a.history) for a in sim.agents.values()}) == len(sim.agents)       # separate histories
    assert len({id(a.ledger) for a in sim.agents.values()}) == len(sim.agents)
    for k in ("M1", "W1", "D1", "R1"):
        assert len(sim.agents[k].history) > 0 and all(isinstance(x[2], str) and x[2] for x in sim.agents[k].history)


def test_agents_hold_independent_beliefs():
    sim, _ = run(disruptions=OUT(), horizon=100)
    m1, r1 = sim.agents["M1"], sim.agents["R1"]
    assert set(m1.cards) == {"S1", "S2"} and set(r1.cards) == {"D1"}                   # each knows only its own suppliers
    assert m1.cards["S1"] is not sim.agents["W1"].cards["M1"]
    assert m1.demand_hist is not r1.demand_hist and list(m1.demand_hist) != list(r1.demand_hist)


def test_agent_types_use_different_allocation_policies():
    sim = build()
    wh, dist, sup = sim.agents["W1"], sim.agents["D1"], sim.agents["M1"]
    assert (wh.alloc_default, dist.alloc_default, sup.alloc_default) == ("fair_share", "needs_first", "fifo")

    def lines(agent):
        agent.queue = [SaleLine("a", "X", 150, 150, 1, 2.0, 9), SaleLine("b", "Y", 50, 50, 2, 0.5, 9)]
        return agent
    assert lines(wh)._allocate(100) == {"a": 75, "b": 25}                                 # fair share, proportional
    assert lines(dist)._allocate(100) == {"b": 50, "a": 50}                                # lowest cover first
    assert lines(sup)._allocate(100) == {"a": 100, "b": 0}                                 # oldest first
    assert lines(wh)._allocate(500) == {"a": 150, "b": 50}                                 # enough stock: everyone filled


def test_allocation_override_policy_changes_agent_behaviour():
    sim = build(policy={"allocation": "fifo"})
    wh = sim.agents["W1"]
    wh.queue = [SaleLine("a", "X", 150, 150, 1, 2.0, 9), SaleLine("b", "Y", 50, 50, 2, 0.5, 9)]
    assert wh._allocate(100) == {"a": 100, "b": 0}


def test_supplier_quotes_longer_promises_when_its_own_record_is_poor():
    sim = build()
    s = sim.agents["S1"]
    s.own_otd = 1.0
    good = s.quote_buffer()
    s.own_otd = 0.4
    assert s.quote_buffer() > good


# =============================== restricted information ============================================
def test_agent_module_never_imports_the_world():
    tree = ast.parse(Path(inspect.getsourcefile(agents_module)).read_text(encoding="utf-8"))
    imported = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
    assert not any(m.endswith(("agent_sim", "simulation")) for m in imported), imported
    text = Path(inspect.getsourcefile(agents_module)).read_text(encoding="utf-8")
    assert "AgentSimulation" not in text.replace("agent_sim", "") and "self.world" not in text and "self.sim" not in text


def _reachable_agents(obj, seen, found, depth=0):
    if id(obj) in seen or depth > 6:
        return
    seen.add(id(obj))
    if isinstance(obj, (Agent, Logistics, AgentSimulation)):
        found.append(obj)
    if isinstance(obj, AgentEnv):
        return                                              # the env is the sanctioned handle; checked separately
    items = []
    if hasattr(obj, "__dict__"):
        items = list(vars(obj).values())
    elif isinstance(obj, dict):
        items = list(obj.keys()) + list(obj.values())
    elif isinstance(obj, (list, tuple, set, frozenset)) or type(obj).__name__ == "deque":
        items = list(obj)
    for x in items:
        _reachable_agents(x, seen, found, depth + 1)


def test_no_agent_holds_a_reference_to_another_agent_or_the_world():
    sim, _ = run(horizon=60)
    for key, a in sim.agents.items():
        found: list = []
        for name, val in vars(a).items():
            if name != "env":
                _reachable_agents(val, set(), found)
        assert found == [], f"{key} references {[type(x).__name__ for x in found]}"


def test_env_exposes_only_the_narrow_interface():
    sim = build()
    public = {n for n in dir(sim.agents["R1"].env) if not n.startswith("_")}
    assert public == {"key", "send", "emit", "handoff", "uniform", "condition", "lane_delay"}


def test_only_logistics_can_see_lane_conditions():
    sim = build(disruptions=[Disruption("transport_delay", 5, 10, None, 3)])
    with pytest.raises(PermissionError):
        sim.agents["M1"].env.lane_delay(("S1", "M1"), 6)
    assert sim.logistics.env.lane_delay(("S1", "M1"), 6) == 3


def test_agent_sees_only_its_own_condition():
    sim = build(disruptions=[Disruption("supplier_outage", 5, 10, "S1")])
    assert sim.agents["S1"].env.condition(6).down is True
    assert sim.agents["M1"].env.condition(6).down is False                     # M1's own plant is fine
    assert sim.agents["M1"].env.condition(6).cap_mult == 1.0


def test_messages_need_at_least_one_day_of_latency():
    sim = build()
    with pytest.raises(ValueError):
        sim.agents["R1"].env.send("ORDER", "D1", {}, 0, delay=0)


def test_buyer_does_not_know_about_outage_when_it_starts():
    sim = build(disruptions=[Disruption("supplier_outage", 30, 50, "S1")], horizon=40)
    m1, s1 = sim.agents["M1"], sim.agents["S1"]
    for day in range(31):
        sim.step(day)
    assert s1.is_down(30) is True                       # ground truth: S1 is down on day 30
    assert m1.cards["S1"].status == "up"                # ...but the buyer cannot know yet
    assert m1.detections == []
    for day in range(31, 38):
        sim.step(day)
    assert m1.detections and m1.detections[0]["day"] > 30 and m1.detections[0]["supplier"] == "S1"


def test_detection_lag_is_positive_unlike_the_omniscient_legacy_engine():
    _, r = run(disruptions=OUT())
    det = r["metrics"]["information"]
    assert det["avg_detection_lag"] >= 1 and det["never_detected"] == 0 and det["false_suspicions"] == 0


# =============================== event-driven communication ========================================
def test_all_interaction_goes_through_messages():
    sim, r = run(disruptions=OUT())
    ev = Counter(e["type"] for e in r["events"])
    mc = sim.msg_counts
    assert mc["ORDER"] == ev["ORDER_PLACED"] > 0
    assert mc["ORDER_ACK"] == ev["ORDER_ACCEPTED"] + ev["ORDER_PARTIAL"] + ev["ORDER_REJECTED"]
    assert mc["DELIVERY"] >= ev["SHIPMENT_RECEIVED"] > 0
    assert mc["SHIP_NOTICE"] > 0 and mc["DELIVERY_CONFIRM"] > 0


def test_message_latencies_follow_policy():
    sim = build(policy={"ack_delay": 2, "order_delay": 3, "status_delay": 4}, disruptions=OUT(), horizon=60)
    seen: dict[str, set] = {}
    orig = sim._send

    def spy(kind, sender, receiver, body, day, delay):
        seen.setdefault(kind, set()).add(delay)
        orig(kind, sender, receiver, body, day, delay)
    for a in [*sim.agents.values(), sim.logistics]:      # envs captured the world's send at construction
        a.env._send = spy
    sim.run()
    assert seen["ORDER"] == {3} and seen["ORDER_ACK"] == {2} and seen["STATUS"] == {4}
    assert min(min(v) for v in seen.values()) >= 1


def test_every_receipt_follows_a_dispatch():
    _, r = run(disruptions=OUT())
    sent = Counter((e["day"], e["node"], e["target"], e["qty"]) for e in r["events"] if e["type"] == "SHIPMENT_SENT")
    first_sent = {}
    for e in r["events"]:
        if e["type"] == "SHIPMENT_SENT":
            first_sent.setdefault((e["node"], e["target"]), e["day"])
    for e in r["events"]:
        if e["type"] == "SHIPMENT_RECEIVED":
            assert first_sent[(e["target"], e["node"])] < e["day"]


# =============================== delayed notifications ============================================
def test_status_broadcast_is_delayed_and_silent_suppliers_send_none():
    explicit = build(disruptions=OUT(), policy={"status_delay": 5}, horizon=60)
    explicit.run()
    assert explicit.msg_counts["STATUS"] >= 1
    silent = build(disruptions=OUT(), policy={"outage_signalling": "silent"}, horizon=60)
    silent.run()
    assert silent.msg_counts["STATUS"] == 0
    chans = {d["channel"] for d in silent._information()["detections"]}
    assert chans <= {"timeout", "overdue"} and chans


def test_silent_failures_are_discovered_later_than_announced_ones():
    lags = {}
    for mode in ("explicit", "silent"):
        vals = []
        for seed in range(1, 6):
            _, r = run(disruptions=OUT(), policy={"outage_signalling": mode}, seed=seed)
            vals.append(r["metrics"]["information"]["avg_detection_lag"])
        lags[mode] = statistics.mean(vals)
    assert lags["silent"] > lags["explicit"] + 2, lags


def test_slow_communication_delays_discovery():
    fast = run(disruptions=OUT(), policy={"status_delay": 1, "ack_delay": 1})[1]["metrics"]["information"]["avg_detection_lag"]
    slow = run(disruptions=OUT(), policy={"status_delay": 12, "ack_delay": 12, "order_delay": 1})[1]["metrics"]["information"]["avg_detection_lag"]
    assert slow >= fast + 8, (fast, slow)


def test_longer_detection_means_more_damage_when_buffers_are_thin():
    def lean(nodes):
        for n in nodes:
            if n.key == "S2":
                n.capacity = 90
            if n.type != "supplier":
                n.initial_inventory //= 2

    def slow_s2(lanes):
        for l in lanes:
            if l.source == "S2":
                l.lead_time = 6
    fills = {}
    for name, pol in (("fast", {}), ("slow", {"outage_signalling": "silent", "ack_timeout": 8})):
        fills[name] = statistics.mean(
            run(disruptions=[Disruption("supplier_outage", 30, 60, "S1")], policy=pol, seed=s, horizon=160, mod=lean,
                lane_mod=slow_s2)[1]["metrics"]["fill_rate"] for s in range(1, 5))
    assert fills["slow"] < fills["fast"] - 0.05, fills


def test_delay_notices_reach_buyers_when_transport_is_late():
    sim, r = run(disruptions=[Disruption("transport_delay", 20, 30, None, 4)], horizon=90)
    assert sim.msg_counts["DELAY_NOTICE"] > 0
    assert any(k == "delay_notice" for a in sim.agents.values() for _, k, _ in a.history)


# =============================== supplier selection from observed performance =====================
def flaky_s1(nodes):
    for n in nodes:
        if n.key == "S1":
            n.reliability, n.advertised_reliability, n.capacity = 0.3, 0.95, 100       # claims 95%, delivers poorly
        if n.key == "S2":
            n.advertised_reliability, n.reliability = 0.9, 0.97


def s2_share(r):
    sr = r["metrics"]["supplier_reliability"]
    u1, u2 = sr["S1"]["units"], sr.get("S2", {}).get("units", 0)
    return u2 / (u1 + u2)


def test_buyers_learn_to_prefer_the_supplier_that_actually_performs():
    obs, adv = [], []
    for seed in range(1, 5):
        sim_o, r_o = run(mod=flaky_s1, policy={"learning": "observed"}, seed=seed, horizon=150)
        _, r_a = run(mod=flaky_s1, policy={"learning": "advertised", "rerouting": False}, seed=seed, horizon=150)
        obs.append(s2_share(r_o))
        adv.append(s2_share(r_a))
    assert statistics.mean(obs) > statistics.mean(adv) + 0.2, (obs, adv)
    sc = sim_o.agents["M1"].cards
    assert sc["S1"].rel < sc["S2"].rel                          # belief reflects experience, not the catalogue


def test_advertised_mode_trusts_catalogue_and_never_updates_the_claim():
    sim, _ = run(mod=flaky_s1, policy={"learning": "advertised", "rerouting": False}, horizon=100)
    r = sim.agents["M1"].rank(sim.agents["M1"].suppliers)
    assert r[0][1].partner == "S1" and "rel 0.95" in r[0][2]     # claim used verbatim


def test_scorecards_are_built_only_from_messages():
    sim, _ = run(horizon=100)
    sc = sim.agents["M1"].cards["S1"]
    assert sc.orders > 0 and sc.n_lead > 0 and sc.lead > 0       # populated from acks and deliveries
    unused = sim.agents["M1"].cards["S2"]
    assert unused.orders <= sc.orders


def test_old_failures_fade_so_a_recovered_supplier_is_not_distrusted_forever():
    d = [Disruption("supplier_outage", 30, 50, "S1")]
    kw = dict(disruptions=d, horizon=150, check=False)
    fading, _ = run(policy={"outage_signalling": "silent", "forget_rate": 0.03}, **kw)
    stuck, _ = run(policy={"outage_signalling": "silent", "forget_rate": 0.0}, **kw)
    assert fading.agents["M1"].cards["S1"].rel > stuck.agents["M1"].cards["S1"].rel + 0.2
    assert stuck.agents["M1"].cards["S1"].rel < 0.7


# =============================== storage capacity ==================================================
def tight_storage(nodes):
    for n in nodes:
        if n.key == "W1":
            n.storage_capacity = 500
        if n.key == "M1":
            n.storage_capacity = 800
        if n.type == "retailer":
            n.storage_capacity = 60


def test_storage_capacity_is_never_exceeded():
    sim, r = run(mod=tight_storage, horizon=150, disruptions=OUT())          # invariant also checks this every day
    caps = {"W1": 500, "M1": 800, "R1": 60, "R2": 60, "R3": 60, "R4": 60}
    for row in r["timeseries"]:
        for k, c in caps.items():
            assert row["inventory_by_node"][k] <= c, (row["day"], k)
    placed = [e["qty"] for e in r["events"] if e["type"] == "ORDER_PLACED" and e["node"] == "R1"]
    assert max(placed) <= 60


def test_tight_storage_lowers_inventory_and_service():
    _, loose = run(horizon=150)
    _, tight = run(mod=tight_storage, horizon=150)
    assert tight["metrics"]["avg_inventory"] < loose["metrics"]["avg_inventory"]
    assert tight["metrics"]["fill_rate"] <= loose["metrics"]["fill_rate"]


def test_overflowing_delivery_is_refused_and_returned():
    sim = build(check=False)
    d1 = sim.agents["D1"]
    d1.inv = 600                                                          # full (capacity 600)
    msg = Message("DELIVERY", "LOGISTICS", "D1", 0, 0, {"sid": "x", "oid": "zz", "qty": 50, "returned": False,
                                                        "seller": "W1", "buyer": "D1"})
    d1._on_delivery(0, msg)
    assert d1.inv == 600 and d1.ledger["refused"] == 50
    assert sim.logistics.units_in_system() == 50
    sim.logistics.step(0)
    assert any(sh.returned and sh.qty == 50 for lst in sim.logistics.moving.values() for sh, _ in lst)
    assert any(e.type == "DELIVERY_REFUSED" for e in sim.events)


def test_partial_acceptance_when_space_is_limited():
    sim = build(check=False)
    d1 = sim.agents["D1"]
    d1.inv = 580
    d1._on_delivery(0, Message("DELIVERY", "LOGISTICS", "D1", 0, 0, {"sid": "x", "oid": "zz", "qty": 50, "returned": False,
                                                                   "seller": "W1", "buyer": "D1"}))
    assert d1.inv == 600 and d1.ledger["refused"] == 30


def test_initial_inventory_above_storage_is_rejected():
    def bad(nodes):
        for n in nodes:
            if n.key == "W1":
                n.storage_capacity = 100
    with pytest.raises(ValueError, match="exceeds storage_capacity"):
        build(mod=bad)


def test_throughput_limit_binds_even_with_stock():
    sim, r = run(disruptions=[Disruption("capacity_loss", 20, 40, "W1", 0.1)], horizon=100)
    sent = defaultdict_sum = Counter()
    for e in r["events"]:
        if e["type"] == "SHIPMENT_SENT" and e["node"] == "W1" and 20 <= e["day"] < 60:
            sent[e["day"]] += e["qty"]
    assert sent and max(sent.values()) <= 30                                # 10% of throughput 300


# =============================== multi-agent interactions =========================================
def test_total_supply_loss_cascades_down_the_chain_in_order():
    sim, r = run(disruptions=[Disruption("supplier_outage", 30, 50, None)], horizon=140)
    first = {}
    for e in r["events"]:
        if e["type"] in ("ORDER_BLOCKED", "STOCKOUT") and e["day"] >= 30:
            first.setdefault((e["type"], sim.specs[e["node"]].type), e["day"])
    assert ("ORDER_BLOCKED", "manufacturer") in first
    assert first[("ORDER_BLOCKED", "manufacturer")] < first[("STOCKOUT", "retailer")]
    assert r["metrics"]["fill_rate"] < 0.95


def test_sole_source_buyers_do_not_cancel_and_block_themselves():
    # harsh case that used to produce dozens of false suspicions: a long outage, slow weak backup, slow time-outs.
    # Downstream shortages make deliveries late; sole-source buyers must not mistake that for a supplier failure.
    def lean(nodes):
        for n in nodes:
            if n.key == "S2":
                n.capacity = 90
            if n.type != "supplier":
                n.initial_inventory //= 2

    def slow_s2(lanes):
        for l in lanes:
            if l.source == "S2":
                l.lead_time = 6
    sim, r = run(disruptions=[Disruption("supplier_outage", 30, 60, "S1")], horizon=160, mod=lean, lane_mod=slow_s2,
                 policy={"outage_signalling": "silent", "ack_timeout": 8}, seed=1)
    assert r["metrics"]["information"]["false_suspicions"] == 0
    for k in ("W1", "D1", "D2", "R1", "R2"):
        assert sim.agents[k].detections == [], k
    assert any(kind == "suspect_ignored" for a in sim.agents.values() for _, kind, _ in a.history)
    assert r["metrics"]["information"]["never_detected"] == 0


def test_expedite_is_a_logistics_decision_and_costs_extra():
    d = [Disruption("transport_delay", 20, 40, None, 4)]
    on = run(disruptions=d, horizon=100)[1]["metrics"]
    off = run(disruptions=d, horizon=100, policy={"expedite": False})[1]["metrics"]
    assert on["logistics"]["decisions"].get("expedite", 0) > 0 and on["costs"]["expedite"] > 0
    assert off["costs"]["expedite"] == 0 and "expedite" not in off["logistics"]["decisions"]


def test_partial_acceptance_makes_buyers_split_orders_across_suppliers():
    def small_s1(nodes):
        for n in nodes:
            if n.key == "S1":
                n.capacity = 40
    sim, r = run(mod=small_s1, horizon=100)
    sr = r["metrics"]["supplier_reliability"]
    assert sr["S1"]["units_rejected"] > 0 and sr["S2"]["units"] > 0           # S1 can't cover M1, S2 picks up the rest
    assert r["metrics"]["fill_rate"] > 0.9


def test_order_acks_carry_promises_buyers_can_check():
    sim, r = run(horizon=80)
    m1 = sim.agents["M1"]
    assert any(k == "order" for _, k, _ in m1.history)
    assert all(0.0 <= c.fill <= 1.0 for c in m1.cards.values())


# =============================== disruption recovery ==============================================
def test_buyers_switch_away_and_come_back_after_an_outage():
    _, r = run(disruptions=[Disruption("supplier_outage", 30, 40, "S1")], horizon=170)
    sw = [(e["day"], e["target"]) for e in r["events"] if e["type"] == "SUPPLIER_SWITCH" and e["node"] == "M1"]
    assert any(t == "S2" and 30 <= d <= 45 for d, t in sw)
    assert any(t == "S1" and d >= 70 for d, t in sw)                            # returns to the cheaper supplier


def test_recovery_beats_a_naive_buyer():
    def lean(nodes):
        for n in nodes:
            if n.key == "S2":
                n.capacity = 90
            if n.type != "supplier":
                n.initial_inventory //= 2
    d = [Disruption("supplier_outage", 30, 60, "S1")]
    smart = statistics.mean(run(disruptions=d, mod=lean, seed=s, horizon=160)[1]["metrics"]["fill_rate"] for s in range(1, 4))
    naive = statistics.mean(run(disruptions=d, mod=lean, seed=s, horizon=160,
                                policy={"learning": "advertised", "rerouting": False})[1]["metrics"]["fill_rate"] for s in range(1, 4))
    assert smart > naive + 0.2, (smart, naive)


def test_partial_outage_reduces_but_does_not_stop_a_supplier():
    full = run(disruptions=[Disruption("supplier_outage", 20, 40, "S1", 1.0)], horizon=80)[0]
    half = run(disruptions=[Disruption("supplier_outage", 20, 40, "S1", 0.5)], horizon=80)[0]
    assert full.agents["S1"].env.condition(30).down is True
    c = half.agents["S1"].env.condition(30)
    assert not c.down and c.cap_mult == pytest.approx(0.5)


def test_disruption_severity_ramps_up_and_down():
    d = Disruption("capacity_loss", 10, 10, "W1", 0.2, ramp=3)
    prof = [round(d.severity(x), 2) for x in range(8, 22)]
    assert prof == [0, 0, .25, .5, .75, 1, 1, 1, 1, .75, .5, .25, 0, 0]
    sim = build(disruptions=[d])
    assert sim._condition("W1", 10).cap_mult > sim._condition("W1", 13).cap_mult > 0.19
    assert Disruption("supplier_outage", 0, 5).severity(2) == 1.0


def test_ramped_outage_is_gentler_than_a_sudden_one():
    sudden = run(disruptions=[Disruption("capacity_loss", 30, 30, "W1", 0.05)], horizon=100)[1]["metrics"]["lost_sales"]
    ramped = run(disruptions=[Disruption("capacity_loss", 30, 30, "W1", 0.05, ramp=10)], horizon=100)[1]["metrics"]["lost_sales"]
    assert ramped <= sudden


# =============================== reproducibility ==================================================
def test_same_seed_gives_identical_results():
    a, b = run(disruptions=OUT(), seed=7)[1], run(disruptions=OUT(), seed=7)[1]
    assert a == b


def test_different_seeds_differ():
    assert run(seed=1)[1]["metrics"]["total_demand"] != run(seed=2)[1]["metrics"]["total_demand"]


def test_demand_is_coupled_across_scenarios_with_the_same_seed():
    a = run()[1]["timeseries"]
    b = run(disruptions=[Disruption("demand_spike", 30, 5, "R1", 2.0)])[1]["timeseries"]
    assert [x["demand"] for x in a[:30]] == [x["demand"] for x in b[:30]]
    assert [x["demand"] for x in a[36:]] == [x["demand"] for x in b[36:]]


@pytest.mark.parametrize("order", ["reversed", "shuffled"])
def test_stepping_order_cannot_change_the_outcome(order):
    import random

    def reorder(keys):
        if order == "reversed":
            return list(reversed(keys))
        random.Random(5).shuffle(keys)
        return keys
    base = run(disruptions=OUT(), seed=3)[1]
    alt = run(disruptions=OUT(), seed=3, step_order=reorder)[1]
    key = lambda e: (e["day"], e["type"], e["node"], e["target"] or "", e["qty"], e["reason"])
    assert alt["metrics"]["fill_rate"] == base["metrics"]["fill_rate"]
    assert alt["timeseries"] == base["timeseries"]
    assert sorted(alt["events"], key=key) == sorted(base["events"], key=key)
    assert alt["metrics"]["costs"] == base["metrics"]["costs"]


def test_all_agents_are_independent_of_agent_creation_for_unrelated_nodes():
    # adding an unrelated retailer must not change the other retailers' demand draws
    sim_a = build()
    r1_a = [sim_a.agents["R1"].env.uniform("demand", d) for d in range(20)]
    nodes = [NodeSpec.from_dict(n) for n in copy.deepcopy(T["nodes"])]
    nodes.append(NodeSpec("R5", "extra", "retailer", demand_mean=5, initial_inventory=20, reorder_point=10, order_up_to=30))
    lanes = [LaneSpec.from_dict(l) for l in T["lanes"]] + [LaneSpec("D1", "R5", 1)]
    sim_b = AgentSimulation(nodes, lanes, 20, 1)
    assert r1_a == [sim_b.agents["R1"].env.uniform("demand", d) for d in range(20)]


# =============================== inventory conservation ===========================================
COMBOS = [
    [], OUT(), [Disruption("supplier_outage", 20, 30, None)],
    [Disruption("supplier_outage", 20, 30, "S1"), Disruption("demand_spike", 25, 30, None, 2.5)],
    [Disruption("transport_delay", 10, 50, None, 5), Disruption("capacity_loss", 25, 30, "W1", 0.05, 5)],
    [Disruption("capacity_loss", 10, 60, "M1", 0.0), Disruption("supplier_outage", 30, 30, "S2", 0.6)],
]
POLICIES = [
    {}, {"outage_signalling": "silent"}, {"rerouting": False}, {"replenishment": "s_S"},
    {"learning": "advertised"}, {"expedite": False, "status_delay": 9, "ack_delay": 3},
]


@pytest.mark.parametrize("seed", [1, 2])
@pytest.mark.parametrize("combo", range(len(COMBOS)))
@pytest.mark.parametrize("pol", range(len(POLICIES)))
def test_conservation_and_invariants_every_day(seed, combo, pol):
    sim = build(horizon=100, seed=seed, disruptions=COMBOS[combo], policy=POLICIES[pol], check=True)
    r = sim.run()                                    # raises AssertionError on any daily invariant violation
    c = r["metrics"]["conservation"]
    assert c["initial_stock"] + c["supplied"] == c["served"] + c["final_stock"] + c["in_transit"]


def test_conservation_with_tight_storage_and_refusals():
    for seed in range(1, 4):
        r = run(mod=tight_storage, seed=seed, horizon=120, disruptions=[Disruption("supplier_outage", 20, 30, "S1")])[1]
        c = r["metrics"]["conservation"]
        assert c["initial_stock"] + c["supplied"] == c["served"] + c["final_stock"] + c["in_transit"]


def test_bom_ratio_two_stays_non_negative():
    def two(nodes):
        for n in nodes:
            if n.type == "manufacturer":
                n.bom_ratio = 2.0
    sim, r = run(mod=two, horizon=100, check=False)
    m1 = sim.agents["M1"]
    assert m1.raw >= 0 and m1.inv >= 0 and r["metrics"]["fill_rate"] > 0.5


def test_costs_reconcile_with_the_event_log():
    sim, r = run(disruptions=OUT(), horizon=120)
    ev, ts, c = r["events"], r["timeseries"], r["metrics"]["costs"]
    spec = sim.specs
    hold = sum(row["inventory_by_node"][k] * spec[k].holding_cost for row in ts for k in row["inventory_by_node"])
    assert c["holding"] == pytest.approx(hold, abs=0.01)
    assert c["stockout"] == pytest.approx(sum(e["qty"] * spec[e["node"]].stockout_penalty for e in ev if e["type"] == "STOCKOUT"), abs=0.01)
    lane = {(l.source, l.target): l for l in (LaneSpec.from_dict(x) for x in T["lanes"])}
    sent = [e for e in ev if e["type"] == "SHIPMENT_SENT" and not e["reason"].startswith("RETURN")]
    assert c["transport"] == pytest.approx(sum(e["qty"] * lane[(e["node"], e["target"])].unit_cost for e in sent), abs=0.01)
    assert c["purchase"] == pytest.approx(sum(e["qty"] * spec[e["node"]].unit_cost for e in sent if spec[e["node"]].type == "supplier"), abs=0.01)
    assert c["total"] == pytest.approx(c["holding"] + c["transport"] + c["expedite"] + c["stockout"] + c["purchase"], abs=0.02)
    m = r["metrics"]
    # 2026-11-16: the old definition (revenue - all costs) is now reported as `cash_profit`; `gross_profit` is accrual
    # (revenue - cost of goods sold). The identity this test always guarded is unchanged, under its new name.
    assert m["cash_profit"] == pytest.approx(m["revenue"] - c["total"], abs=0.02)
    assert m["revenue"] == pytest.approx(m["total_served"] * 30, abs=0.01)


# =============================== bullwhip, cost realism, validation =============================
def bull(policy, seeds=(1, 2, 3), tier="manufacturer"):
    return statistics.mean(run(policy=policy, seed=s, horizon=150)[1]["metrics"]["bullwhip"]["ratio"][tier] for s in seeds)


def test_forecast_based_smoothing_damps_the_bullwhip_effect():
    assert bull({}) < 0.6 * bull({"replenishment": "s_S"})
    assert bull({"smoothing_days": 6.0}) < bull({"smoothing_days": 1.0})


def test_lost_sales_cost_more_than_a_purchase_so_disruption_lowers_profit():
    base = run(horizon=150)[1]["metrics"]["gross_profit"]
    hit = run(horizon=150, disruptions=[Disruption("supplier_outage", 30, 50, None)])[1]["metrics"]["gross_profit"]
    assert hit < base
    r = TEMPLATES["four_tier"]()
    ret = next(n for n in r["nodes"] if n["type"] == "retailer")
    sup = next(n for n in r["nodes"] if n["type"] == "supplier")
    assert ret["unit_price"] > sup["unit_cost"] and ret["stockout_penalty"] > 0


def test_supplier_metrics_include_acceptance_and_on_time_delivery():
    _, r = run(horizon=120, mod=lambda ns: [setattr(n, "capacity", 60) for n in ns if n.key == "S1"])
    s1 = r["metrics"]["supplier_reliability"]["S1"]
    for k in ("shipments", "on_time", "units", "on_time_units_pct", "orders_received", "units_ordered", "units_accepted",
              "units_rejected", "acceptance_rate", "cancelled_units", "own_otd_estimate"):
        assert k in s1
    assert 0 < s1["acceptance_rate"] < 1 and s1["on_time_units_pct"] > 0.5


def test_policy_validation():
    assert validate_policy({"engine": "agent", "status_delay": 3, "rerouting": False}) == []
    assert validate_policy({"engine": "x"}) and validate_policy({"status_delay": 0}) and validate_policy({"nope": 1})
    assert validate_policy({"rerouting": "yes"}) and validate_policy({"allocation": "random"})
    assert validate_policy({"allocation": None}) == []


def test_ramp_and_outage_magnitude_validation():
    nodes = [NodeSpec.from_dict(n) for n in T["nodes"]]
    assert validate_disruptions(nodes, [Disruption("supplier_outage", 1, 5, "S1", 1.5)])
    assert validate_disruptions(nodes, [Disruption("capacity_loss", 1, 5, "W1", 0.5, ramp=-1)])
    assert validate_disruptions(nodes, [Disruption("supplier_outage", 1, 5, "S1", 0.5, ramp=3)]) == []


# =============================== decision history output ==========================================
def test_run_returns_every_agents_decision_history():
    sim, r = run(disruptions=OUT(), horizon=100)
    dec = r["decisions"]
    agents = {d["agent"] for d in dec}
    assert {"S1", "M1", "W1", "D1", "R1", "LOGISTICS"} <= agents
    assert [(d["day"], d["agent"]) for d in dec] == sorted((d["day"], d["agent"]) for d in dec)
    for key, a in sim.agents.items():
        assert sum(1 for d in dec if d["agent"] == key) == len(a.history)
        assert len(a.history) <= a.HISTORY_CAP
    assert all(d["reason"] and d["kind"] for d in dec)
    assert any(d["agent"] == "S1" and d["kind"] == "went_down" and d["day"] == 30 for d in dec)


def test_decision_history_is_deterministic():
    assert run(seed=2)[1]["decisions"] == run(seed=2)[1]["decisions"]
