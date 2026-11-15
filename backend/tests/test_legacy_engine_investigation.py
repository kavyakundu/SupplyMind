"""PC-34 investigation: why the legacy engine loses ~26 % of sales on a healthy dense network where the agent engine loses < 1 %.

These are CHARACTERISATION tests with hand-calculated expectations. They document how the legacy engine really behaves (and
why), they do not force it to match the agent engine. Findings: docs/LEGACY_ENGINE_INVESTIGATION.md.
Constant demand is obtained by replacing the Poisson draw with its mean, so every expectation below is exact arithmetic."""
import copy
from collections import Counter

import pytest

import supplymind.engine.agents as agents_mod
import supplymind.engine.simulation as legacy_mod
from supplymind.engine import AgentSimulation, LaneSpec, NodeSpec, Simulation


@pytest.fixture(autouse=True)
def constant_demand(monkeypatch):
    monkeypatch.setattr(legacy_mod, "poisson_ppf", lambda lam, u: round(lam))
    monkeypatch.setattr(agents_mod, "poisson_ppf", lambda lam, u: round(lam))


def node(key, typ, **kw):
    return NodeSpec.from_dict(dict(key=key, name=key, type=typ, **kw))


def run(nodes, lanes, H, engine="legacy", seed=1, check=True):
    if engine == "legacy":
        sim = Simulation(nodes, lanes, H, seed, [], {}, check_invariants=check)
    else:
        sim = AgentSimulation(nodes, lanes, H, seed, [], {"engine": "agent"}, check_invariants=check)
    return sim, sim.run()


def supplier_retailer(lead, supplier_cap=10_000, demand=18, s=45, S=100, init=60, reliability=1.0):
    return ([node("S", "supplier", capacity=supplier_cap, reliability=reliability, unit_cost=10),
             node("R", "retailer", initial_inventory=init, reorder_point=s, order_up_to=S, demand_mean=demand, unit_price=30, stockout_penalty=10)],
            [LaneSpec("S", "R", lead, 0.4, 100_000)])


def series(r, key):
    return [t["inventory_by_node"][key] for t in r["timeseries"]]


def lost(r):
    return [t["demand"] - t["served"] for t in r["timeseries"]]


# ===================================== 1. retailer replenishment and lead time (hand-calculated) ===============
def test_retailer_replenishment_with_lead_time_two_has_no_stockouts_hand_calculation():
    """Demand 18/day, (s,S) = (45,100), start 60, lead 2, unlimited supplier. The engine's day: receive, sell, decide, ship.
    day0 sell -> 42, pos 42 <= 45 -> order 100-42 = 58 (arrives day 2); day1 24 (position 24+58 = 82, no order);
    day2 receive 58 -> 82, sell -> 64; day3 46 (> 45, no order); day4 28 -> order 72 (arrives day 6); day5 10;
    day6 receive 72 -> 82, sell -> 64.   Lowest stock 10, never negative: no lost sales."""
    n, l = supplier_retailer(lead=2)
    _, r = run(n, l, 8)
    assert series(r, "R")[:7] == [42, 24, 64, 46, 28, 10, 64]
    assert sum(lost(r)) == 0 and r["metrics"]["fill_rate"] == 1.0


def test_retailer_replenishment_with_lead_time_four_loses_sales_hand_calculation():
    """Same retailer, lead 4. day0 42 -> order 58 (arrives day 4); day1 24; day2 6; day3 demand 18 > 6: sell 6, LOSE 12 -> 0;
    day4 receive 58 -> 58, sell -> 40, order 100-40 = 60 (arrives day 8); day5 22; day6 4; day7 sell 4, LOSE 14 -> 0;
    day8 receive 60 -> 42 -> order 58 (arrives day 12); day9 24; day10 6; day11 LOSE 12; day12 receive 58 -> 40 ...
    Cycle of 8 days loses 12 + 14 = 26 of 144 -> long-run fill 1 - 26/144 = 0.8194: the fixed s=45 does not cover a 4-day lead."""
    n, l = supplier_retailer(lead=4)
    _, r = run(n, l, 13)
    assert series(r, "R") == [42, 24, 6, 0, 40, 22, 4, 0, 42, 24, 6, 0, 40]
    assert lost(r) == [0, 0, 0, 12, 0, 0, 0, 14, 0, 0, 0, 12, 0]
    _, long_ = run(n, l, 800)
    assert long_["metrics"]["fill_rate"] == pytest.approx(1 - 26 / 144, abs=0.01)


def test_lost_sales_grow_with_lead_time_when_the_reorder_point_is_fixed():
    fills = []
    for lead in (1, 2, 3, 4, 6, 8):
        n, l = supplier_retailer(lead=lead)
        fills.append(run(n, l, 400)[1]["metrics"]["fill_rate"])
    assert fills[0] == fills[1] == 1.0 and fills == sorted(fills, reverse=True) and fills[-1] < 0.8


def test_the_agent_engine_adapts_its_reorder_level_to_the_lead_time_the_legacy_engine_does_not():
    n, l = supplier_retailer(lead=4)
    legacy_fill = run(n, l, 400)[1]["metrics"]["fill_rate"]
    agent_fill = run(*supplier_retailer(lead=4), 400, engine="agent")[1]["metrics"]["fill_rate"]
    assert legacy_fill < 0.85 and agent_fill > 0.97


# ===================================== 2. supplier and manufacturer capacity ======================================
def test_supplier_capacity_caps_the_whole_chain_hand_calculation():
    """Supplier ships at most 10/day; demand 18/day. Steady state sells exactly the capacity: 10/day."""
    n, l = supplier_retailer(lead=1, supplier_cap=10)
    sim, r = run(n, l, 300)
    assert max(t["served"] for t in r["timeseries"][100:]) <= 10 and min(t["served"] for t in r["timeseries"][100:]) >= 9
    shipped = sum(e["qty"] for e in r["events"] if e["type"] == "SHIPMENT_SENT" and e["node"] == "S")
    assert shipped <= 10 * 300
    assert r["metrics"]["fill_rate"] == pytest.approx(10 / 18, abs=0.05)


def test_manufacturer_production_capacity_is_a_hard_ceiling_hand_calculation():
    """S -> M -> R; the factory can make 10/day (also its shipping ceiling), demand 18/day. Production never exceeds 10/day and
    the retailer sells 10/day in steady state."""
    nodes = [node("S", "supplier", capacity=1000, reliability=1.0, unit_cost=10),
             node("M", "manufacturer", capacity=10, initial_inventory=50, reorder_point=100, order_up_to=300, holding_cost=0.1),
             node("R", "retailer", initial_inventory=60, reorder_point=45, order_up_to=100, demand_mean=18, unit_price=30, stockout_penalty=10)]
    lanes = [LaneSpec("S", "M", 1, 0.4, 100_000), LaneSpec("M", "R", 1, 0.4, 100_000)]
    _, r = run(nodes, lanes, 300)
    prod = Counter()
    for e in r["events"]:
        if e["type"] == "PRODUCTION":
            prod[e["day"]] += e["qty"]
    assert max(prod.values()) <= 10 and sum(prod.values()) <= 10 * 300
    assert 9 <= sum(t["served"] for t in r["timeseries"][100:200]) / 100 <= 10.01


# ===================================== 3. multi-tier ordering with ample capacity =================================
def test_multi_tier_chain_with_ample_capacity_delivers_full_service_and_flow_balances():
    nodes = [node("S", "supplier", capacity=5000, reliability=1.0, unit_cost=10),
             node("M", "manufacturer", capacity=5000, initial_inventory=300, reorder_point=150, order_up_to=500),
             node("W", "warehouse", capacity=5000, initial_inventory=200, reorder_point=120, order_up_to=400),
             node("R", "retailer", initial_inventory=60, reorder_point=60, order_up_to=120, demand_mean=18, unit_price=30, stockout_penalty=10)]
    lanes = [LaneSpec("S", "M", 2, 0.4, 100_000), LaneSpec("M", "W", 2, 0.4, 100_000), LaneSpec("W", "R", 1, 0.4, 100_000)]
    H = 300
    _, r = run(nodes, lanes, H)
    assert r["metrics"]["fill_rate"] == 1.0 and r["metrics"]["total_served"] == 18 * H
    shipped = Counter()
    for e in r["events"]:
        if e["type"] == "SHIPMENT_SENT":
            shipped[e["node"]] += e["qty"]
    # each tier ships what the tier below consumes, up to the stock it holds or is moving: |shipped - demand x H| < order-up-to level
    for k, S_level in (("W", 120), ("M", 400), ("S", 500)):
        assert abs(shipped[k] - 18 * H) <= S_level


# ===================================== 4. THE ROOT CAUSE: capacity-blind single sourcing with a key tie-break ======
def two_suppliers(first="S0", second="S1", cap=10, rel=(0.95, 0.95)):
    nodes = [node(first, "supplier", capacity=cap, reliability=rel[0], unit_cost=10), node(second, "supplier", capacity=cap, reliability=rel[1], unit_cost=10),
             node("R", "retailer", initial_inventory=60, reorder_point=45, order_up_to=100, demand_mean=18, unit_price=30, stockout_penalty=10)]
    lanes = [LaneSpec(first, "R", 1, 0.4, 100_000), LaneSpec(second, "R", 1, 0.4, 100_000)]
    return nodes, lanes


def shipped_by(r):
    c = Counter()
    for e in r["events"]:
        if e["type"] == "SHIPMENT_SENT" and e["node"].startswith("S") and not e["reason"].startswith("RETURN"):
            c[e["node"]] += e["qty"]
    return c


def test_legacy_sends_every_order_to_one_supplier_even_when_an_identical_idle_one_exists():
    """Two identical suppliers, 10/day each, one retailer needing 18/day: 20/day of supply exists. The legacy engine ranks them
    equally, breaks the tie by key, and orders only from 'S0' -> 10/day arrives, fill ~ 10/18. The agent engine uses both."""
    n, l = two_suppliers()
    _, leg = run(n, l, 300)
    assert shipped_by(leg)["S1"] == 0 and shipped_by(leg)["S0"] > 2000
    assert leg["metrics"]["fill_rate"] == pytest.approx(10 / 18, abs=0.05)
    _, ag = run(*two_suppliers(), 300, engine="agent")
    assert shipped_by(ag)["S0"] > 500 and shipped_by(ag)["S1"] > 500
    assert ag["metrics"]["fill_rate"] > 0.9


def test_the_supplier_that_is_chosen_is_decided_by_rank_then_by_key_not_by_available_capacity():
    n, l = two_suppliers(first="B", second="A")                   # identical suppliers named in the opposite order
    n[0].key, n[1].key = "SB", "SA"
    l[0].source, l[1].source = "SB", "SA"
    _, leg = run(n, l, 200)
    assert shipped_by(leg)["SB"] == 0 and shipped_by(leg)["SA"] > 1000          # lowest key wins the tie
    better = two_suppliers(rel=(0.90, 0.99))                                   # a strictly better supplier wins regardless of key
    _, leg2 = run(*better, 200)
    assert shipped_by(leg2)["S0"] == 0 and shipped_by(leg2)["S1"] > 1000


def test_legacy_ignores_the_queue_at_the_supplier_it_has_chosen():
    """The chosen supplier's backlog grows without limit-ish while the other has nothing to do (no capacity-aware ordering)."""
    n, l = two_suppliers()
    sim, _ = run(n, l, 300)
    assert sim.agents["S0"].backlog > 0 and sim.agents["S1"].backlog == 0


# ===================================== 5. the dense network: decomposition of the 26 % ============================
def dense(n_ret=30, n_dist=6, n_wh=3, n_man=2, n_sup=4):
    """The audit's 45-node network: every tier has several IDENTICAL nodes; retailers have 2 distributors."""
    nodes, lanes = [], []
    for i in range(n_sup):
        nodes.append(node(f"S{i}", "supplier", capacity=400, reliability=0.95, unit_cost=10))
    for i in range(n_man):
        nodes.append(node(f"M{i}", "manufacturer", capacity=500, initial_inventory=600, reorder_point=500, order_up_to=1200, storage_capacity=3000))
    for i in range(n_wh):
        nodes.append(node(f"W{i}", "warehouse", capacity=600, initial_inventory=600, reorder_point=400, order_up_to=1000, storage_capacity=3000))
    for i in range(n_dist):
        nodes.append(node(f"D{i}", "distributor", capacity=300, initial_inventory=300, reorder_point=200, order_up_to=500, storage_capacity=1500))
    for i in range(n_ret):
        nodes.append(node(f"R{i}", "retailer", initial_inventory=60, reorder_point=45, order_up_to=100, demand_mean=18, unit_price=30,
                          stockout_penalty=10, storage_capacity=300))
    add = lambda s, t: lanes.append(LaneSpec(s, t, 2, 0.4, 100_000))
    for m in range(n_man):
        for s in range(n_sup):
            add(f"S{s}", f"M{m}")
    for w in range(n_wh):
        for m in range(n_man):
            add(f"M{m}", f"W{w}")
    for d in range(n_dist):
        for w in range(n_wh):
            add(f"W{w}", f"D{d}")
    for r in range(n_ret):
        add(f"D{r % n_dist}", f"R{r}")
        add(f"D{(r + 1) % n_dist}", f"R{r}")
    return nodes, lanes


def fill(nodes, lanes, engine="legacy", H=240):
    return run(copy.deepcopy(nodes), lanes, H, engine, check=False)[1]["metrics"]["fill_rate"]


def with_(nodes, caps=None, retailer_policy=None):
    ns = copy.deepcopy(nodes)
    for x in ns:
        if caps and x.type in caps:
            x.capacity = caps[x.type]
        if retailer_policy and x.type == "retailer":
            x.reorder_point, x.order_up_to = retailer_policy
    return ns


def test_dense_network_the_legacy_chain_runs_through_a_single_node_per_tier(monkeypatch):
    """Evidence for the root cause on the investigated dense network (Poisson demand restored): ONE supplier (S0) ships 400/day = its capacity,
    the other three ship nothing; only one manufacturer ever orders; demand is 540/day."""
    monkeypatch.undo()                                           # real (stochastic) demand, as in the investigation
    nodes, lanes = dense()
    sim, r = run(nodes, lanes, 200, check=False)
    shipped = shipped_by(r)
    assert set(shipped) == {"S0"} and shipped["S0"] == pytest.approx(400 * 200, rel=0.01)
    buyers = Counter(e["node"] for e in r["events"] if e["type"] == "ORDER_PLACED" and e["node"].startswith("M"))
    assert set(buyers) == {"M0"}                                 # M1 (600 units of stock) is never used
    assert sim.agents["M1"].inv == 600
    assert r["metrics"]["fill_rate"] == pytest.approx(0.74, abs=0.02)          # 400 of ~540 units/day


def test_dense_network_decomposition_of_the_shortfall(monkeypatch):
    """Removing the capacity bottlenecks one by one, then fixing the retailer policy (measured, 240 days, seed 1):
         baseline 0.74 -> suppliers ample 0.91 -> + manufacturers ample 0.96 -> + warehouses/distributors ample 0.98
         -> + retailer (s,S) sized for the 2-day lead 0.995 (the agent engine on the same network: 0.99)."""
    monkeypatch.undo()
    nodes, lanes = dense()
    base = fill(nodes, lanes)
    sup = fill(with_(nodes, {"supplier": 5000}), lanes)
    sup_man = fill(with_(nodes, {"supplier": 5000, "manufacturer": 5000}), lanes)
    all_caps = {"supplier": 5000, "manufacturer": 5000, "warehouse": 5000, "distributor": 5000}
    ample = fill(with_(nodes, all_caps), lanes)
    sized = fill(with_(nodes, all_caps, (80, 160)), lanes)
    assert base < 0.76 < 0.90 < sup < 0.93 and sup_man > 0.95 and ample > 0.97 and sized > 0.99
    assert fill(nodes, lanes, "agent") > 0.98                    # same demand, same capacities: the agent engine spreads the load
    assert fill(with_(nodes, {"manufacturer": 5000}), lanes) < 0.76        # fixing a downstream tier alone changes nothing: the supplier is the bottleneck


def test_the_shortfall_vanishes_when_no_single_node_is_a_bottleneck_in_the_legacy_engine_itself(monkeypatch):
    """A fair test of the engine's own arithmetic: with capacities no tier can exhaust and a reorder point that covers the lead time,
    the legacy engine reaches the same service as the agent engine. So the engine is not broken; its ordering policy is limited."""
    monkeypatch.undo()
    nodes, lanes = dense()
    caps = {"supplier": 5000, "manufacturer": 5000, "warehouse": 5000, "distributor": 5000}
    assert abs(fill(with_(nodes, caps, (80, 160)), lanes) - fill(with_(nodes, caps), lanes, "agent")) < 0.01
