"""PC-43: the multi-supplier benchmark (version 1.0.0): structure, supplier comparability, sourcing paths, capacity, determinism, paired seeds, result integrity,
and that the PC-09 benchmark, the default template and their committed results are untouched."""
import hashlib
import json
import math
import pathlib
from itertools import combinations

import pytest

from conftest import frozen_json
from supplymind import benchmark as B
from supplymind import benchmark_ms as M
from supplymind import ms_experiments as X
from supplymind.engine import AgentSimulation, Disruption, LaneSpec, NodeSpec, Simulation, TEMPLATES, validate_disruptions, validate_network_issues, validate_policy

NET = M.network()
NODES = [NodeSpec.from_dict(n) for n in NET["nodes"]]
LANES = [LaneSpec.from_dict(l) for l in NET["lanes"]]
DOCS = pathlib.Path(__file__).resolve().parents[2] / "docs"
ENG = {"agent": AgentSimulation, "legacy": Simulation}


def run(engine, dis, seed, policy=None, net=None, horizon=None):
    n = net or NET
    nodes, lanes = [NodeSpec.from_dict(x) for x in n["nodes"]], [LaneSpec.from_dict(x) for x in n["lanes"]]
    return ENG[engine](nodes, lanes, horizon or M.HORIZON, seed, [Disruption.from_dict(d) for d in dis], {"engine": engine, **(policy or {})}).run()


# ------------------------------------------------------------------------------------------------ the earlier benchmarks are untouched
def test_the_pc09_benchmark_default_template_and_committed_results_are_unchanged():
    assert B.BENCHMARK_VERSION == "1.0.0" and B.definition_hash() == "3ea802259dd436ff"                       # pinned when PC-43 started
    four = TEMPLATES["four_tier"]()
    assert hashlib.sha256(json.dumps(four, sort_keys=True).encode()).hexdigest()[:16] == "d611af9f883e3941"
    for name, digest in PINNED_FILES.items():
        assert hashlib.sha256((DOCS / name).read_bytes()).hexdigest()[:16] == digest, f"{name} was modified"


PINNED_FILES: dict[str, str] = {
    "benchmark_results_v1.0.0.json": "9f61402eb424975f",
    "benchmark_results_v1.0.0.metrics-v2.json": "f4134256056548b5",
    "policy_experiments_v1.0.0.json": "32b69683dd6727dd",
    "policy_experiments_development.json": "a12db3862baf6e42"
}


# ------------------------------------------------------------------------------------------------ definition and structure
def test_version_hash_and_template():
    assert M.MS_VERSION == "1.0.0" and M.MS_ID == "multi_supplier_benchmark" and len(M.definition_hash()) == 16 and M.definition_hash() == M.definition_hash()
    assert list(TEMPLATES)[:3] == ["four_tier", B.BENCHMARK_ID, M.MS_ID]
    assert TEMPLATES[M.MS_ID]() == NET
    d = json.loads(json.dumps(M.definition()))
    d["suppliers"]["S1"]["price"] = 9.99
    assert hashlib.sha256(json.dumps(d, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:16] != M.definition_hash()      # any change is a different fingerprint


def test_the_network_is_valid_ready_and_uses_only_supported_fields(env):
    from supplymind.schemas import NodeIn
    assert validate_network_issues(NODES, LANES) == []
    for n in NET["nodes"]:
        assert set(n) <= set(NodeIn.model_fields)
    assert all(set(l) <= {"source", "target", "lead_time", "unit_cost", "capacity"} for l in NET["lanes"])
    c, _ = env
    r = c.post(f"/api/networks/from-template/{M.MS_ID}")
    assert r.status_code == 201 and r.json()["ready"] is True and r.json()["issues"] == []
    for v in ("express_premium", "long_leads"):
        assert validate_network_issues([NodeSpec.from_dict(n) for n in M.network(v)["nodes"]], [LaneSpec.from_dict(l) for l in M.network(v)["lanes"]]) == []
    with pytest.raises(ValueError):
        M.network("nope")


def test_topology_every_relevant_buyer_has_several_sources_and_there_are_many_valid_paths():
    by = {}
    for l in NET["lanes"]:
        by.setdefault(l["target"], []).append(l["source"])
    types = {n["key"]: n["type"] for n in NET["nodes"]}
    assert {t: sum(1 for v in types.values() if v == t) for t in set(types.values())} == {"supplier": 4, "manufacturer": 2, "warehouse": 2, "distributor": 2, "retailer": 6}
    for k, t in types.items():
        if t == "manufacturer":
            assert sorted(by[k]) == ["S1", "S2", "S3", "S4"]                                  # four comparable suppliers per plant
        elif t != "supplier":
            assert len(by[k]) == 2 and all(types[s] != t for s in by[k])                      # every other buyer has two sources
    def paths(node):
        return 1 if types[node] == "supplier" else sum(paths(s) for s in by[node])
    assert all(paths(r) == 32 for r in M.DEMAND)                                              # 2 distributors x 2 warehouses x 2 plants x 4 suppliers
    assert sum(M.DEMAND.values()) == 200 and len(set(M.DEMAND.values())) == 5                 # different demand patterns (levels)
    assert len({l["lead_time"] for l in NET["lanes"]}) >= 6


def test_stock_parameters_follow_the_pc09_sizing_rule():
    for n in NET["nodes"]:
        if n["type"] == "supplier":
            continue
        s, S = n["reorder_point"], n["order_up_to"]
        assert n["initial_inventory"] == round((s + S) / 2) and s <= n["initial_inventory"] <= S
        factor = 3.0 if n["type"] == "retailer" else 1.5
        assert n["storage_capacity"] == int(math.ceil(factor * S / 100.0) * 100)
    plants = [n for n in NET["nodes"] if n["type"] == "manufacturer"]
    assert all(p["capacity"] >= 220 for p in plants)                                # a plant can carry the whole flow: the supplier tier, not the plants, is the test


# ------------------------------------------------------------------------------------------------ supplier comparability
SUP = M.SUPPLIERS
ATTR = {"price": -1, "reliability": +1, "lead": -1, "capacity": +1}                          # sign of "better"


def better(a, b, attr):
    return ATTR[attr] * (SUP[a][attr] - SUP[b][attr]) > 0


def test_no_supplier_dominates_another_and_none_has_every_advantage():
    for a, b in combinations(SUP, 2):
        a_wins = [x for x in ATTR if better(a, b, x)]
        b_wins = [x for x in ATTR if better(b, a, x)]
        assert a_wins and b_wins, (a, b)                                                       # each beats the other on at least one attribute: Pareto-incomparable
    for s in SUP:
        wins = [x for x in ATTR if all(better(s, o, x) for o in SUP if o != s)]
        losses = [x for x in ATTR if all(better(o, s, x) for o in SUP if o != s)]
        assert len(wins) <= 2 and len(wins) < len(ATTR), (s, wins)                              # nobody has every advantage (S4 wins two, and is last on reliability and lead)
    assert {x: [s for s in SUP if all(better(s, o, x) for o in SUP if o != s)] for x in ATTR} == {"price": ["S4"], "reliability": ["S2"], "lead": ["S3"], "capacity": ["S4"]}
    assert not any(all(better(s, o, x) for o in SUP if o != s) for s in ("S1",) for x in ATTR)      # the balanced supplier is best at nothing


def test_attribute_ranges_overlap_and_are_modest():
    rel = [v["reliability"] for v in SUP.values()]
    price = [v["price"] for v in SUP.values()]
    assert max(rel) - min(rel) <= 0.06 and max(price) / min(price) - 1 <= 0.20                # reliability within 6 points, prices within 20 %
    landed = sorted(M.landed_cost(s) for s in SUP)
    assert landed[-1] / landed[0] - 1 <= 0.25                                                 # inside the default 25 % cost premium: no supplier is excluded by price alone
    assert sorted(v["lead"] for v in SUP.values()) == [2, 4, 6, 7] and sorted(v["capacity"] for v in SUP.values()) == [100, 200, 200, 240]
    assert SUP["S3"]["capacity"] == 0.5 * M.TOTAL and min(SUP[s]["capacity"] for s in ("S1", "S2", "S4")) >= M.TOTAL      # three suppliers can carry the chain, the express one cannot


def test_scores_are_close_and_the_leader_depends_on_the_objective():
    """With advertised beliefs (no learning yet) the plants' own ranking: scores within 0.12 under the shared weights, and different profiles lead with different suppliers."""
    tops, spreads = {}, {}
    for name, pol in M.POLICIES.items():
        s = AgentSimulation(NODES, LANES, 3, 3000, [], {"engine": "agent", "learning": "advertised", **pol})
        rows = s.agents["M1"].rank_rows(s.agents["M1"].candidates(0))
        tops[name], spreads[name] = rows[0].partner, rows[0].score - rows[-1].score
    assert spreads["shared"] < 0.12 and all(v < 0.3 for v in spreads.values())
    assert tops["cost"] == "S4" and tops["shared"] == "S3" and tops["reliability"] != tops["cost"] and len(set(tops.values())) >= 2
    first = {}
    for name, pol in M.POLICIES.items():
        r = AgentSimulation(NODES, LANES, 6, 3000, [], {"engine": "agent", "learning": "advertised", **pol}).run()
        d = next(x for x in r["decisions"] if x["agent"] == "M1" and x["kind"] == "order" and x["detail"])
        first[name] = tuple(sorted(l["supplier"] for l in d["detail"]["selected"]))
    assert len(first["single"]) == 1 and len(first["diversified"]) >= 3 and len(first["risk_aware"]) >= 3 and first["cost"] == ("S4",)
    assert len(set(first.values())) >= 3                                                      # the policies make genuinely different first allocations


# ------------------------------------------------------------------------------------------------ capacity
def test_supplier_lane_capacities_equal_supplier_capacity_and_shipments_never_exceed_it():
    cap = {n["key"]: n["capacity"] for n in NET["nodes"] if n["type"] == "supplier"}
    for l in NET["lanes"]:
        if l["source"] in cap:
            assert l["capacity"] == cap[l["source"]]
    r = run("agent", [], 3000)
    for s, c in cap.items():
        assert r["metrics"]["supplier_reliability"].get(s, {}).get("units", 0) <= c * M.HORIZON
    d = M.EXPERIMENTS[3]
    assert d["id"] == "D" and all(x["type"] == "capacity_loss" and x["magnitude"] == 0.35 for x in d["disruptions"])
    total = sum(v["capacity"] for v in SUP.values())
    assert 1.2 * M.TOTAL < 0.35 * total < 1.5 * M.TOTAL and 0.35 * max(v["capacity"] for v in SUP.values()) < M.TOTAL      # tight in aggregate, no single supplier can carry the chain


def test_capacity_loss_really_limits_what_suppliers_ship_and_binds_for_the_small_supplier():
    res = run("agent", M.EXPERIMENTS[3]["disruptions"], 3000, horizon=70)
    ship = {k: sum(e["qty"] for e in res["events"] if e["type"] == "SHIPMENT_SENT" and e["node"] == k and 30 <= e["day"] < 60) for k in SUP}
    for k, v in SUP.items():
        assert ship[k] <= int(v["capacity"] * 0.35) * 30, (k, ship[k])                         # never more than the reduced capacity in the window
    assert ship["S3"] == int(SUP["S3"]["capacity"] * 0.35) * 30                                 # the express supplier is capacity-bound the whole window
    base = run("agent", [], 3000, horizon=70)
    assert res["metrics"]["total_demand"] == base["metrics"]["total_demand"]


# ------------------------------------------------------------------------------------------------ determinism, paired seeds, both engines
@pytest.mark.parametrize("engine", ["legacy", "agent"])
def test_runs_are_deterministic_and_conserve_units_in_every_experiment(engine):
    for e in M.EXPERIMENTS:
        net = M.network(e["network"])
        a, b = run(engine, e["disruptions"], 3001, net=net), run(engine, e["disruptions"], 3001, net=net)
        assert a["metrics"] == b["metrics"] and a["timeseries"] == b["timeseries"], (engine, e["id"])
        c = a["metrics"]["conservation"]
        assert c["initial_stock"] + c["supplied"] == c["served"] + c["final_stock"] + c["in_transit"] + c["conversion_difference"], (engine, e["id"])


def test_demand_is_identical_across_policies_and_across_non_demand_disruptions_for_the_same_seed():
    seed = 3002
    series = {}
    for name in ("shared", "single", "diversified", "cost"):
        series[name] = [t["demand"] for t in run("agent", [], seed, M.POLICIES[name])["timeseries"]]
    assert all(s == series["shared"] for s in series.values())                                # policy changes decisions, never the draws
    for e in M.EXPERIMENTS:
        if e["id"] == "H" or e["network"]:
            continue
        assert [t["demand"] for t in run("agent", e["disruptions"], seed)["timeseries"]] == series["shared"], e["id"]
    surge = run("agent", M.EXPERIMENTS[-1]["disruptions"], seed)["timeseries"]
    assert [t["demand"] for t in surge][:M.START] == series["shared"][:M.START] and sum(t["demand"] for t in surge) > sum(series["shared"])
    assert [t["demand"] for t in run("legacy", [], seed)["timeseries"]] != series["shared"]       # the engines do NOT share streams: cross-engine pairs are not matched


def test_seed_sets_are_independent():
    assert len(set(M.DEVELOPMENT_SEEDS)) == len(set(M.VALIDATION_SEEDS)) == 30
    taken = set(B.SEEDS) | set(range(2000, 2030))
    assert set(M.DEVELOPMENT_SEEDS).isdisjoint(M.VALIDATION_SEEDS) and taken.isdisjoint(M.DEVELOPMENT_SEEDS) and taken.isdisjoint(M.VALIDATION_SEEDS)


# ------------------------------------------------------------------------------------------------ disruptions and recovery
def test_disruptions_have_consequences_that_depend_on_the_policy():
    seeds = M.DEVELOPMENT_SEEDS[:12]
    for name, floor in (("single", 0.01), ("shared", 0.0)):
        hit = [run("agent", [M.EXPERIMENTS[2]["disruptions"][0]], s, M.POLICIES[name])["metrics"]["fill_rate"] for s in seeds]
        ok = [run("agent", [], s, M.POLICIES[name])["metrics"]["fill_rate"] for s in seeds]
        assert sum(ok) / 12 - sum(hit) / 12 > floor, name                                         # losing the preferred supplier costs single-source and shared buyers service
    assert M.PREFERRED == "S1" and M.EXPERIMENTS[2]["disruptions"][0]["target"] == "S1"


def test_a_failed_supplier_is_used_again_after_it_recovers():
    seeds = M.DEVELOPMENT_SEEDS[:3]
    ph = X.phase_shares(M.POLICIES["shared"], M.EXPERIMENTS[5]["disruptions"], seeds)
    during, after = ph["days 30-59"], ph["days 60-89"]
    assert during["S1"] < 0.15 and during["S3"] < 0.15                                           # both failed suppliers are (nearly) abandoned while down
    assert after["S1"] + after["S3"] > during["S1"] + during["S3"] + 0.1                          # ... and taken up again after day 60
    assert abs(sum(after.values()) - 1) < 0.02


def test_the_experiment_definitions_are_valid_and_complete():
    assert [e["id"] for e in M.EXPERIMENTS] == ["A", "B", "C", "D", "E", "F", "G1", "G2", "H"] and all(e["expect"] and e["name"] for e in M.EXPERIMENTS)
    for e in M.EXPERIMENTS:
        net = M.network(e["network"])
        nodes = [NodeSpec.from_dict(n) for n in net["nodes"]]
        assert validate_disruptions(nodes, [Disruption.from_dict(d) for d in e["disruptions"]]) == []
        assert all(d["start"] < M.HORIZON for d in e["disruptions"])
    assert list(M.POLICIES) == ["shared", "single", "primary_backup", "diversified", "cost", "reliability", "risk_aware", "role"]
    for name, pol in M.POLICIES.items():
        assert validate_policy({"engine": "agent", **pol}, {n.key for n in NODES}) == [], name
    # "primary_backup" with the shared weights IS the shared rule; the benchmark's version differs by using the risk-aware score
    a = run("agent", [], 3003, {"sourcing": "primary_backup"})
    b = run("agent", [], 3003, {})
    assert a["metrics"]["fill_rate"] == b["metrics"]["fill_rate"] and a["metrics"]["costs"] == b["metrics"]["costs"]


@pytest.mark.parametrize("engine", ["legacy", "agent"])
def test_every_experiment_can_be_submitted_as_a_batch(env, engine):
    c, _ = env
    for variant in (None, "express_premium", "long_leads"):
        n = M.network(variant)
        net = c.post("/api/networks", json={"name": n["name"], "description": n["description"], "nodes": n["nodes"], "lanes": n["lanes"]})
        assert net.status_code == 201, net.text
        for e in [e for e in M.EXPERIMENTS if e["network"] == variant]:
            sc = c.post("/api/scenarios", json={"network_id": net.json()["id"], "name": e["id"], "horizon": M.HORIZON, "seed": 1, "disruptions": e["disruptions"], "policy": {"engine": engine}})
            assert sc.status_code == 201, (e["id"], sc.text)
            r = c.post(f"/api/scenarios/{sc.json()['id']}/batches", json={"mode": "monte_carlo", "trials": 2, "seed_strategy": "explicit", "seeds": M.VALIDATION_SEEDS[:2],
                                                                           "treatment": {"policy": {"engine": engine} if engine == "legacy" else M.POLICIES["diversified"]}})
            assert r.status_code == 201, (e["id"], r.text)
            c.post(f"/api/batches/{r.json()['id']}/cancel")


def test_the_runner_returns_the_documented_structure_and_pairs_policies_by_seed():
    out = X.run("development", trials=3, only=["A", "C"], policies=["diversified", "single"], legacy=False, phases=0)
    assert out["benchmark"]["definition_hash"] == M.definition_hash() and out["seeds"] == M.DEVELOPMENT_SEEDS[:3]
    a, c = out["experiments"]["A"], out["experiments"]["C"]
    assert set(a["policies"]) == {"shared", "single", "diversified"} and a["policies"]["shared"]["completed"] == 3 and "paired_vs_shared" not in a["policies"]["shared"]
    pv = c["policies"]["diversified"]["paired_vs_shared"]["fill_rate"]
    assert pv["n"] == 3 and abs(pv["diff"]["mean"] - (sum(c["policies"]["diversified"]["per_trial"]["fill_rate"]) - sum(c["policies"]["shared"]["per_trial"]["fill_rate"])) / 3) < 1e-12
    assert "impact_vs_healthy" in c["policies"]["shared"] and c["policies"]["shared"]["impact_vs_healthy"]["fill_rate"]["n"] == 3
    assert set(c["policies"]["shared"]["supplier_utilisation"]) == {"S1", "S2", "S3", "S4"}
    assert "| diversified |" in X.markdown(out)


# ------------------------------------------------------------------------------------------------ committed results
def _load(name, require=()):
    return frozen_json(name, require)                     # never skips: a missing, empty, malformed or incomplete frozen file is an explicit failure (conftest.frozen_json)


@pytest.mark.parametrize("split,name,seeds", [("development", "ms_benchmark_development_v1.0.0.json", M.DEVELOPMENT_SEEDS), ("validation", "ms_benchmark_validation_v1.0.0.json", M.VALIDATION_SEEDS)])
def test_committed_results_belong_to_this_definition_and_are_complete_and_consistent(split, name, seeds):
    from supplymind.engine.metrics import METRICS_VERSION
    r = _load(name, ("split", "seeds", "benchmark", "metrics_version", "experiments"))
    assert r["split"] == split and r["seeds"] == seeds and r["benchmark"]["definition_hash"] == M.definition_hash(), "definition changed: new version + fresh validation seeds"
    assert r["metrics_version"] == METRICS_VERSION and set(r["experiments"]) == {e["id"] for e in M.EXPERIMENTS}
    for eid, e in r["experiments"].items():
        want = set(M.POLICIES) | ({"legacy"} if e["network"] is None else set())
        assert set(e["policies"]) == want, eid
        for pname, d in e["policies"].items():
            assert d["completed"] == 30 and d["failed"] == 0 and d["cancelled"] == 0 and d["status"] == "completed", (eid, pname)
            assert all(len(v) == 30 for v in d["per_trial"].values())
            if "paired_vs_shared" in d:                                                         # recompute one paired statistic from the stored per-trial arrays
                sh = e["policies"]["shared"]["per_trial"]["operating_profit"]
                mine = d["per_trial"]["operating_profit"]
                assert abs(d["paired_vs_shared"]["operating_profit"]["diff"]["mean"] - sum(b - a for a, b in zip(sh, mine)) / 30) < 1e-6
    shared_fill = [x for e in r["experiments"].values() for x in e["policies"]["shared"]["per_trial"]["fill_rate"]]
    assert all(0.0 <= x <= 1.0 for x in shared_fill)


def test_validation_results_were_not_produced_from_development_seeds():
    assert set(_load("ms_benchmark_validation_v1.0.0.json", ("seeds",))["seeds"]).isdisjoint(M.DEVELOPMENT_SEEDS)


def test_superseded_development_drafts_are_kept():
    # the draft5 file is MANDATORY (it is digest-pinned): "kept" must fail when it is gone, never pass vacuously
    for f in ("ms_benchmark_development_draft5-superseded.json",):
        b = _load(f, ("benchmark",))["benchmark"]
        assert b["id"] == M.MS_ID and b["definition_hash"] != M.definition_hash()
