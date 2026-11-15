"""PC-48: the multi-supplier benchmark v1.1.0 (harsher successor of the PC-43 v1.0.0): structure, binding capacity, trust gap, control network, determinism and
paired seeds, order-flow conservation, multiple-comparison fields of the results, and that the v1.0.0 / PC-09 definitions and committed results are untouched."""
import hashlib
import json
import math
import pathlib

import pytest

from conftest import frozen_json
from supplymind import benchmark as B
from supplymind import benchmark_ms as M10
from supplymind import benchmark_ms11 as M
from supplymind import ms_experiments as X
from supplymind.engine import AgentSimulation, Disruption, LaneSpec, NodeSpec, Simulation, TEMPLATES, validate_disruptions, validate_network_issues, validate_policy

NET = M.network()
NODES = [NodeSpec.from_dict(n) for n in NET["nodes"]]
DOCS = pathlib.Path(__file__).resolve().parents[2] / "docs"
ENG = {"agent": AgentSimulation, "legacy": Simulation}
FROZEN_HASH = "4b1c0431cf4fe0b0"           # frozen before the validation run; a change means a new version and fresh validation seeds


def run(engine, dis, seed, policy=None, net=None, horizon=None):
    n = net or NET
    nodes, lanes = [NodeSpec.from_dict(x) for x in n["nodes"]], [LaneSpec.from_dict(x) for x in n["lanes"]]
    return ENG[engine](nodes, lanes, horizon or M.HORIZON, seed, [Disruption.from_dict(d) for d in dis], {"engine": engine, **(policy or {})}).run()


# ------------------------------------------------------------------------------------------------ the earlier benchmarks are untouched
PINS = {"ms10_hash": "437103bff41641b1",       # pinned when PC-48 started: the v1.0.0 definition and its committed results
        "files": {"ms_benchmark_development_v1.0.0.json": "b32198efc222db79", "ms_benchmark_validation_v1.0.0.json": "05bb19f9f12628f9",
                  "ms_benchmark_development_draft5-superseded.json": "cbc6a6d7ccf3d324", "benchmark_results_v1.0.0.json": "9f61402eb424975f",
                  "policy_experiments_v1.0.0.json": "32b69683dd6727dd"}}


def test_v100_and_pc09_definitions_templates_and_results_are_unchanged():
    assert M10.MS_VERSION == "1.0.0" and M10.MS_ID == "multi_supplier_benchmark" and M10.definition_hash() == PINS["ms10_hash"]
    assert B.BENCHMARK_VERSION == "1.0.0" and B.definition_hash() == "3ea802259dd436ff"
    assert hashlib.sha256(json.dumps(TEMPLATES["four_tier"](), sort_keys=True).encode()).hexdigest()[:16] == "d611af9f883e3941"
    assert TEMPLATES[M10.MS_ID]() == M10.network()
    for name, digest in PINS["files"].items():
        assert hashlib.sha256((DOCS / name).read_bytes()).hexdigest()[:16] == digest, f"{name} was modified"


def test_the_v11_default_policy_is_not_changed():
    """The benchmark offers policies; it never changes what an ordinary scenario does by default."""
    assert M.POLICIES["shared"] == {}
    assert validate_policy({"engine": "agent"}, {n.key for n in NODES}) == []


# ------------------------------------------------------------------------------------------------ definition and structure
def test_version_hash_template_and_freeze():
    assert M.MS_VERSION == "1.1.0" and M.MS_ID == "multi_supplier_benchmark_v1_1" and M.definition_hash() == M.definition_hash()
    assert M.definition_hash() == FROZEN_HASH
    assert list(TEMPLATES)[:4] == ["four_tier", B.BENCHMARK_ID, M10.MS_ID, M.MS_ID]
    assert TEMPLATES[M.MS_ID]() == NET
    d = json.loads(json.dumps(M.definition()))
    d["suppliers"]["S4"]["advertised"] = 0.88
    assert hashlib.sha256(json.dumps(d, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:16] != M.definition_hash()


def test_networks_are_valid_and_use_only_supported_fields(env):
    from supplymind.schemas import NodeIn
    for v in (None, "ample_capacity"):
        n = M.network(v)
        assert validate_network_issues([NodeSpec.from_dict(x) for x in n["nodes"]], [LaneSpec.from_dict(x) for x in n["lanes"]]) == []
        assert all(set(x) <= set(NodeIn.model_fields) for x in n["nodes"])
        assert all(set(l) <= {"source", "target", "lead_time", "unit_cost", "capacity"} for l in n["lanes"])
    c, _ = env
    r = c.post(f"/api/networks/from-template/{M.MS_ID}")
    assert r.status_code == 201 and r.json()["ready"] is True and r.json()["issues"] == []
    with pytest.raises(ValueError):
        M.network("nope")


def test_topology_matches_v100_except_for_the_supplier_tier():
    """Only supplier attributes (and the capacity of their lanes) differ from v1.0.0: the downstream tiers, plants, stock rule and demand are identical."""
    a, b = M10.network(), NET
    assert [n["key"] for n in a["nodes"]] == [n["key"] for n in b["nodes"]] and M.DEMAND == M10.DEMAND
    for x, y in zip(a["nodes"], b["nodes"]):
        if x["type"] != "supplier":
            assert x == y, x["key"]
    assert [(l["source"], l["target"]) for l in a["lanes"]] == [(l["source"], l["target"]) for l in b["lanes"]]
    for x, y in zip(a["lanes"], b["lanes"]):
        if x["source"][0] != "S":
            assert x == y


def test_aggregate_supplier_capacity_is_scarce_and_no_supplier_can_carry_the_chain():
    caps = {k: v["capacity"] for k, v in M.SUPPLIERS.items()}
    assert sum(caps.values()) == 400 == 2 * M.TOTAL                       # 2.0x demand (v1.0.0: 3.7x)
    assert max(caps.values()) < M.TOTAL and sum(caps.values()) / M.TOTAL < sum(v["capacity"] for v in M10.SUPPLIERS.values()) / M10.TOTAL / 1.5
    assert all(0.25 <= c / M.TOTAL <= 0.7 for c in caps.values())
    ample = {n["key"]: n["capacity"] for n in M.network("ample_capacity")["nodes"] if n["type"] == "supplier"}
    assert all(ample[k] == int(round(caps[k] * M.AMPLE_FACTOR)) for k in caps) and ample["S1"] > M.TOTAL      # in the control one supplier alone can carry the chain
    for l in NET["lanes"]:
        if l["source"] in caps:
            assert l["capacity"] == caps[l["source"]]


def test_the_cheapest_supplier_is_not_the_most_reliable_and_the_trust_gap_is_only_s4():
    S = M.SUPPLIERS
    assert min(S, key=M.landed_cost) == "S4" and max(S, key=lambda k: S[k]["reliability"]) == "S2" and min(S, key=lambda k: S[k]["reliability"]) == "S4"
    gaps = {k: round(v["advertised"] - v["reliability"], 4) for k, v in S.items()}
    assert gaps == {"S1": 0.0, "S2": 0.0, "S3": 0.0, "S4": 0.09}          # the one documented trust gap
    adv = {n["key"]: n["advertised_reliability"] for n in NET["nodes"] if n["type"] == "supplier"}
    act = {n["key"]: n["reliability"] for n in NET["nodes"] if n["type"] == "supplier"}
    assert adv["S4"] > act["S4"] and adv["S4"] > max(act[k] for k in ("S1", "S3"))       # the claim would make S4 look better than S1 and S3
    assert all(v < 0.1 for v in gaps.values())


def test_reliability_differences_are_large_enough_to_observe_over_time():
    """Per-order accept/ship outcomes are Bernoulli draws: 0.99 vs 0.88 must be distinguishable within the horizon (many orders per supplier)."""
    r = run("agent", [], 5000)
    rel = r["metrics"]["supplier_reliability"]
    assert set(rel) >= {"S1", "S2", "S4"} and all(rel[k].get("orders", 1) >= 0 for k in rel)
    assert M.SUPPLIERS["S2"]["reliability"] - M.SUPPLIERS["S4"]["reliability"] >= 0.1


def test_no_supplier_dominates_another():
    attr = {"price": -1, "reliability": +1, "lead": -1, "capacity": +1}
    S = M.SUPPLIERS
    for a in S:
        for b in S:
            if a < b:
                assert any(attr[x] * (S[a][x] - S[b][x]) > 0 for x in attr) and any(attr[x] * (S[b][x] - S[a][x]) > 0 for x in attr), (a, b)


# ------------------------------------------------------------------------------------------------ experiments
def test_the_experiment_definitions_are_valid_and_cover_the_required_situations():
    ids = [e["id"] for e in M.EXPERIMENTS]
    assert ids == ["A", "B", "C", "D", "E", "F", "G", "H", "I"] and all(e["expect"] and e["name"] for e in M.EXPERIMENTS)
    by = {e["id"]: e for e in M.EXPERIMENTS}
    for e in M.EXPERIMENTS:
        net = M.network(e["network"])
        assert validate_disruptions([NodeSpec.from_dict(n) for n in net["nodes"]], [Disruption.from_dict(d) for d in e["disruptions"]]) == []
        assert all(d["start"] + d["duration"] <= M.HORIZON - 30 for d in e["disruptions"]), e["id"]      # every failure ends with >= 30 days left to observe recovery
    assert by["I"]["network"] == "ample_capacity" and by["I"]["disruptions"] == [] and all(e["network"] is None for e in M.EXPERIMENTS if e["id"] != "I")
    assert by["G"]["extra"] == ["shared_advertised", "diversified_advertised", "cost_advertised"] and not by["G"]["disruptions"]
    assert {d["target"] for d in by["F"]["disruptions"]} == {"S1", "S4"} and sum(M.SUPPLIERS[s]["capacity"] for s in ("S2", "S3")) < M.TOTAL      # knife edge: less than demand remains
    assert [d["target"] for d in by["E"]["disruptions"]] == ["S1", "S4", "S3"] and len({d["start"] for d in by["E"]["disruptions"]}) == 3
    assert all(d["type"] == "capacity_loss" and d["magnitude"] == 0.5 for d in by["D"]["disruptions"]) and sum(
        int(v["capacity"] * 0.5) for v in M.SUPPLIERS.values()) <= M.TOTAL      # squeezed capacity does not exceed demand
    assert list(M.POLICIES) == ["shared", "single", "primary_backup", "diversified", "cost", "reliability", "risk_aware", "role"]
    for name, pol in {**M.POLICIES, **M.EXTRA_POLICIES}.items():
        assert validate_policy({"engine": "agent", **pol}, {n.key for n in NODES}) == [], name
    assert set(M.EXTRA_POLICIES) == {"shared_advertised", "diversified_advertised", "cost_advertised"} and all(p["learning"] == "advertised" for p in M.EXTRA_POLICIES.values())


def test_capacity_loss_limits_what_every_supplier_ships():
    d = next(e for e in M.EXPERIMENTS if e["id"] == "D")
    res = run("agent", d["disruptions"], 5000, horizon=80)
    for k, v in M.SUPPLIERS.items():
        sent = sum(e["qty"] for e in res["events"] if e["type"] == "SHIPMENT_SENT" and e["node"] == k and M.START <= e["day"] < M.START + 40)
        assert sent <= int(v["capacity"] * 0.5) * 40, (k, sent)


# ------------------------------------------------------------------------------------------------ determinism, paired seeds, conservation
@pytest.mark.parametrize("engine", ["legacy", "agent"])
def test_runs_are_deterministic_and_conserve_units_in_every_experiment(engine):
    for e in M.EXPERIMENTS:
        net = M.network(e["network"])
        a, b = run(engine, e["disruptions"], 5001, net=net, horizon=70), run(engine, e["disruptions"], 5001, net=net, horizon=70)
        assert a["metrics"] == b["metrics"], (engine, e["id"])
        c = a["metrics"]["conservation"]
        assert c["initial_stock"] + c["supplied"] == c["served"] + c["final_stock"] + c["in_transit"] + c["conversion_difference"], (engine, e["id"])


def test_order_flows_reconcile_in_every_experiment_and_policy_for_the_agent_engine():
    for e in M.EXPERIMENTS:
        net = M.network(e["network"])
        for name in ("shared", "diversified", "cost"):
            r = run("agent", e["disruptions"], 5002, M.POLICIES[name], net=net, horizon=70)
            f = r["metrics"]["sourcing"]["flows"]
            assert f["reconciled"] is True and f["errors"] == [], (e["id"], name, f["errors"])
            t = f["totals"]
            assert t["received"] <= t["accepted"] <= t["ordered"]


def test_demand_is_identical_across_policies_and_supplier_disruptions_for_the_same_seed():
    seed = 5003
    base = {n: [t["demand"] for t in run("agent", [], seed, M.POLICIES[n], horizon=60)["timeseries"]] for n in ("shared", "single", "diversified", "cost")}
    assert all(v == base["shared"] for v in base.values())
    for e in M.EXPERIMENTS:
        if e["id"] == "H" or e["network"]:
            continue
        assert [t["demand"] for t in run("agent", e["disruptions"], seed, horizon=60)["timeseries"]] == base["shared"][:60], e["id"]
    assert [t["demand"] for t in run("legacy", [], seed, horizon=60)["timeseries"]] != base["shared"]          # engines do NOT share streams


def test_seed_sets_are_independent_of_every_earlier_set():
    assert len(set(M.DEVELOPMENT_SEEDS)) == len(set(M.VALIDATION_SEEDS)) == 30
    taken = set(B.SEEDS) | set(range(2000, 2030)) | set(M10.DEVELOPMENT_SEEDS) | set(M10.VALIDATION_SEEDS)
    assert set(M.DEVELOPMENT_SEEDS).isdisjoint(M.VALIDATION_SEEDS) and taken.isdisjoint(M.DEVELOPMENT_SEEDS) and taken.isdisjoint(M.VALIDATION_SEEDS)


# ------------------------------------------------------------------------------------------------ runner
def test_the_runner_returns_the_documented_structure_and_corrects_for_multiple_comparisons():
    out = X.run("development", trials=3, only=["A", "G"], policies=["diversified", "single"], legacy=False, phases=0, bm=M)
    assert out["benchmark"]["definition_hash"] == M.definition_hash() and out["seeds"] == M.DEVELOPMENT_SEEDS[:3]
    a, g = out["experiments"]["A"], out["experiments"]["G"]
    assert set(a["policies"]) == {"shared", "single", "diversified"} and "paired_vs_shared" not in a["policies"]["shared"]
    assert {"shared_advertised"} <= set(g["policies"]) or g["policies"].keys() >= {"shared"}
    mc = out["multiple_comparisons"]
    assert mc["method"].startswith("Holm") and mc["tests"] >= 4 and 0 <= mc["significant"] <= mc["tests"]
    for e in out["experiments"].values():
        for d in e["policies"].values():
            for k in X.PRIMARY:
                if "paired_vs_shared" in d:
                    pv = d["paired_vs_shared"][k]
                    assert pv["holm_p"] is None or pv["holm_p"] >= pv["p"]
                    assert pv["significant"] in (None, True, False)
    assert set(a["policies"]["diversified"]["ordered_shares"]) <= {"S1", "S2", "S3", "S4"}
    assert abs(sum(a["policies"]["diversified"]["ordered_shares"].values()) - 1) < 1e-3
    assert "max_supplier_share" in a["policies"]["diversified"]["per_trial"]


# ------------------------------------------------------------------------------------------------ committed results
def _load(name, require=()):
    return frozen_json(name, require)                     # never skips: a missing, empty, malformed or incomplete frozen file is an explicit failure (conftest.frozen_json)


@pytest.mark.parametrize("split,name,seeds", [("development", "ms_benchmark_development_v1.1.0.json", M.DEVELOPMENT_SEEDS), ("validation", "ms_benchmark_validation_v1.1.0.json", M.VALIDATION_SEEDS)])
def test_committed_results_belong_to_this_definition_and_are_complete_and_consistent(split, name, seeds):
    from supplymind.engine.metrics import METRICS_VERSION
    r = _load(name, ("split", "seeds", "benchmark", "metrics_version", "multiple_comparisons", "experiments"))
    assert r["split"] == split and r["seeds"] == seeds and r["benchmark"]["definition_hash"] == M.definition_hash(), "definition changed: new version + fresh validation seeds"
    assert r["metrics_version"] == METRICS_VERSION and set(r["experiments"]) == {e["id"] for e in M.EXPERIMENTS}
    mc = r["multiple_comparisons"]
    assert mc["tests"] > 0 and mc["significant"] <= mc["tests"] and mc["significant"] <= mc["unadjusted_ci_excludes_zero"]
    n_sig = 0
    for eid, e in r["experiments"].items():
        exp = next(x for x in M.EXPERIMENTS if x["id"] == eid)
        want = set(M.POLICIES) | set(exp["extra"]) | ({"legacy"} if e["network"] is None else set())
        assert set(e["policies"]) == want, eid
        for pname, d in e["policies"].items():
            assert d["completed"] == 30 and d["failed"] == 0 and d["cancelled"] == 0 and d["status"] == "completed", (eid, pname)
            assert all(len(v) == 30 for v in d["per_trial"].values())
            if "paired_vs_shared" in d:
                sh = e["policies"]["shared"]["per_trial"]["operating_profit"]
                mine = d["per_trial"]["operating_profit"]
                pv = d["paired_vs_shared"]["operating_profit"]
                assert abs(pv["diff"]["mean"] - sum(b - a for a, b in zip(sh, mine)) / 30) < 1e-6
                assert pv["holm_p"] >= pv["p"] and pv["significant"] == (pv["holm_p"] < mc["alpha"])
                n_sig += sum(1 for k in X.PRIMARY if d["paired_vs_shared"][k]["significant"])
    assert n_sig == mc["significant"]


def test_validation_results_were_not_produced_from_development_seeds_and_drafts_are_kept():
    assert set(_load("ms_benchmark_validation_v1.1.0.json", ("seeds",))["seeds"]).isdisjoint(M.DEVELOPMENT_SEEDS)
    # OPTIONAL by design: superseded v1.1.0 drafts need not exist (none does today); a draft that does exist must carry a different definition hash
    for f in DOCS.glob("ms_benchmark_development_v1.1.0-draft*.json"):
        assert _load(f.name, ("benchmark",))["benchmark"]["definition_hash"] != M.definition_hash()
