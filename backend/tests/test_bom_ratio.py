"""PC-06: bom_ratio semantics, material/finished-goods conservation and accounting, hand-calculated, in both engines.
Semantics and equations: docs/METRICS_METHODOLOGY.md §6. Constant demand (Poisson draw replaced by its mean) keeps the arithmetic exact."""
import math
import random
from fractions import Fraction

import pytest

import supplymind.engine.agents as agents_mod
import supplymind.engine.simulation as legacy_mod
from supplymind.engine import AgentSimulation, Disruption, LaneSpec, NodeSpec, Simulation, TEMPLATES
from supplymind.engine.accounting import bom_basis, build_accounting
from supplymind.engine.production import as_ratio, plan_production

BOMS = [1, 2, 0.5, 1.5, 2.5, 0.4, 0.7, 1.1]            # integer, fractional < 1, fractional > 1, and a decimal that is inexact in binary


@pytest.fixture(autouse=True)
def constant_demand(monkeypatch):
    monkeypatch.setattr(legacy_mod, "poisson_ppf", lambda lam, u: round(lam))
    monkeypatch.setattr(agents_mod, "poisson_ppf", lambda lam, u: round(lam))


def exact_ceil(bom, produced):
    """ceil(bom x produced) in exact decimal arithmetic (the way a user reads '1.1')."""
    return math.ceil(Fraction(str(bom)) * produced)


# ======================================= 1. the production rule (pure, hand-calculated) ================
def test_semantics_bom_ratio_is_raw_units_consumed_per_finished_unit():
    assert plan_production(raw=7, produced=0, consumed=0, bom=2.0, capacity=100) == (3, 6)      # 7 raw / 2 = 3 units using 6; 1 raw left
    assert plan_production(raw=7, produced=0, consumed=0, bom=0.5, capacity=100) == (14, 7)     # 1 raw makes 2 units
    assert plan_production(raw=10, produced=0, consumed=0, bom=1.0, capacity=100) == (10, 10)


@pytest.mark.parametrize("raw,cap,expected", [(10, 4, (4, 4)), (10, 20, (10, 10)), (0, 5, (0, 0)), (3, 0, (0, 0))])
def test_bom_one_is_the_plain_min_of_capacity_and_raw(raw, cap, expected):
    assert plan_production(raw, 0, 0, 1.0, cap) == expected


def test_capacity_and_raw_both_limit_production():
    assert plan_production(raw=100, produced=0, consumed=0, bom=2.0, capacity=10) == (10, 20)    # capacity binds
    assert plan_production(raw=5, produced=0, consumed=0, bom=2.0, capacity=10) == (2, 4)        # raw binds (1 raw left over)


def test_half_a_raw_unit_per_finished_unit_never_produces_free_goods_and_never_wastes_material():
    """bom 0.5, one finished unit per day (the old code rounded 0.5 to 0 raw: unlimited free production). Now:
    day1: raw 1 -> make 1, consume ceil(0.5) = 1 (credit 0.5);  day2: raw 0 -> make 1, consume ceil(1.0) - 1 = 0 (uses the credit);
    day3: raw 0, credit used up -> cannot make;  day4: raw 1 -> make 1, consume ceil(1.5) - 1 = 1."""
    produced = consumed = 0
    steps = []
    for raw in (1, 0, 0, 1):
        q, need = plan_production(raw, produced, consumed, 0.5, 1)
        steps.append((q, need))
        produced, consumed = produced + q, consumed + need
    assert steps == [(1, 1), (1, 0), (0, 0), (1, 1)] and (produced, consumed) == (3, 2) and consumed == math.ceil(0.5 * produced)


def test_cumulative_consumption_for_fractional_ratios_hand_calculation():
    """Plenty of raw, 1 unit/day at bom 1.5: cumulative consumption ceil(1.5 n) = 2, 3, 5, 6, 8, 9 -> per day 2,1,2,1,2,1.
    7 units/day at bom 2.5: ceil(17.5 n) = 18, 35, 53, 70 -> per day 18, 17, 18, 17."""
    for bom, cap, per_day in ((1.5, 1, [2, 1, 2, 1, 2, 1]), (2.5, 7, [18, 17, 18, 17])):
        produced = consumed = 0
        got = []
        for _ in per_day:
            q, need = plan_production(10_000, produced, consumed, bom, cap)
            got.append(need)
            produced, consumed = produced + q, consumed + need
        assert got == per_day and consumed == exact_ceil(bom, produced)


def test_a_decimal_ratio_is_read_as_typed_not_as_its_binary_approximation():
    """1.1 x 50 is 55.00000000000001 in binary floating point: a naive ceil would consume 56 raw units for 50 finished units."""
    assert 1.1 * 50 > 55 and math.ceil(1.1 * 50) == 56
    assert plan_production(raw=1000, produced=0, consumed=0, bom=1.1, capacity=50) == (50, 55)
    assert plan_production(raw=1000, produced=0, consumed=0, bom=2.2, capacity=25) == (25, 55)
    assert as_ratio(1.1) == Fraction(11, 10) and as_ratio(0.7) == Fraction(7, 10)


def test_production_invariants_hold_for_random_states():
    rng = random.Random(5)
    for _ in range(3000):
        bom = rng.choice(BOMS + [0.25, 3.0, 0.75, 1.25, 10.0, 0.05])
        produced, consumed = 0, 0
        for _ in range(rng.randint(1, 25)):
            raw, cap = rng.randint(0, 300), rng.randint(0, 40)
            q, need = plan_production(raw, produced, consumed, bom, cap)
            assert 0 <= q <= cap and 0 <= need <= raw                                            # never more than capacity or material on hand
            produced, consumed = produced + q, consumed + need
            assert consumed == exact_ceil(bom, produced)                                          # exact cumulative consumption
            assert 0 <= consumed - Fraction(str(bom)) * produced < 1                              # production credit is under one raw unit
            if q < cap:                                                                           # production is maximal: one more would not fit
                assert exact_ceil(bom, produced + 1) - consumed > raw - need


def test_bom_one_matches_the_previous_arithmetic_exactly_for_random_states():
    rng = random.Random(9)
    for _ in range(2000):
        raw, cap = rng.randint(0, 500), rng.randint(0, 500)
        base = rng.randint(0, 1000)                                                               # produced == consumed always when bom is 1
        assert plan_production(raw, base, base, 1.0, cap) == (min(cap, raw), min(cap, raw))


def test_bom_three_hand_calculation():
    """bom_ratio = 3 (an integer ratio above 2): every finished unit needs exactly 3 raw units.
    raw 10 -> floor(10/3) = 3 units using 9 (1 raw left); raw 9 -> 3 units using 9; raw 2 -> none;
    capacity 2 with plenty of raw -> 2 units using 6; cumulative over 4 days at capacity 2: 6, 6, 6, 6 raw (exactly 3 per unit)."""
    assert plan_production(raw=10, produced=0, consumed=0, bom=3.0, capacity=100) == (3, 9)
    assert plan_production(raw=9, produced=0, consumed=0, bom=3.0, capacity=100) == (3, 9)
    assert plan_production(raw=2, produced=0, consumed=0, bom=3.0, capacity=100) == (0, 0)
    produced = consumed = 0
    per_day = []
    for _ in range(4):
        q, need = plan_production(1000, produced, consumed, 3.0, 2)
        per_day.append((q, need))
        produced, consumed = produced + q, consumed + need
    assert per_day == [(2, 6)] * 4 and consumed == 3 * produced == 24


@pytest.mark.parametrize("engine", ["legacy", "agent"])
def test_bom_three_in_both_engines_conserves_and_prices_exactly(engine):
    """3 raw units per finished unit, ample plant: raw received = raw left + 3 x finished made; COGS = 3 x raw price x units sold."""
    sim, r = run(engine, *chain(3), H=40)
    c, a = r["metrics"]["conservation"], r["metrics"]["accounting"]
    assert c["raw_consumed"] == 3 * c["finished_produced"] and c["conversion_difference"] == 2 * c["finished_produced"]
    assert c["initial_stock"] + c["supplied"] == c["served"] + c["final_stock"] + c["in_transit"] + c["conversion_difference"]
    assert received_by_m(r) == sim.agents["M"].raw + c["raw_consumed"]
    v = a["purchases"]["value"] / a["purchases"]["units"]
    assert a["production"]["effective_bom"] == 3.0 and a["valuation_exact"] is True
    assert a["cogs"] == pytest.approx(3 * v * r["metrics"]["total_served"], abs=0.05)


# ======================================= 2. engine hand-calculated scenarios ============================
def chain(bom, m_cap=1000, s_cap=10_000, demand=30, m_init=0, manufacturers=1):
    nodes = [NodeSpec.from_dict(dict(key="S", name="S", type="supplier", capacity=s_cap, reliability=1.0, unit_cost=10)),
             NodeSpec.from_dict(dict(key="R", name="R", type="retailer", initial_inventory=60, reorder_point=45, order_up_to=100, demand_mean=demand,
                                     unit_price=30, stockout_penalty=10))]
    lanes = []
    for i in range(manufacturers):
        nodes.append(NodeSpec.from_dict(dict(key=f"M{i}" if manufacturers > 1 else "M", name="M", type="manufacturer", capacity=m_cap, initial_inventory=m_init,
                                             reorder_point=60, order_up_to=200, bom_ratio=bom[i] if isinstance(bom, list) else bom)))
        k = f"M{i}" if manufacturers > 1 else "M"
        lanes += [LaneSpec("S", k, 1, 0.4, 100_000), LaneSpec(k, "R", 1, 0.4, 100_000)]
    return nodes, lanes


def run(engine, nodes, lanes, H=40, seed=1, check=True, dis=None):
    if engine == "legacy":
        sim = Simulation(nodes, lanes, H, seed, dis or [], {}, check_invariants=check)
    else:
        sim = AgentSimulation(nodes, lanes, H, seed, dis or [], {"engine": "agent"}, check_invariants=check)
    return sim, sim.run()


def received_by_m(r):
    return sum(e["qty"] for e in r["events"] if e["type"] == "SHIPMENT_RECEIVED" and e["node"] in ("M", "M0", "M1"))


ENGINES = ["legacy", "agent"]


@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.parametrize("bom", BOMS)
@pytest.mark.parametrize("horizon", [10, 25, 60])
def test_material_and_finished_goods_conservation_with_any_bom(engine, bom, horizon):
    """Every unit that enters (opening stock + purchases) is sold, still held, on the road, or converted:
         initial + supplied = served + final_stock + in_transit + (raw consumed - finished produced)
    The conversion term is zero for bom 1. check_invariants=True also asserts it after EVERY day."""
    sim, r = run(engine, *chain(bom), H=horizon)
    c = r["metrics"]["conservation"]
    assert c["initial_stock"] + c["supplied"] == c["served"] + c["final_stock"] + c["in_transit"] + c["conversion_difference"]
    assert c["conversion_difference"] == c["raw_consumed"] - c["finished_produced"]
    assert c["raw_consumed"] == exact_ceil(bom, c["finished_produced"])                          # material consumed = ceil(bom x produced), exactly
    m = sim.agents["M"]
    assert m.raw_used_total == c["raw_consumed"] and m.produced_total == c["finished_produced"]
    assert received_by_m(r) == m.raw + c["raw_consumed"]                                         # raw balance: received = left + consumed (no leak)
    if bom == 1:
        assert c["conversion_difference"] == 0


@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.parametrize("bom", BOMS)
def test_insufficient_raw_material_limits_production_to_floor_of_received_over_bom(engine, bom):
    """Supplier ships at most 10 raw/day; the plant (capacity 1,000) turns ALL it can into finished goods: after any horizon the
    finished units made equal floor(raw received / bom) -- hand calculation, e.g. bom 1.5 with 91 raw received -> 60 units."""
    sim, r = run(engine, *chain(bom, s_cap=10, demand=500), H=40)
    received = received_by_m(r)
    produced = sum(e["qty"] for e in r["events"] if e["type"] == "PRODUCTION")
    assert produced == math.floor(Fraction(received) / Fraction(str(bom))) == sim.agents["M"].produced_total
    assert received <= 10 * 40


def test_the_hand_calculation_in_the_docstring_for_bom_one_point_five():
    """Direct check of the arithmetic quoted above: 91 raw at bom 1.5 -> floor(60.67) = 60 units, consuming ceil(90) = 90 raw, 1 raw left."""
    assert plan_production(raw=91, produced=0, consumed=0, bom=1.5, capacity=1000) == (60, 90)


@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.parametrize("bom", [2, 0.5, 1.5])
def test_production_capacity_is_a_hard_ceiling_in_finished_units(engine, bom):
    sim, r = run(engine, *chain(bom, m_cap=7), H=50)
    per_day = {}
    for e in r["events"]:
        if e["type"] == "PRODUCTION":
            per_day[e["day"]] = per_day.get(e["day"], 0) + e["qty"]
    assert per_day and max(per_day.values()) <= 7
    assert sim.agents["M"].produced_total == sum(per_day.values()) <= 7 * 50


@pytest.mark.parametrize("engine", ENGINES)
def test_a_manufacturer_that_can_make_one_unit_a_day_at_half_a_raw_unit_does_not_create_goods_from_nothing(engine):
    """The defect this task fixed: bom 0.5, capacity 1 -> the old code consumed 0 raw for 59 finished units (60 days)."""
    sim, r = run(engine, *chain(0.5, m_cap=1), H=60)
    c = r["metrics"]["conservation"]
    assert c["finished_produced"] >= 50 and c["raw_consumed"] == math.ceil(0.5 * c["finished_produced"]) > 0
    assert c["raw_consumed"] >= c["finished_produced"] // 2                                       # at least half a raw unit per finished unit


@pytest.mark.parametrize("engine", ENGINES)
def test_inventory_left_at_the_end_is_counted_in_both_forms(engine):
    sim, r = run(engine, *chain(2, m_cap=20), H=30)
    m = sim.agents["M"]
    assert m.raw >= 0 and m.inv >= 0
    c = r["metrics"]["conservation"]
    on_hand = sum(a.inv + a.raw for k, a in sim.agents.items() if sim.agents[k].spec.type != "supplier")
    assert c["final_stock"] == on_hand


@pytest.mark.parametrize("engine", ENGINES)
def test_production_is_cumulative_across_horizons_a_longer_run_extends_a_shorter_one(engine):
    seen = []
    for H in (10, 20, 40):
        _, r = run(engine, *chain(1.5, m_cap=9), H=H)
        seen.append((r["metrics"]["conservation"]["finished_produced"], r["metrics"]["conservation"]["raw_consumed"]))
    assert seen[0][0] <= seen[1][0] <= seen[2][0] and seen[0][1] <= seen[1][1] <= seen[2][1]
    assert all(raw == exact_ceil(1.5, fin) for fin, raw in seen)


@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.parametrize("bom", [2, 0.5, 1.5])
@pytest.mark.parametrize("seed", [1, 2, 3])
def test_invariants_hold_across_seeds_and_with_disruptions(engine, bom, seed):
    dis = [Disruption("supplier_outage", 10, 8, None), Disruption("capacity_loss", 20, 6, "M", 0.4)]
    sim, r = run(engine, *chain(bom, m_cap=30), H=50, seed=seed, dis=dis)
    c = r["metrics"]["conservation"]
    assert c["initial_stock"] + c["supplied"] == c["served"] + c["final_stock"] + c["in_transit"] + c["conversion_difference"]
    assert c["raw_consumed"] == exact_ceil(bom, c["finished_produced"])


@pytest.mark.parametrize("engine", ENGINES)
def test_deterministic_and_reproducible(engine):
    a = run(engine, *chain(1.5), H=30, seed=4)[1]["metrics"]
    b = run(engine, *chain(1.5), H=30, seed=4)[1]["metrics"]
    assert a == b


def test_template_with_bom_one_is_unchanged_in_meaning():
    t = TEMPLATES["four_tier"]()
    nodes, lanes = [NodeSpec.from_dict(n) for n in t["nodes"]], [LaneSpec.from_dict(l) for l in t["lanes"]]
    for engine in ENGINES:
        _, r = run(engine, nodes, lanes, H=60)
        c = r["metrics"]["conservation"]
        assert c["conversion_difference"] == 0 and c["raw_consumed"] == c["finished_produced"]
        assert c["initial_stock"] + c["supplied"] == c["served"] + c["final_stock"] + c["in_transit"]


# ======================================= 3. accounting with a BOM ======================================
def test_accounting_hand_example_bom_two():
    """Raw costs 10. Bought 100 raw (1,000). Made 40 finished from 80 raw (ratio 2 -> a finished unit embodies 20). Sold 30.
    Closing: 20 raw + 10 finished. Opening 0.   closing value = 20 x 10 + 10 x 20 = 400;  COGS = 0 + 1,000 - 400 = 600 = 30 x 20.
    Revenue 30 x 50 = 1,500 -> gross profit 900; costs 100 -> operating profit 800; cash profit = 1,500 - 1,000 - 100 = 400;
    operating - cash = 400 = closing value - opening value."""
    basis = bom_basis([2.0], produced=40, consumed=80, direct_supplier_lanes=0)
    assert basis == {"bom": 2.0, "exact": True, "reasons": [], "effective": 2.0}
    a = build_accounting(revenue=1500.0, purchase_value=1000.0, purchase_units=100, opening={"raw": 0, "finished": 0}, closing={"raw": 20, "finished": 10},
                         operating={"holding": 60.0, "transport": 30.0, "expedite": 0.0, "stockout": 10.0}, supplier_prices=[10.0],
                         bom=basis["bom"], bom_exact=basis["exact"])
    assert a["unit_value"] == {"raw": 10.0, "finished": 20.0, "basis": "average_purchase_price"} and a["valuation_exact"] is True
    assert (a["closing_inventory"]["value"], a["cogs"], a["gross_profit"]) == (400.0, 600.0, 900.0)
    assert (a["operating_profit"], a["cash_profit"]) == (800.0, 400.0)
    assert a["operating_profit"] - a["cash_profit"] == a["closing_inventory"]["value"] - a["opening_inventory"]["value"]


def test_accounting_hand_example_bom_one_and_a_half_with_the_realised_ratio():
    """Made 10 finished from ceil(15) = 15 raw -> ratio 1.5; made 3 more... realised ratio = consumed/produced = 24/16 = 1.5 exactly,
    but 11 units from 17 raw (credit) -> 17/11: finished units are valued at the REALISED ratio so that value is conserved."""
    assert bom_basis([1.5], produced=16, consumed=24, direct_supplier_lanes=0)["bom"] == 1.5
    b = bom_basis([1.5], produced=11, consumed=17, direct_supplier_lanes=0)
    assert b["bom"] == pytest.approx(17 / 11) and b["exact"] is True


def test_the_valuation_says_when_it_is_only_approximate():
    mixed = bom_basis([2.0, 3.0], produced=10, consumed=25, direct_supplier_lanes=0)
    assert mixed["exact"] is False and "different bom_ratio" in mixed["reasons"][0]
    direct = bom_basis([2.0], produced=10, consumed=20, direct_supplier_lanes=2)
    assert direct["exact"] is False and "2 supplier lane(s)" in direct["reasons"][0]
    assert bom_basis([], 0, 0, 0) == {"bom": 1.0, "exact": True, "reasons": [], "effective": None}          # no manufacturer: bom is irrelevant
    assert bom_basis([2.0], 0, 0, 0)["bom"] == 2.0 and bom_basis([2.0], 0, 0, 0)["effective"] is None         # nothing produced yet: configured ratio


@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.parametrize("bom", BOMS)
@pytest.mark.parametrize("horizon", [10, 30, 60])
def test_cost_of_goods_sold_is_exact_with_any_bom(engine, bom, horizon):
    """COGS = v_raw x realised ratio x units sold, EXACTLY, for any bom (single manufacturer, no raw going straight to a non-manufacturer)."""
    sim, r = run(engine, *chain(bom, m_cap=40), H=horizon)
    m, a = r["metrics"], r["metrics"]["accounting"]
    assert a["valuation_exact"] is True and a["production"]["effective_bom"] is not None
    v = a["purchases"]["value"] / a["purchases"]["units"]
    ratio = a["production"]["raw_consumed"] / a["production"]["finished_produced"]
    assert a["cogs"] == pytest.approx(v * ratio * m["total_served"], abs=0.05)
    assert a["gross_profit"] == pytest.approx(m["total_served"] * (30 - v * ratio), abs=0.05)
    assert a["operating_profit"] == pytest.approx(a["cash_profit"] + a["closing_inventory"]["value"] - a["opening_inventory"]["value"], abs=0.05)


@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.parametrize("bom", [2, 0.5, 1.5])
def test_closing_inventory_value_equals_raw_content_of_what_is_left(engine, bom):
    """Independent recomputation: value = v_raw x (raw on hand + realised ratio x finished on hand/in transit/ + raw in transit)."""
    sim, r = run(engine, *chain(bom, m_cap=30), H=35)
    a = r["metrics"]["accounting"]
    v, ratio = a["unit_value"]["raw"], a["production"]["raw_consumed"] / a["production"]["finished_produced"]
    ci = a["closing_inventory"]
    assert ci["value"] == pytest.approx(v * ci["raw"] + v * ratio * ci["finished"], abs=0.05)
    non_sup = [x for x in sim.agents.values() if x.spec.type != "supplier"]
    assert ci["units"] == sum(x.inv + x.raw for x in non_sup) + r["metrics"]["conservation"]["in_transit"]


@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.parametrize("bom", [2, 0.5, 1.5])
def test_a_purchase_is_expensed_once_production_adds_no_second_cost(engine, bom):
    """Material is paid for when bought (purchases). Turning it into finished goods creates no second cost: operating costs have no
    production line, and COGS can never exceed opening + purchases."""
    _, r = run(engine, *chain(bom, m_cap=40), H=40)
    a = r["metrics"]["accounting"]
    assert set(a["operating_costs"]) == {"holding", "transport", "expedite", "stockout", "total"}
    assert a["cogs"] <= a["opening_inventory"]["value"] + a["purchases"]["value"] + 1e-6
    assert a["cash_profit"] == pytest.approx(a["revenue"] - a["purchases"]["value"] - a["operating_costs"]["total"], abs=0.02)
    assert any("holding, transport and expedite costs are period costs" in n for n in a["notes"])


def test_value_does_not_depend_on_the_horizon_for_any_bom_per_unit_sold():
    for engine in ENGINES:
        for bom in (2, 0.5, 1.5):
            margins = []
            for H in (20, 50, 100):
                _, r = run(engine, *chain(bom, m_cap=40), H=H)
                margins.append(round(r["metrics"]["accounting"]["gross_profit"] / r["metrics"]["total_served"], 3))
            assert max(margins) - min(margins) < 0.6          # price 30 - v x ratio (10 x ratio): flat apart from the realised ratio's rounding credit


def test_two_manufacturers_with_the_same_bom_are_still_exact_and_with_different_boms_are_flagged():
    same = chain([2.0, 2.0], manufacturers=2)
    _, r = run("agent", *same, H=40)
    assert r["metrics"]["accounting"]["valuation_exact"] is True
    diff = chain([2.0, 3.0], manufacturers=2)
    _, r2 = run("agent", *diff, H=40)
    a = r2["metrics"]["accounting"]
    assert a["valuation_exact"] is False and any("different bom_ratio" in x for x in a["notes"])
    c = r2["metrics"]["conservation"]
    assert c["initial_stock"] + c["supplied"] == c["served"] + c["final_stock"] + c["in_transit"] + c["conversion_difference"]    # units still balance


def test_raw_material_that_reaches_a_non_manufacturer_directly_is_flagged_inexact():
    nodes = [NodeSpec.from_dict(dict(key="S", name="S", type="supplier", capacity=1000, reliability=1.0, unit_cost=10)),
             NodeSpec.from_dict(dict(key="M", name="M", type="manufacturer", capacity=100, reorder_point=60, order_up_to=200, bom_ratio=2.0)),
             NodeSpec.from_dict(dict(key="W", name="W", type="warehouse", capacity=1000, initial_inventory=100, reorder_point=80, order_up_to=200)),
             NodeSpec.from_dict(dict(key="R", name="R", type="retailer", initial_inventory=60, reorder_point=45, order_up_to=100, demand_mean=20, unit_price=30, stockout_penalty=10))]
    lanes = [LaneSpec("S", "M", 1, 0.4, 100000), LaneSpec("S", "W", 1, 0.4, 100000), LaneSpec("M", "W", 1, 0.4, 100000), LaneSpec("W", "R", 1, 0.4, 100000)]
    for engine in ENGINES:
        _, r = run(engine, nodes, lanes, H=40)
        a = r["metrics"]["accounting"]
        assert a["valuation_exact"] is False and any("supplier lane(s) deliver straight to a non-manufacturer" in n for n in a["notes"])
        c = r["metrics"]["conservation"]
        assert c["initial_stock"] + c["supplied"] == c["served"] + c["final_stock"] + c["in_transit"] + c["conversion_difference"]   # units still balance


# ======================================= 4. both engines: same rules, different dynamics ================
def test_both_engines_apply_the_same_manufacturing_rule_but_are_not_forced_to_agree():
    for bom in (2, 0.5, 1.5):
        results = {e: run(e, *chain(bom, m_cap=15), H=40)[1]["metrics"]["conservation"] for e in ENGINES}
        for e, c in results.items():
            assert c["raw_consumed"] == exact_ceil(bom, c["finished_produced"])
        # the engines order, ship and decide differently, so totals differ; this is documented, not asserted equal
        assert set(results["legacy"]) == set(results["agent"])
