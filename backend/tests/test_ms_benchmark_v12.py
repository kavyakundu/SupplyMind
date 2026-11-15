"""PC-50: the multi-supplier benchmark v1.2.0 (removes the fill-rate ceiling of v1.1.0): structure and parameter integrity, binding supplier capacity, lean buffers,
the acceptance conditions of "no fill ceiling" (on the committed development and validation results), determinism, paired seeds, seed separation, multiple-comparison
fields, PC-49 ledger compatibility, and that every earlier benchmark (PC-09, v1.0.0, v1.1.0), the default template and their committed results are untouched."""
import hashlib
import json
import pathlib

import pytest

from conftest import frozen_json
from supplymind import benchmark as B
from supplymind import benchmark_ms as M10
from supplymind import benchmark_ms11 as M11
from supplymind import benchmark_ms12 as M
from supplymind import ms_experiments as X
from supplymind.engine import AgentSimulation, Disruption, LaneSpec, NodeSpec, Simulation, TEMPLATES, validate_disruptions, validate_network_issues, validate_policy

NET = M.network()
NODES = [NodeSpec.from_dict(n) for n in NET["nodes"]]
DOCS = pathlib.Path(__file__).resolve().parents[2] / "docs"
ENG = {"agent": AgentSimulation, "legacy": Simulation}
FROZEN_HASH = "2208aec9ceb82e3f"           # frozen before the validation run; a change means a new version and fresh validation seeds
DISRUPTED = ["B", "C", "D", "E", "F", "H"]


def run(engine, dis, seed, policy=None, net=None, horizon=None):
    n = net or NET
    nodes, lanes = [NodeSpec.from_dict(x) for x in n["nodes"]], [LaneSpec.from_dict(x) for x in n["lanes"]]
    return ENG[engine](nodes, lanes, horizon or M.HORIZON, seed, [Disruption.from_dict(d) for d in dis], {"engine": engine, **(policy or {})}).run()


# ------------------------------------------------------------------------------------------------ the earlier benchmarks are untouched
PINS = {"ms10_hash": "437103bff41641b1", "ms11_hash": "4b1c0431cf4fe0b0",
        "files": {"ms_benchmark_development_v1.0.0.json": "b32198efc222db79", "ms_benchmark_validation_v1.0.0.json": "05bb19f9f12628f9",
                  "ms_benchmark_development_draft5-superseded.json": "cbc6a6d7ccf3d324", "benchmark_results_v1.0.0.json": "9f61402eb424975f",
                  "policy_experiments_v1.0.0.json": "32b69683dd6727dd",
                  "ms_benchmark_development_v1.1.0.json": "adc8c1a3397fda73", "ms_benchmark_validation_v1.1.0.json": "284be8776d1b7b9f"}}


def test_all_earlier_definitions_templates_and_results_are_unchanged():
    assert M10.definition_hash() == PINS["ms10_hash"] and M11.definition_hash() == PINS["ms11_hash"] and M11.MS_VERSION == "1.1.0"
    assert B.BENCHMARK_VERSION == "1.0.0" and B.definition_hash() == "3ea802259dd436ff"
    assert hashlib.sha256(json.dumps(TEMPLATES["four_tier"](), sort_keys=True).encode()).hexdigest()[:16] == "d611af9f883e3941"
    assert TEMPLATES[M10.MS_ID]() == M10.network() and TEMPLATES[M11.MS_ID]() == M11.network()
    for name, digest in PINS["files"].items():
        assert hashlib.sha256((DOCS / name).read_bytes()).hexdigest()[:16] == digest, f"{name} was modified"


FROZEN_RESULTS = {"ms_benchmark_development_v1.2.0.json": "ff3fa9ec15fc1f8f", "ms_benchmark_validation_v1.2.0.json": "0126699b5f226254"}


def test_the_frozen_v120_result_files_are_pinned_and_validation_ran_once_on_fresh_seeds():
    """The development and validation results of v1.2.0 are immutable evidence (a changed file means the benchmark or its numbers were altered after the fact)."""
    for name, digest in FROZEN_RESULTS.items():
        assert hashlib.sha256((DOCS / name).read_bytes()).hexdigest()[:16] == digest, f"{name} was modified"
    val, dev = json.loads((DOCS / "ms_benchmark_validation_v1.2.0.json").read_text(encoding="utf-8")), json.loads((DOCS / "ms_benchmark_development_v1.2.0.json").read_text(encoding="utf-8"))
    assert val["benchmark"]["definition_hash"] == dev["benchmark"]["definition_hash"] == FROZEN_HASH == M.definition_hash()
    assert val["seeds"] == M.VALIDATION_SEEDS and dev["seeds"] == M.DEVELOPMENT_SEEDS and set(val["seeds"]).isdisjoint(dev["seeds"])
    assert sorted(p.name for p in DOCS.glob("ms_benchmark_validation_v1.2*.json")) == ["ms_benchmark_validation_v1.2.0.json"]      # exactly one validation result: no re-runs kept or hidden


def test_the_default_policy_is_not_changed():
    assert M.POLICIES["shared"] == {} and M.POLICIES == M11.POLICIES and M.EXTRA_POLICIES == M11.EXTRA_POLICIES
    assert validate_policy({"engine": "agent"}, {n.key for n in NODES}) == []


# ------------------------------------------------------------------------------------------------ definition and structure
def test_version_hash_template_and_freeze():
    assert M.MS_VERSION == "1.2.0" and M.MS_ID == "multi_supplier_benchmark_v1_2" and M.definition_hash() == FROZEN_HASH
    assert list(TEMPLATES)[:5] == ["four_tier", B.BENCHMARK_ID, M10.MS_ID, M11.MS_ID, M.MS_ID] and TEMPLATES[M.MS_ID]() == NET
    d = json.loads(json.dumps(M.definition()))
    d["stock_rule"]["z"] = 1.65
    assert hashlib.sha256(json.dumps(d, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:16] != M.definition_hash()


def test_networks_are_valid_and_use_only_supported_fields(env):
    from supplymind.schemas import NodeIn
    for v in (None, "generous_control"):
        n = M.network(v)
        assert validate_network_issues([NodeSpec.from_dict(x) for x in n["nodes"]], [LaneSpec.from_dict(x) for x in n["lanes"]]) == []
        assert all(set(x) <= set(NodeIn.model_fields) for x in n["nodes"])
        assert all(set(l) <= {"source", "target", "lead_time", "unit_cost", "capacity"} for l in n["lanes"])
    c, _ = env
    r = c.post(f"/api/networks/from-template/{M.MS_ID}")
    assert r.status_code == 201 and r.json()["ready"] is True and r.json()["issues"] == []
    with pytest.raises(ValueError):
        M.network("nope")


def test_only_suppliers_and_buffers_differ_from_v110():
    """Topology, node set, lanes, demand, prices, reliabilities, advertised claims, lead times and policies are those of v1.1.0; capacities and stock levels differ."""
    a, b = M11.network(), NET
    assert [n["key"] for n in a["nodes"]] == [n["key"] for n in b["nodes"]] and M.DEMAND == M11.DEMAND
    assert [(l["source"], l["target"], l["lead_time"], l["unit_cost"]) for l in a["lanes"]] == [(l["source"], l["target"], l["lead_time"], l["unit_cost"]) for l in b["lanes"]]
    for k in M.SUPPLIERS:
        for f in ("price", "reliability", "advertised", "lead", "lane", "name"):
            assert M.SUPPLIERS[k][f] == M11.SUPPLIERS[k][f], (k, f)
    for x, y in zip(a["nodes"], b["nodes"]):
        assert {k: v for k, v in x.items() if k not in ("capacity", "reorder_point", "order_up_to", "initial_inventory", "storage_capacity")} == \
               {k: v for k, v in y.items() if k not in ("capacity", "reorder_point", "order_up_to", "initial_inventory", "storage_capacity")}, x["key"]
        if x["type"] != "supplier":
            assert x.get("capacity") == y.get("capacity"), x["key"]          # plants, warehouses, distributors keep their throughput capacity
    assert M.FACTORIES == M11.FACTORIES and M.PRICE == M11.PRICE and M.PENALTY == M11.PENALTY


def test_supplier_capacity_is_scarce_and_binding():
    caps = {k: v["capacity"] for k, v in M.SUPPLIERS.items()}
    assert caps == {"S1": 70, "S2": 60, "S3": 40, "S4": 80} and sum(caps.values()) == 250 == 1.25 * M.TOTAL
    assert sum(caps.values()) < sum(v["capacity"] for v in M11.SUPPLIERS.values()) / 1.5 and max(caps.values()) <= 0.4 * M.TOTAL
    assert sum(c for k, c in caps.items() if k != "S1") < M.TOTAL and sum(c for k, c in caps.items() if k != "S4") < M.TOTAL      # the preferred and the cheapest supplier
    for l in NET["lanes"]:
        if l["source"] in caps:
            assert l["capacity"] == caps[l["source"]]
    ample = {n["key"]: n["capacity"] for n in M.network("generous_control")["nodes"] if n["type"] == "supplier"}
    assert ample["S1"] > M.TOTAL and all(ample[k] == round(caps[k] * M.AMPLE_FACTOR) for k in caps)      # the control only: one supplier alone can carry the chain


def test_buffers_are_lean_in_the_base_network_and_generous_in_the_control():
    lean, gen = NET, M.network("generous_control")
    by = lambda n: {x["key"]: x for x in n["nodes"] if x["type"] != "supplier"}
    for k, x in by(lean).items():
        g = by(gen)[k]
        assert x["order_up_to"] < g["order_up_to"] and x["reorder_point"] < g["reorder_point"], k
        assert x["reorder_point"] <= x["initial_inventory"] <= x["order_up_to"]
    old = by(M11.network())
    for k, x in by(lean).items():
        assert x["order_up_to"] < old[k]["order_up_to"], k                       # leaner than v1.1.0
        assert by(gen)[k]["order_up_to"] == old[k]["order_up_to"] and by(gen)[k]["reorder_point"] == old[k]["reorder_point"], k      # the control keeps the v1.1.0 rule
    assert (M.Z12, M.REVIEW12) == (0.5, 2) and (M.Z_CONTROL, M.REVIEW_CONTROL) == (B.Z, B.REVIEW_DAYS)


def test_cheapest_is_not_most_reliable_and_trust_gap_only_s4():
    S = M.SUPPLIERS
    assert min(S, key=M.landed_cost) == "S4" and max(S, key=lambda k: S[k]["reliability"]) == "S2"
    assert {k: round(v["advertised"] - v["reliability"], 4) for k, v in S.items()} == {"S1": 0.0, "S2": 0.0, "S3": 0.0, "S4": 0.09}


# ------------------------------------------------------------------------------------------------ experiments
def test_the_experiment_definitions_are_valid_and_cover_the_required_situations():
    by = {e["id"]: e for e in M.EXPERIMENTS}
    assert list(by) == ["A", "B", "C", "D", "E", "F", "G", "H", "I"] and all(e["expect"] and e["name"] for e in M.EXPERIMENTS)
    for e in M.EXPERIMENTS:
        net = M.network(e["network"])
        assert validate_disruptions([NodeSpec.from_dict(n) for n in net["nodes"]], [Disruption.from_dict(d) for d in e["disruptions"]]) == []
        assert all(d["start"] + d["duration"] <= M.HORIZON - 30 for d in e["disruptions"]), e["id"]      # >= 30 days after every failure to observe recovery
    assert not by["A"]["disruptions"] and not by["G"]["disruptions"] and by["I"]["network"] == "generous_control" and all(e["network"] is None for e in M.EXPERIMENTS if e["id"] != "I")
    assert by["G"]["extra"] == ["shared_advertised", "diversified_advertised", "cost_advertised"]
    assert by["B"]["disruptions"][0]["target"] == "S1" and by["C"]["disruptions"][0]["target"] == "S4"
    assert all(d["type"] == "capacity_loss" and d["magnitude"] == 0.5 for d in by["D"]["disruptions"]) and 0.5 * sum(v["capacity"] for v in M.SUPPLIERS.values()) < M.TOTAL
    e = by["E"]["disruptions"]                                                    # correlated: S1 and S4 overlap; S4 and S3 overlap
    assert [d["target"] for d in e] == ["S1", "S4", "S3"] and e[0]["start"] + e[0]["duration"] > e[1]["start"] and e[1]["start"] + e[1]["duration"] > e[2]["start"]
    assert {d["target"] for d in by["F"]["disruptions"]} == {"S1", "S4"} and sum(M.SUPPLIERS[s]["capacity"] for s in ("S2", "S3")) < 0.6 * M.TOTAL
    assert any(d["type"] == "demand_spike" for d in by["H"]["disruptions"])
    assert list(M.POLICIES) == ["shared", "single", "primary_backup", "diversified", "cost", "reliability", "risk_aware", "role"]
    for name, pol in {**M.POLICIES, **M.EXTRA_POLICIES}.items():
        assert validate_policy({"engine": "agent", **pol}, {n.key for n in NODES}) == [], name


def test_capacity_loss_limits_what_every_supplier_ships():
    d = next(e for e in M.EXPERIMENTS if e["id"] == "D")
    res = run("agent", d["disruptions"], 7000, horizon=80)
    for k, v in M.SUPPLIERS.items():
        sent = sum(e["qty"] for e in res["events"] if e["type"] == "SHIPMENT_SENT" and e["node"] == k and M.START <= e["day"] < M.START + 40)
        assert sent <= int(v["capacity"] * 0.5) * 40, (k, sent)


# ------------------------------------------------------------------------------------------------ determinism, paired seeds, ledger
@pytest.mark.parametrize("engine", ["legacy", "agent"])
def test_runs_are_deterministic_and_conserve_units_in_every_experiment(engine):
    for e in M.EXPERIMENTS:
        net = M.network(e["network"])
        a, b = run(engine, e["disruptions"], 7001, net=net, horizon=70), run(engine, e["disruptions"], 7001, net=net, horizon=70)
        assert a["metrics"] == b["metrics"], (engine, e["id"])
        c = a["metrics"]["conservation"]
        assert c["initial_stock"] + c["supplied"] == c["served"] + c["final_stock"] + c["in_transit"] + c["conversion_difference"], (engine, e["id"])


def test_order_flow_ledger_reconciles_in_every_experiment_and_policy():
    for e in M.EXPERIMENTS:
        net = M.network(e["network"])
        for name in ("shared", "diversified", "cost"):
            f = run("agent", e["disruptions"], 7002, M.POLICIES[name], net=net, horizon=70)["metrics"]["sourcing"]["flows"]
            assert f["reconciled"] is True and f["errors"] == [], (e["id"], name, f["errors"])
            assert f["totals"]["received"] <= f["totals"]["accepted"] <= f["totals"]["ordered"]


def test_demand_is_identical_across_policies_and_supplier_disruptions_for_the_same_seed():
    seed = 7003
    base = {n: [t["demand"] for t in run("agent", [], seed, M.POLICIES[n], horizon=60)["timeseries"]] for n in ("shared", "single", "diversified", "cost")}
    assert all(v == base["shared"] for v in base.values())
    for e in M.EXPERIMENTS:
        if e["id"] == "H" or e["network"]:
            continue
        assert [t["demand"] for t in run("agent", e["disruptions"], seed, horizon=60)["timeseries"]] == base["shared"][:60], e["id"]
    assert [t["demand"] for t in run("legacy", [], seed, horizon=60)["timeseries"]] != base["shared"]          # engines do NOT share streams


def test_seed_sets_are_independent_of_every_earlier_set():
    assert len(set(M.DEVELOPMENT_SEEDS)) == len(set(M.VALIDATION_SEEDS)) == 30 and M.DEVELOPMENT_SEEDS[0] == 7000 and M.VALIDATION_SEEDS[0] == 8000
    taken = set(B.SEEDS) | set(range(2000, 2030)) | set(M10.DEVELOPMENT_SEEDS) | set(M10.VALIDATION_SEEDS) | set(M11.DEVELOPMENT_SEEDS) | set(M11.VALIDATION_SEEDS)
    assert set(M.DEVELOPMENT_SEEDS).isdisjoint(M.VALIDATION_SEEDS) and taken.isdisjoint(M.DEVELOPMENT_SEEDS) and taken.isdisjoint(M.VALIDATION_SEEDS)


def test_the_runner_corrects_for_multiple_comparisons_and_reports_the_ledger_shares():
    out = X.run("development", trials=3, only=["A", "G"], policies=["diversified", "single"], legacy=False, phases=0, bm=M)
    assert out["benchmark"]["definition_hash"] == M.definition_hash() and out["seeds"] == M.DEVELOPMENT_SEEDS[:3]
    mc = out["multiple_comparisons"]
    assert mc["method"].startswith("Holm") and mc["tests"] >= 4 and 0 <= mc["significant"] <= mc["tests"]
    a = out["experiments"]["A"]["policies"]["diversified"]
    assert abs(sum(a["ordered_shares"].values()) - 1) < 1e-3 and "max_supplier_share" in a["per_trial"]
    for d in out["experiments"]["A"]["policies"].values():
        for k in X.PRIMARY:
            if "paired_vs_shared" in d:
                pv = d["paired_vs_shared"][k]
                assert pv["holm_p"] is None or pv["holm_p"] >= pv["p"]


# ------------------------------------------------------------------------------------------------ committed results and the no-ceiling acceptance
def _load(name, require=()):
    return frozen_json(name, require)                     # never skips: a missing, empty, malformed or incomplete frozen file is an explicit failure (conftest.frozen_json)


RESULTS = [("development", "ms_benchmark_development_v1.2.0.json", M.DEVELOPMENT_SEEDS), ("validation", "ms_benchmark_validation_v1.2.0.json", M.VALIDATION_SEEDS)]
FAMILY = ["diversified", "risk_aware", "role"]


@pytest.mark.parametrize("split,name,seeds", RESULTS)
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
        assert set(e["policies"]) == set(M.POLICIES) | set(exp["extra"]) | ({"legacy"} if e["network"] is None else set()), eid
        for pname, d in e["policies"].items():
            assert d["completed"] == 30 and d["failed"] == 0 and d["cancelled"] == 0 and d["status"] == "completed", (eid, pname)
            assert all(len(v) == 30 for v in d["per_trial"].values())
            if "paired_vs_shared" in d:
                sh, mine = e["policies"]["shared"]["per_trial"]["operating_profit"], d["per_trial"]["operating_profit"]
                pv = d["paired_vs_shared"]["operating_profit"]
                assert abs(pv["diff"]["mean"] - sum(b - a for a, b in zip(sh, mine)) / 30) < 1e-6
                assert pv["holm_p"] >= pv["p"] and pv["significant"] == (pv["holm_p"] < mc["alpha"])
                n_sig += sum(1 for k in X.PRIMARY if d["paired_vs_shared"][k]["significant"])
    assert n_sig == mc["significant"]


@pytest.mark.parametrize("split,name,seeds", RESULTS)
def test_there_is_no_fill_rate_ceiling_in_the_disrupted_experiments(split, name, seeds):
    """Acceptance conditions (fixed before the validation run): in every disrupted experiment (B, C, D, E, F, H) no policy's mean fill reaches 99.5 %, fewer than half of the
    trials of any policy are at (or above) 99.95 %, and the diversified-family policies are distinguishable from each other. The healthy baseline A, G and the generous control I
    are NOT subject to this condition: a healthy, unstressed network may serve everything."""
    r = _load(name, ("experiments",))
    for eid in DISRUPTED:
        pol = r["experiments"][eid]["policies"]
        for p, d in pol.items():
            if p == "legacy":
                continue
            f = d["per_trial"]["fill_rate"]
            assert sum(f) / 30 < 0.995, (eid, p, sum(f) / 30)
            assert sum(1 for x in f if x >= 0.9995) < 15, (eid, p)
        fam = [pol[p]["per_trial"]["fill_rate"] for p in FAMILY]
        assert len({tuple(round(x, 6) for x in v) for v in fam}) == 3, eid       # not identical trial by trial
        means = sorted(sum(v) / 30 for v in fam)
        assert means[-1] - means[0] > 0.001, eid                                  # and their means differ


@pytest.mark.parametrize("split,name,seeds", RESULTS)
def test_no_policy_is_universally_superior(split, name, seeds):
    """Reading rule for the trade-off claim: there is at least one experiment in which a policy other than diversified/risk_aware/role has the highest mean profit,
    or in which the diversified family has no Holm-supported profit gain over the shared default."""
    r = _load(name, ("experiments",))
    wins, loses_somewhere = {}, False
    for eid, e in r["experiments"].items():
        profit = {p: sum(d["per_trial"]["operating_profit"]) / 30 for p, d in e["policies"].items() if p != "legacy"}
        best = max(profit, key=profit.get)
        wins[best] = wins.get(best, 0) + 1
        loses_somewhere = loses_somewhere or best not in FAMILY
    assert loses_somewhere, wins


def test_validation_results_were_not_produced_from_development_seeds_and_drafts_are_kept():
    assert set(_load("ms_benchmark_validation_v1.2.0.json", ("seeds",))["seeds"]).isdisjoint(M.DEVELOPMENT_SEEDS)
    # OPTIONAL by design: superseded v1.2.0 drafts need not exist (none does today); a draft that does exist must carry a different definition hash
    for f in DOCS.glob("ms_benchmark_development_v1.2.0-draft*.json"):
        assert _load(f.name, ("benchmark",))["benchmark"]["definition_hash"] != M.definition_hash()
