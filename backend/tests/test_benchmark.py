"""PC-09: the resilience benchmark. Structure, sizing rules, determinism and, above all, that the disruptions have the consequences the design says
they have (propagation, timing, binding constraints, alternative supply, surge) in both engines. Small seed sets keep this fast; the full
30-trial results are produced by tools/run_benchmark.py and checked against the definition hash below."""
import copy
import json
import math
import pathlib
import statistics as st

import pytest

from conftest import frozen_json
from supplymind import benchmark as B
from supplymind.engine import AgentSimulation, Disruption, LaneSpec, NodeSpec, Simulation, TEMPLATES, validate_disruptions, validate_network_issues
from supplymind.schemas import NodeIn

ENGINES = {"agent": AgentSimulation, "legacy": Simulation}
SEEDS = B.SEEDS[:4]
NET = B.benchmark_network()
NODES = [NodeSpec.from_dict(n) for n in NET["nodes"]]
LANES = [LaneSpec.from_dict(l) for l in NET["lanes"]]


def run(engine, dis, seed, policy=None, nodes=None, lanes=None):
    return ENGINES[engine](nodes or NODES, lanes or LANES, B.HORIZON, seed, [Disruption.from_dict(d) for d in dis], {"engine": engine, **(policy or {})}).run()


def mean(xs):
    return st.mean(xs)


# ------------------------------------------------------------------------------------------------------ definition and structure
def test_the_definition_is_versioned_and_fingerprinted():
    assert B.BENCHMARK_VERSION == "1.0.0" and B.BENCHMARK_ID == "resilience_benchmark"
    h = B.definition_hash()
    assert h == B.definition_hash() and len(h) == 16
    d = copy.deepcopy(B.ASSUMPTIONS)
    B.ASSUMPTIONS["demand_mean"]["R1"] += 1
    try:
        assert B.definition_hash() != h                      # any parameter change changes the fingerprint (and therefore needs a version bump)
    finally:
        B.ASSUMPTIONS.clear(); B.ASSUMPTIONS.update(d)
    assert B.definition_hash() == h


def test_the_default_template_is_unchanged_and_the_benchmark_is_a_separate_template():
    """PC-09 must not weaken or alter the sample network (earlier observations about it stay reproducible)."""
    t = TEMPLATES["four_tier"]()
    assert len(t["nodes"]) == 10 and len(t["lanes"]) == 9 and sum(n.get("demand_mean", 0) for n in t["nodes"]) == 72
    s1 = next(n for n in t["nodes"] if n["key"] == "S1")
    assert s1["capacity"] == 200 and next(n for n in t["nodes"] if n["key"] == "M1")["initial_inventory"] == 300
    assert list(TEMPLATES)[:2] == ["four_tier", B.BENCHMARK_ID]


def test_the_benchmark_is_a_valid_ready_network_with_only_supported_fields():
    assert validate_network_issues(NODES, LANES) == []
    allowed = set(NodeIn.model_fields)
    for n in NET["nodes"]:
        assert set(n) <= allowed, set(n) - allowed
    assert all(set(l) <= {"source", "target", "lead_time", "unit_cost", "capacity"} for l in NET["lanes"])


def test_the_topology_has_what_the_brief_requires():
    by = {t: [n for n in NET["nodes"] if n["type"] == t] for t in ("supplier", "manufacturer", "warehouse", "distributor", "retailer")}
    assert len(by["supplier"]) == 3 and len(by["manufacturer"]) == 2 and len(by["warehouse"]) == 1 and len(by["distributor"]) == 2 and len(by["retailer"]) == 6
    sup = {s["key"]: s for s in by["supplier"]}
    assert sup["S1"]["capacity"] > sup["S2"]["capacity"] and sup["S1"]["capacity"] > sup["S3"]["capacity"]                 # a primary and alternatives
    assert sup["S1"]["unit_cost"] < sup["S3"]["unit_cost"] < sup["S2"]["unit_cost"]                                        # alternatives cost more
    assert all(m["capacity"] > 0 and m["storage_capacity"] > 0 for m in by["manufacturer"])
    assert by["warehouse"][0]["storage_capacity"] > 0 and all(n["storage_capacity"] > 0 for n in NET["nodes"] if n["type"] != "supplier")   # finite storage
    means = [r["demand_mean"] for r in by["retailer"]]
    assert len(set(means)) == len(means) and sum(means) == B.TOTAL_DEMAND == 200                                            # different demand levels
    leads = {l["lead_time"] for l in NET["lanes"]}
    assert len(leads) >= 5 and len({l["capacity"] for l in NET["lanes"]}) >= 6                                              # varied lead times and lane capacities
    reach = {s["key"]: {l["target"] for l in NET["lanes"] if l["source"] == s["key"]} for s in by["supplier"]}
    assert reach["S1"] == {"M1", "M2"} and reach["S2"] == {"M1"} and reach["S3"] == {"M2"}


def test_every_stock_parameter_follows_the_documented_sizing_rule():
    demand = {k: v for k, v in B.A["demand_mean"].items()}
    flows = {"D1": 120, "D2": 80, "W1": 200, "M1": 200, "M2": 0.15 * 200}
    leads = {"D1": 2, "D2": 2, "W1": 2, "M1": 4, "M2": 9}
    for n in NET["nodes"]:
        if n["type"] == "supplier":
            continue
        k = n["key"]
        mu, L = (demand[k], B.A["retailer_lead"][k]) if n["type"] == "retailer" else (flows[k], leads[k])
        cover = mu * (L + 1)
        s = math.ceil(cover + 1.65 * math.sqrt(cover))
        S = s + math.ceil(mu * 3)
        assert (n["reorder_point"], n["order_up_to"]) == (s, S), k
        assert n["initial_inventory"] == round((s + S) / 2), k                                     # starts mid-way between s and S, never below s
        assert n["reorder_point"] <= n["initial_inventory"] <= n["order_up_to"] and n["storage_capacity"] >= 1.5 * S, k


def test_capacities_follow_the_stated_factors_and_are_not_artificially_low():
    cap = {n["key"]: n["capacity"] for n in NET["nodes"] if "capacity" in n}
    f = B.A["capacity_factors"]
    for k, factor in f.items():
        assert cap[k] == round(factor * 200), k
    assert cap["S1"] >= 1.3 * 200 and cap["M1"] >= 1.15 * 200                                      # primary supply and the main factory comfortably cover demand
    assert cap["S1"] + cap["S2"] + cap["S3"] >= 1.5 * 200                                          # total supply capacity is ample when everyone is up
    assert cap["M1"] + cap["M2"] >= 200 * 1.4


def test_the_documented_design_history_is_consistent_with_the_final_values():
    assert B.A["capacity_factors"]["S2"] == 0.25 and B.A["capacity_factors"]["S3"] == 0.15


def test_the_network_can_be_created_from_the_template_through_the_api(env):
    c, _ = env
    r = c.post(f"/api/networks/from-template/{B.BENCHMARK_ID}")
    assert r.status_code == 201 and r.json()["ready"] is True and r.json()["issues"] == []
    assert any(t["id"] == B.BENCHMARK_ID for t in c.get("/api/templates").json())


# ------------------------------------------------------------------------------------------------------ experiments are valid and reproducible
def test_the_experiment_definitions_are_valid_and_complete():
    ids = [e["id"] for e in B.EXPERIMENTS]
    assert ids == ["A", "B", "C", "C2", "D1", "D2", "E", "F"] and len(set(ids)) == len(ids)
    assert len(B.SEEDS) == 30 and len(set(B.SEEDS)) == 30 and B.HORIZON == 120
    for e in B.EXPERIMENTS:
        for arm in [e["disruptions"], *([e["baseline"]["disruptions"]] if e["baseline"] and "disruptions" in e["baseline"] else [])]:
            assert validate_disruptions(NODES, [Disruption.from_dict(d) for d in arm]) == [], e["id"]
            assert all(d["start"] < B.HORIZON for d in arm)
        assert e["expect"] and e["name"] and e["mode"] in ("monte_carlo", "paired")
    assert B.SWEEP_OUTAGE_DAYS == [5, 10, 20, 40]


@pytest.mark.parametrize("engine", ["legacy", "agent"])
def test_every_experiment_can_be_submitted_as_a_batch(env, engine):
    from supplymind import benchmark_run as BR
    c, _ = env
    net = c.post(f"/api/networks/from-template/{B.BENCHMARK_ID}").json()
    for e in B.EXPERIMENTS:
        sc = c.post("/api/scenarios", json={"network_id": net["id"], "name": e["id"], "horizon": B.HORIZON, "seed": 1, "disruptions": e["disruptions"], "policy": {"engine": engine}})
        assert sc.status_code == 201, (e["id"], sc.text)
        body = {"mode": e["mode"], "trials": 2, "seed_strategy": "explicit", "seeds": B.SEEDS[:2]}
        if e["mode"] == "paired":
            body["baseline"], body["treatment"] = BR._arm(e["baseline"], None), BR._arm(e["treatment"], None) or {}
        r = c.post(f"/api/scenarios/{sc.json()['id']}/batches", json=body)
        assert r.status_code == 201, (e["id"], r.text)
        c.post(f"/api/batches/{r.json()['id']}/cancel")


@pytest.mark.parametrize("engine", ["legacy", "agent"])
def test_runs_are_deterministic_and_conserve_units_in_every_experiment(engine):
    cases = [e["disruptions"] for e in B.EXPERIMENTS] + [[{**B.OUTAGE_S1, "duration": 40}]]
    for dis in cases:
        a, b = run(engine, dis, 1000), run(engine, dis, 1000)
        assert a["metrics"] == b["metrics"] and a["timeseries"] == b["timeseries"]
        c = a["metrics"]["conservation"]
        assert c["initial_stock"] + c["supplied"] == c["served"] + c["final_stock"] + c["in_transit"] + c["conversion_difference"], (engine, dis)


# ------------------------------------------------------------------------------------------------------ A: healthy operations
@pytest.mark.parametrize("engine", ["legacy", "agent"])
def test_healthy_operations_serve_demand_almost_completely_and_vary_between_seeds(engine):
    res = [run(engine, [], s) for s in SEEDS]
    assert all(r["metrics"]["fill_rate"] >= 0.998 for r in res)                                       # the benchmark is not broken without disruption
    assert len({r["metrics"]["total_demand"] for r in res}) == len(SEEDS)                              # different seeds: different demand
    assert len({round(r["metrics"]["operating_profit"]) for r in res}) == len(SEEDS)                   # ... and different profit
    assert all(r["metrics"]["resilience"]["outcome"] in ("not_applicable", None) or not r["metrics"]["resilience"]["applicable"] for r in res)


# ------------------------------------------------------------------------------------------------------ B: outage propagation, timing, recovery
@pytest.mark.parametrize("engine", ["legacy", "agent"])
def test_the_primary_outage_reduces_service_and_the_cause_is_the_outage(engine):
    base = [run(engine, [], s) for s in SEEDS]
    hit = [run(engine, [B.OUTAGE_S1], s) for s in SEEDS]
    diffs = [h["metrics"]["fill_rate"] - b["metrics"]["fill_rate"] for h, b in zip(hit, base)]
    assert all(d < -0.01 for d in diffs), diffs                                                       # every seed: at least a 1-point loss (matched pairs)
    assert all(h["metrics"]["lost_sales"] > 200 for h in hit) and all(b["metrics"]["lost_sales"] < 20 for b in base)
    assert all(h["metrics"]["total_demand"] == b["metrics"]["total_demand"] for h, b in zip(hit, base))      # same demand: the loss is supply-side
    for h in hit:
        ts = h["timeseries"]
        assert mean(r["fill_rate"] for r in ts[: B.DISRUPTION_START]) >= 0.995                             # (an isolated one-day blip is possible in the legacy engine)
        assert mean(r["fill_rate"] for r in ts[: B.DISRUPTION_START]) > mean(r["fill_rate"] for r in ts[B.DISRUPTION_START:B.DISRUPTION_START + 40])
        first = next(r["day"] for r in ts[B.DISRUPTION_START:] if r["fill_rate"] < 0.95)
        assert B.DISRUPTION_START < first < B.DISRUPTION_START + 40                                       # service falls after the outage began, not at once (buffers)
        assert min(r["inventory"] for r in ts) < 0.2 * ts[B.DISRUPTION_START - 1]["inventory"]            # system inventory is depleted
        assert mean(r["fill_rate"] for r in ts[-20:]) >= 0.99                                             # and service recovers after the outage ends
        assert h["metrics"]["resilience"]["applicable"] is True


@pytest.mark.parametrize("engine", ["legacy", "agent"])
def test_loss_grows_with_outage_length(engine):
    lost = {days: mean(run(engine, [{**B.OUTAGE_S1, "duration": days}], s)["metrics"]["lost_sales"] for s in SEEDS[:3]) for days in (5, 20, 40)}
    assert lost[5] < lost[20] < lost[40], lost
    assert lost[5] < 0.5 * lost[20]                                                                    # a short outage is largely absorbed by the buffers


@pytest.mark.parametrize("engine", ["legacy", "agent"])
def test_outage_stops_the_primary_supplier_and_shifts_purchases_to_the_alternatives(engine):
    base = run(engine, [], SEEDS[0])["metrics"]["supplier_reliability"]
    hit = run(engine, [B.OUTAGE_S1], SEEDS[0])["metrics"]["supplier_reliability"]
    u = lambda sr, k: sr.get(k, {}).get("units", 0)                                                   # a supplier that never shipped has no entry
    assert u(hit, "S1") < u(base, "S1") * 0.95                                                        # S1 ships less
    assert u(hit, "S2") + u(hit, "S3") > u(base, "S2") + u(base, "S3")                               # the alternatives ship more


# ------------------------------------------------------------------------------------------------------ pairing: demand is shared
@pytest.mark.parametrize("engine", ["legacy", "agent"])
def test_matched_pairs_share_demand_for_every_non_demand_disruption(engine):
    for e in B.EXPERIMENTS:
        if e["id"] in ("A", "E"):
            continue
        for s in SEEDS[:2]:
            a, b = run(engine, [], s)["timeseries"], run(engine, e["disruptions"], s)["timeseries"]
            assert [r["demand"] for r in a] == [r["demand"] for r in b], (engine, e["id"], s)


@pytest.mark.parametrize("engine", ["legacy", "agent"])
def test_the_surge_is_coupled_demand_larger_only_inside_the_window(engine):
    s = SEEDS[0]
    a, b = run(engine, [], s)["timeseries"], run(engine, B.SURGE, s)["timeseries"]
    lo, hi = B.DISRUPTION_START, B.DISRUPTION_START + 15
    assert all(x["demand"] == y["demand"] for x, y in zip(a[:lo], b[:lo])) and all(x["demand"] == y["demand"] for x, y in zip(a[hi:], b[hi:]))
    assert all(y["demand"] >= x["demand"] for x, y in zip(a[lo:hi], b[lo:hi]))
    assert sum(y["demand"] for y in b[lo:hi]) > 1.3 * sum(x["demand"] for x in a[lo:hi])           # R1 and R2 are 47 % of demand, doubled: about +47 %


# ------------------------------------------------------------------------------------------------------ C: alternative supply, benefit and cost
@pytest.mark.parametrize("engine", ["legacy", "agent"])
def test_available_alternative_supply_reduces_the_loss_and_costs_more_per_unit(engine):
    no_alt = [B.OUTAGE_S1, B.ALT_S2_DOWN, B.ALT_S3_DOWN]
    with_alt = [B.OUTAGE_S1]
    a = [run(engine, no_alt, s) for s in SEEDS]
    w = [run(engine, with_alt, s) for s in SEEDS]
    assert all(x["metrics"]["fill_rate"] < y["metrics"]["fill_rate"] for x, y in zip(a, w))           # every matched pair: alternatives help
    assert mean(x["metrics"]["lost_sales"] for x in a) > mean(y["metrics"]["lost_sales"] for y in w)
    if engine == "agent":                                                                             # (legacy: the extra purchase cost roughly offsets the sales on 4 seeds; its 30-seed gain is small)
        assert mean(y["metrics"]["operating_profit"] for y in w) > mean(x["metrics"]["operating_profit"] for x in a)
    def unit_price(m):
        sr = m["supplier_reliability"]
        spend = sum(sr.get(k, {}).get("units", 0) * B.A["supplier"][k]["unit_cost"] for k in ("S1", "S2", "S3"))
        units = sum(sr.get(k, {}).get("units", 0) for k in ("S1", "S2", "S3"))
        return spend / units
    assert mean(unit_price(y["metrics"]) for y in w) > mean(unit_price(x["metrics"]) for x in a)      # cost: dearer alternatives raise the average purchase price
    # and the benefit is bounded: the alternatives cannot replace the primary supplier (their capacity is 40 % of demand, with longer lead times)
    assert mean(y["metrics"]["fill_rate"] for y in w) < mean(run(engine, [], s)["metrics"]["fill_rate"] for s in SEEDS) - 0.01


# ------------------------------------------------------------------------------------------------------ D: transport delay, capacity restriction, lead time
@pytest.mark.parametrize("engine", ["legacy", "agent"])
def test_a_transport_delay_lengthens_the_pipeline_and_costs_service(engine):
    base = [run(engine, [], s) for s in SEEDS]
    hit = [run(engine, [B.DELAY_W1], s) for s in SEEDS]
    assert mean(h["metrics"]["lost_sales"] for h in hit) > mean(b["metrics"]["lost_sales"] for b in base) + 30
    ts_b, ts_h = base[0]["timeseries"], hit[0]["timeseries"]
    window = range(B.DISRUPTION_START + 2, B.DISRUPTION_START + 20)
    assert mean(ts_h[d]["in_transit"] for d in window) > mean(ts_b[d]["in_transit"] for d in window)   # more stock is on the road


@pytest.mark.parametrize("engine", ["legacy", "agent"])
def test_a_binding_capacity_loss_creates_a_constraint_and_a_non_binding_one_does_not(engine):
    binding = [run(engine, [B.FACTORY_LOSS], s) for s in SEEDS]
    mild = [run(engine, [{**B.FACTORY_LOSS, "magnitude": 0.95}], s) for s in SEEDS]               # 0.95 x 230 = 218 > demand 200: not binding
    base = [run(engine, [], s) for s in SEEDS]
    assert mean(b["metrics"]["lost_sales"] for b in binding) > mean(x["metrics"]["lost_sales"] for x in base) + 20
    assert mean(m["metrics"]["lost_sales"] for m in mild) < mean(b["metrics"]["lost_sales"] for b in binding) * 0.5
    ev = run(engine, [B.FACTORY_LOSS], SEEDS[0])["events"]
    produced = {}
    for e in ev:
        if e["type"] == "PRODUCTION" and e["node"] == "M1":
            produced[e["day"]] = produced.get(e["day"], 0) + e["qty"]
    window = [produced.get(d, 0) for d in range(B.DISRUPTION_START, B.DISRUPTION_START + 20)]
    assert max(window) <= 0.5 * 230 + 1                                                               # output is capped at the reduced capacity (115/day)


@pytest.mark.parametrize("engine", ["legacy", "agent"])
def test_longer_lead_times_give_distinguishable_outcomes(engine):
    def slower(extra):
        lanes = [LaneSpec.from_dict({**l, "lead_time": l["lead_time"] + (extra if l["source"] in ("S1", "S2", "S3") else 0)}) for l in NET["lanes"]]
        return [run(engine, [B.OUTAGE_S1], s, lanes=lanes)["metrics"]["lost_sales"] for s in SEEDS[:3]]
    fast, slow = mean(slower(0)), mean(slower(6))
    assert slow > fast * 1.05, (fast, slow)                                                           # six more days of inbound lead time costs sales under the same outage


# ------------------------------------------------------------------------------------------------------ E: demand surge
@pytest.mark.parametrize("engine", ["legacy", "agent"])
def test_a_surge_depletes_the_surged_stores_and_raises_upstream_orders(engine):
    s = SEEDS[0]
    a, b = run(engine, [], s), run(engine, B.SURGE, s)
    window = range(B.DISRUPTION_START, B.DISRUPTION_START + 25)
    inv_a = min(a["timeseries"][d]["inventory_by_node"]["R1"] for d in window)
    inv_b = min(b["timeseries"][d]["inventory_by_node"]["R1"] for d in window)
    assert inv_b < 0.7 * inv_a                                                                         # the surged store is drawn down
    def ordered(res, tier_nodes, lo, hi):
        return sum(e["qty"] for e in res["events"] if e["type"] == "ORDER_PLACED" and e["node"] in tier_nodes and lo <= e["day"] < hi)
    lo, hi = B.DISRUPTION_START, B.DISRUPTION_START + 25
    assert ordered(b, {"R1", "R2"}, lo, hi) > 1.2 * ordered(a, {"R1", "R2"}, lo, hi)                  # stores order more
    assert ordered(b, {"D1"}, lo, hi) > ordered(a, {"D1"}, lo, hi)                                    # ... and the distributor above them orders more too
    assert b["metrics"]["revenue"] > a["metrics"]["revenue"] and b["metrics"]["total_demand"] > a["metrics"]["total_demand"]


# ------------------------------------------------------------------------------------------------------ F: combined
@pytest.mark.parametrize("engine", ["legacy", "agent"])
def test_the_combined_disruption_is_at_least_as_harmful_as_the_delay_alone(engine):
    both = mean(run(engine, B.COMBINED, s)["metrics"]["lost_sales"] for s in SEEDS[:3])
    delay_only = mean(run(engine, [B.COMBINED[1]], s)["metrics"]["lost_sales"] for s in SEEDS[:3])
    assert both > delay_only                                                                           # the outage dominates; the delay alone is minor


# ------------------------------------------------------------------------------------------------------ the runner and the committed results
def test_the_runner_produces_the_documented_structure_through_the_monte_carlo_implementation():
    from supplymind import benchmark_run as BR
    out = BR.run(("agent",), trials=3, only=["A", "B"], sweep=False)
    assert out["benchmark"]["definition_hash"] == B.definition_hash() and out["benchmark"]["seeds"] == B.SEEDS[:3]
    res = out["engines"]["agent"]
    assert set(res) == {"A", "B"} and res["A"]["completed"] == 3 and res["B"]["completed"] == 3 and res["B"]["failed"] == 0
    p = res["B"]["metrics"]["fill_rate"]["paired"]
    assert p["n"] == 3 and p["diff"]["mean"] < 0 and p["worse"] == 3 and res["B"]["pairing_check"]["identical_total_demand"] == 3
    assert "treatment" in res["A"]["metrics"]["fill_rate"] and "paired" not in res["A"]["metrics"]["fill_rate"]
    assert "| B | fill_rate |" in BR.markdown(out)


def test_the_runner_is_reproducible():
    from supplymind import benchmark_run as BR
    a = BR.run(("legacy",), trials=3, only=["B"], sweep=False)
    b = BR.run(("legacy",), trials=3, only=["B"], sweep=False)
    for r in (a, b):
        for e in r["engines"]["legacy"].values():
            e.pop("seconds")
    assert a == b


RESULTS = pathlib.Path(__file__).resolve().parents[2] / "docs" / "benchmark_results_v1.0.0.json"


def test_the_committed_results_belong_to_this_exact_definition_and_are_complete():
    r = frozen_json(RESULTS.name, require=("benchmark", "engines"))
    assert r["benchmark"]["definition_hash"] == B.definition_hash(), "the benchmark definition changed: bump BENCHMARK_VERSION and regenerate the results"
    assert r["benchmark"]["version"] == B.BENCHMARK_VERSION and r["benchmark"]["seeds"] == B.SEEDS and r["benchmark"]["trials"] == 30
    from supplymind.engine.metrics import METRICS_VERSION
    assert r["benchmark"]["metrics_version"] == METRICS_VERSION, "the metric definitions changed: regenerate the results (and keep the previous file)"
    for eng in ("agent", "legacy"):
        exps = r["engines"][eng]
        assert {"A", "B", "C", "C2", "D1", "D2", "E", "F"} <= set(exps) and {f"B-{d}d" for d in B.SWEEP_OUTAGE_DAYS} <= set(exps)
        for eid, e in exps.items():
            assert e["completed"] == 30 and e["failed"] == 0 and e["cancelled"] == 0 and e["status"] == "completed", (eng, eid)


OLD = RESULTS.with_name("benchmark_results_v1.0.0.metrics-v2.json")


def test_the_results_produced_with_the_previous_resilience_definition_are_kept_as_they_were():
    """PC-42: the numbers published before the correction stay available, labelled by the metric version that produced them (v2 carries no key)."""
    old = frozen_json(OLD.name, require=("benchmark", "engines"))
    assert "metrics_version" not in old["benchmark"] and old["benchmark"]["definition_hash"] == B.definition_hash()
    assert old["engines"]["agent"]["B"]["resilience"]["treatment_outcomes"] == {"absorbed": 25, "recovered": 5}      # the finding that motivated PC-42
    assert old["engines"]["legacy"]["B"]["resilience"]["treatment_outcomes"] == {"absorbed": 20, "recovered": 10}
