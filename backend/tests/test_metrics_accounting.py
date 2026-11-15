"""Accounting: hand-calculated examples for the formulas, then identities that must hold in both engines.
Definitions: docs/METRICS_METHODOLOGY.md §2."""
import copy

import pytest

from supplymind.engine import AgentSimulation, Disruption, LaneSpec, NodeSpec, Simulation, TEMPLATES
from supplymind.engine.accounting import build_accounting
from supplymind.engine.messages import Message

T = TEMPLATES["four_tier"]()


def nets(mod=None):
    nodes = [NodeSpec.from_dict(n) for n in copy.deepcopy(T["nodes"])]
    lanes = [LaneSpec.from_dict(l) for l in T["lanes"]]
    if mod:
        mod(nodes)
    return nodes, lanes


def agent(horizon=120, seed=1, dis=None, policy=None, mod=None, check=True):
    n, l = nets(mod)
    return AgentSimulation(n, l, horizon, seed, dis or [], {"engine": "agent", **(policy or {})}, check_invariants=check).run()["metrics"]


def legacy(horizon=120, seed=1, dis=None, policy=None, mod=None, check=True):
    n, l = nets(mod)
    return Simulation(n, l, horizon, seed, dis or [], policy or {}, check_invariants=check).run()["metrics"]


ENGINES = {"agent": agent, "legacy": legacy}
SCENARIOS = {
    "baseline": {},
    "supplier_outage": {"dis": [Disruption("supplier_outage", 20, 30, "S1")]},
    "all_suppliers_down": {"dis": [Disruption("supplier_outage", 20, 30, None)]},
    "demand_spike": {"dis": [Disruption("demand_spike", 20, 25, None, 2.0)]},
}


# ======================================= hand-calculated examples ========================================
def example(**over):
    kw = dict(revenue=1000.0, purchase_value=1000.0, purchase_units=100, opening={"raw": 0, "finished": 10},
              closing={"raw": 0, "finished": 30}, operating={"holding": 50.0, "transport": 20.0, "expedite": 5.0, "stockout": 25.0},
              supplier_prices=[10.0])
    kw.update(over)
    return build_accounting(**kw)


def test_hand_example_every_line():
    """Bought 100 units for 1,000 (10 each). Opened with 10 units, closed with 30, so 80 units were sold.
    unit value 10; opening 100; closing 300; COGS = 100 + 1000 - 300 = 800; gross profit = 1000 - 800 = 200 (20 %);
    operating costs = 50 + 20 + 5 + 25 = 100; operating profit = 100; cash profit = 1000 - 1000 - 100 = -100."""
    a = example()
    assert a["unit_value"] == {"raw": 10.0, "finished": 10.0, "basis": "average_purchase_price"}
    assert (a["opening_inventory"]["value"], a["closing_inventory"]["value"]) == (100.0, 300.0)
    assert a["cogs"] == 800.0
    assert a["gross_profit"] == 200.0 and a["gross_margin_pct"] == 20.0
    assert a["operating_costs"]["total"] == 100.0
    assert a["operating_profit"] == 100.0
    assert a["cash_profit"] == -100.0
    # the two bases differ exactly by the change in inventory value: 100 - (-100) = 300 - 100
    assert a["operating_profit"] - a["cash_profit"] == a["closing_inventory"]["value"] - a["opening_inventory"]["value"]


def test_closing_inventory_is_not_a_cost_and_opening_inventory_is_not_free():
    # 100 bought, 80 sold: only the 80 sold units are a cost of goods (800), not the 100 purchased (1,000)
    assert example()["cogs"] == 800.0
    # nothing bought, 10 opening units all sold: COGS is their value (priced at the list price), not zero
    a = example(purchase_value=0.0, purchase_units=0, closing={"raw": 0, "finished": 0}, supplier_prices=[10.0, 14.0])
    assert a["unit_value"]["basis"] == "supplier_price_list" and a["unit_value"]["finished"] == 12.0
    assert a["cogs"] == 120.0 and a["gross_profit"] == 880.0
    assert any("no units were purchased" in n for n in a["notes"])


def test_value_per_unit_is_the_average_price_actually_paid():
    # 60 units at 10 and 40 at 15 = 1,200 for 100 units -> 12 per unit
    a = example(purchase_value=1200.0, purchase_units=100, opening={"raw": 0, "finished": 0}, closing={"raw": 0, "finished": 25})
    assert a["unit_value"]["finished"] == 12.0 and a["closing_inventory"]["value"] == 300.0 and a["cogs"] == 900.0


def test_bom_values_finished_goods_at_raw_cost_times_bom():
    # raw unit 10, bom 2 => a finished unit embodies 2 raw units = 20. 5 raw + 4 finished at the end = 50 + 80
    a = example(bom=2.0, opening={"raw": 0, "finished": 0}, closing={"raw": 5, "finished": 4}, purchase_value=1000.0, purchase_units=100)
    assert a["unit_value"] == {"raw": 10.0, "finished": 20.0, "basis": "average_purchase_price"}
    assert a["closing_inventory"]["value"] == 130.0 and a["cogs"] == 870.0


def test_unsupported_revenue_is_reported_as_unavailable_not_as_zero():
    a = example(revenue=None, revenue_reason="no price", unsupported=["expedite shipping"])
    assert a["supported"] is False and a["reason"] == "no price"
    assert a["revenue"] is None and a["gross_profit"] is None and a["operating_profit"] is None and a["cash_profit"] is None
    assert a["cogs"] == 800.0                                         # what CAN be computed still is
    assert any("expedite shipping" in n for n in a["notes"])


def test_inexact_bom_valuation_is_flagged():
    assert example(bom=1.5, bom_exact=False)["valuation_exact"] is False
    assert example()["valuation_exact"] is True


# ======================================= invariants in both engines ======================================
@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.parametrize("scenario", SCENARIOS)
@pytest.mark.parametrize("seed", [1, 2])
def test_cost_of_goods_sold_equals_unit_value_times_units_sold(engine, scenario, seed):
    """With bom = 1 and inventory valued at the average price paid, units conserved => COGS = v * units sold, EXACTLY.
    (opening + purchases - closing) = v*(I + U - F - T) = v*served, using I + U = served + F + T and v = spend/U."""
    m = ENGINES[engine](seed=seed, **SCENARIOS[scenario])
    a = m["accounting"]
    v = a["purchases"]["value"] / a["purchases"]["units"]
    assert a["cogs"] == pytest.approx(v * m["total_served"], abs=0.05)
    assert a["unit_value"]["basis"] == "average_purchase_price" and a["valuation_exact"] is True


@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.parametrize("scenario", SCENARIOS)
def test_operating_profit_is_cash_profit_plus_the_change_in_inventory_value(engine, scenario):
    a = ENGINES[engine](**SCENARIOS[scenario])["accounting"]
    delta = a["closing_inventory"]["value"] - a["opening_inventory"]["value"]
    assert a["operating_profit"] == pytest.approx(a["cash_profit"] + delta, abs=0.05)
    assert a["gross_profit"] == pytest.approx(a["revenue"] - a["cogs"], abs=0.02)
    assert a["operating_profit"] == pytest.approx(a["gross_profit"] - a["operating_costs"]["total"], abs=0.02)


@pytest.mark.parametrize("engine", ENGINES)
def test_closing_inventory_counts_goods_on_hand_and_in_transit(engine):
    for horizon in (7, 15, 40):                                        # short horizons end with goods on the road
        m = ENGINES[engine](horizon=horizon)
        a, c = m["accounting"], m["conservation"]
        assert a["closing_inventory"]["units"] == c["final_stock"] + c["in_transit"]
        assert a["opening_inventory"]["units"] == c["initial_stock"]
        assert a["purchases"]["units"] == c["supplied"]


@pytest.mark.parametrize("engine", ENGINES)
def test_every_unit_sold_has_the_same_margin_whatever_the_horizon(engine):
    """Gross profit = served x (price - unit value) for a single-price chain: it cannot depend on how long we simulate."""
    for horizon in (15, 45, 90, 240):
        m = ENGINES[engine](horizon=horizon)
        a = m["accounting"]
        price = 30.0
        assert m["revenue"] == pytest.approx(m["total_served"] * price, abs=0.01)
        v = a["purchases"]["value"] / a["purchases"]["units"]
        assert m["gross_profit"] == pytest.approx(m["total_served"] * (price - v), abs=0.05)


def test_operating_profit_per_day_settles_with_the_horizon_while_the_old_cash_figure_does_not():
    """Measured (template, seed 1; see METRICS_METHODOLOGY.md §2.4): operating profit/day 1,123 (60 d) -> 1,146 (120 d) ->
    1,160 (240 d), a 3 % spread; the previous definition (cash profit) was 1,075 / 1,123 / 1,157 per day at 60/120/365 d and
    604 at 20 d. The remaining drift is the start-up transient (retailers sell opening stock), not an accounting artefact."""
    per_day = {h: agent(horizon=h)["operating_profit"] / h for h in (60, 120, 240)}
    assert max(per_day.values()) / min(per_day.values()) < 1.04
    per_day_20 = agent(horizon=20)["operating_profit"] / 20
    cash_20 = agent(horizon=20)["cash_profit"] / 20
    cash_240 = agent(horizon=240)["cash_profit"] / 240
    assert cash_20 < 0.6 * cash_240                                   # the old definition: a 20-day run looks 40 %+ worse
    assert per_day_20 > 0.85 * per_day[240]                           # the new one: within 15 % even at 20 days


@pytest.mark.parametrize("engine", ENGINES)
def test_valuation_does_not_depend_on_where_the_run_stops(engine):
    """The same system seen after 50 and 100 days: the second run's totals contain the first's (same seed, same prefix)."""
    short, long_ = ENGINES[engine](horizon=50), ENGINES[engine](horizon=100)
    assert long_["revenue"] > short["revenue"] and long_["accounting"]["cogs"] > short["accounting"]["cogs"]
    assert long_["gross_profit"] > short["gross_profit"]


def test_purchases_are_netted_for_goods_returned_to_the_supplier():
    """A supplier that receives returned goods has sold fewer units: net units (shipped - returned) are what is paid for."""
    n, l = nets()
    sim = AgentSimulation(n, l, 40, 1, [], {"engine": "agent"})
    for day in range(30):
        sim.step(day)
    s1 = sim.agents["S1"]
    shipped = s1.ledger["units_shipped"]
    sim.bus[30].append(Message("DELIVERY", "LOGISTICS", "S1", 29, 30, {"sid": "x", "oid": "o", "qty": 40, "returned": True, "seller": "S1", "buyer": "M1"}, 1))
    for day in range(30, 40):
        sim.step(day)
    assert s1.ledger["returned"] == 40
    acct = sim._accounting()
    net_units = sum(a.ledger["units_shipped"] - a.ledger["returned"] for a in sim.agents.values() if a.spec.type == "supplier")
    assert acct["purchases"]["units"] == net_units
    price = {k: a.spec.unit_cost for k, a in sim.agents.items() if a.spec.type == "supplier"}
    assert acct["purchases"]["value"] == pytest.approx(sum((a.ledger["units_shipped"] - a.ledger["returned"]) * price[k]
                                                           for k, a in sim.agents.items() if a.spec.type == "supplier"), abs=0.01)
    assert shipped <= s1.ledger["units_shipped"]


def test_a_run_with_no_purchases_values_opening_stock_at_list_prices():
    """All suppliers down for the whole run: nothing is bought; stock sold from the opening inventory is a real cost."""
    m = agent(horizon=12, dis=[Disruption("supplier_outage", 0, 12, None)], check=False)
    a = m["accounting"]
    assert a["purchases"]["units"] == 0 and a["unit_value"]["basis"] == "supplier_price_list"
    assert a["unit_value"]["finished"] == pytest.approx(11.0)         # mean of the template's supplier prices 10 and 12
    assert a["cogs"] > 0 and a["cogs"] == pytest.approx(11.0 * (a["opening_inventory"]["units"] - a["closing_inventory"]["units"]), abs=0.05)


# ======================================= consistency between the engines =================================
def test_both_engines_report_the_same_accounting_structure():
    a, b = agent()["accounting"], legacy()["accounting"]
    assert set(a) == set(b)
    assert a["version"] == b["version"] == 2 and a["basis"] == b["basis"]
    assert set(a["operating_costs"]) == set(b["operating_costs"]) == {"holding", "transport", "expedite", "stockout", "total"}
    assert agent()["metrics_version"] == legacy()["metrics_version"] == 3


def test_the_legacy_engine_says_what_it_does_not_model_and_never_reports_a_made_up_zero():
    b = legacy()["accounting"]
    assert b["operating_costs"]["expedite"] == 0.0
    assert any("expedite shipping" in n and "storage limits" in n for n in b["notes"])      # the zero is explained, not silent


def test_legacy_without_retailer_prices_has_no_profit_figures():
    def free(nodes):
        for n in nodes:
            n.unit_price = 0.0
    m = legacy(mod=free)
    assert m["accounting"]["supported"] is False and "unit_price" in m["accounting"]["reason"]
    assert m["accounting"]["gross_profit"] is None and m["accounting"]["cogs"] > 0
    assert "gross_profit" not in m and "revenue" not in m and "operating_profit" not in m     # absent, not 0


def test_legacy_prices_sales_when_retailers_have_a_unit_price():
    m = legacy()
    assert m["revenue"] == pytest.approx(m["total_served"] * 30.0, abs=0.01) and m["accounting"]["supported"] is True


def test_the_agent_engine_with_no_price_reports_zero_revenue_honestly():
    def free(nodes):
        for n in nodes:
            n.unit_price = 0.0
    m = agent(mod=free)
    assert m["revenue"] == 0.0 and m["gross_profit"] < 0                 # a real, priced-at-zero sale (the engine models unit_price)


def test_accounting_is_deterministic():
    assert agent(seed=5)["accounting"] == agent(seed=5)["accounting"]
    assert legacy(seed=5)["accounting"] == legacy(seed=5)["accounting"]
    assert agent(seed=5)["accounting"] != agent(seed=6)["accounting"]


@pytest.mark.parametrize("engine", ENGINES)
def test_a_disruption_lowers_every_profit_measure(engine):
    base = ENGINES[engine](horizon=150)
    hit = ENGINES[engine](horizon=150, dis=[Disruption("supplier_outage", 30, 50, None)])
    assert hit["gross_profit"] < base["gross_profit"] and hit["operating_profit"] < base["operating_profit"]


def test_bom_two_is_valued_exactly_for_a_single_manufacturing_chain_and_stays_consistent():
    """PC-06 (2026-11-16): finished goods are valued at the REALISED raw-per-finished ratio, which makes the valuation exact when every
    manufacturer shares one bom_ratio and no raw material goes straight to a non-manufacturer (the template). Before PC-06 this was
    flagged approximate. Full BOM tests: test_bom_ratio.py."""
    def two(nodes):
        for n in nodes:
            if n.type == "manufacturer":
                n.bom_ratio = 2.0
    m = agent(horizon=80, mod=two, check=True)
    a = m["accounting"]
    assert a["valuation_exact"] is True and a["unit_value"]["finished"] == pytest.approx(2 * a["unit_value"]["raw"], rel=0.01)
    assert a["operating_profit"] == pytest.approx(a["cash_profit"] + a["closing_inventory"]["value"] - a["opening_inventory"]["value"], abs=0.05)
