"""Simulation history is immutable: every run keeps the exact network/configuration it executed with, and later edits
to the network never change run results, comparisons, metrics or decision traces."""
import copy
import json
import random

import pytest

from conftest import network_body, template_dicts
from supplymind.engine import AgentSimulation, LaneSpec, NodeSpec, Simulation
from supplymind.orm import Run
from supplymind.snapshots import normalized_lanes, normalized_nodes, topology_hash

OUT = [{"type": "supplier_outage", "start": 10, "duration": 12, "target": "S1"}]
AGENT = {"engine": "agent"}
LEGACY = {"engine": "legacy"}            # explicit: a scenario without an engine now runs the agent engine


def setup_net(c, **kw):
    def place(ns):
        for i, n in enumerate(ns):
            n["x"], n["y"] = 100.0 * i, 50.0 * i
    r = c.post("/api/networks", json=network_body("Original", mod_nodes=place, **kw))
    assert r.status_code == 201, r.text
    return r.json()


def run(c, nid, policy=None, horizon=40, seed=3, dis=None, name="s"):
    sc = c.post("/api/scenarios", json={"network_id": nid, "name": name, "horizon": horizon, "seed": seed,
                                        "disruptions": dis if dis is not None else OUT, "policy": policy or {}})
    assert sc.status_code == 201, sc.text
    r = c.post(f"/api/scenarios/{sc.json()['id']}/run")
    assert r.status_code == 201, r.text
    return sc.json(), r.json()


def everything(c, rid):
    """Every stored output of a run, as plain JSON, for exact before/after comparison."""
    events = c.get(f"/api/runs/{rid}/events", params={"limit": 5000}).json()
    kinds = c.get(f"/api/runs/{rid}/decisions", params={"limit": 1}).json()
    agents = {a: c.get(f"/api/runs/{rid}/decisions", params={"agent": a, "limit": 2000}).json()
              for a in ("S1", "M1", "W1", "D1", "R1", "LOGISTICS")}
    return json.dumps({"run": c.get(f"/api/runs/{rid}").json(), "events": events, "decisions": agents, "all_kinds": kinds["kinds"]},
                      sort_keys=True)


def put(c, nid, mod_nodes=None, mod_lanes=None, name="Edited"):
    r = c.put(f"/api/networks/{nid}", json=network_body(name, mod_nodes, mod_lanes))
    assert r.status_code == 200, r.text
    return r.json()


# ------------------------------------------------------------------ what a snapshot contains
@pytest.mark.parametrize("policy", [LEGACY, AGENT])
def test_every_run_stores_a_complete_normalised_snapshot(env, policy):
    c, _ = env
    n = setup_net(c)
    sc, r = run(c, n["id"], policy)
    snap = c.get(f"/api/runs/{r['id']}").json()["network"]
    assert snap["version"] == 1 and snap["network_id"] == n["id"] and snap["name"] == "Original"
    assert snap["reconstructed"] is False and len(snap["hash"]) == 32
    assert [x["key"] for x in snap["nodes"]] == [x["key"] for x in n["nodes"]]
    assert all(set(x) == set(NodeSpec("k", "n", "supplier").to_dict()) for x in snap["nodes"])     # sparse template nodes get every field
    assert next(x for x in snap["nodes"] if x["key"] == "W1")["storage_capacity"] == 1200
    assert snap["lanes"] == normalized_lanes(n["lanes"])
    # the snapshot carries the scenario exactly as it was stored (disruptions with their defaults filled in)
    assert snap["scenario"] == {"id": sc["id"], "name": "s", "horizon": 40, "seed": 3, "disruptions": sc["disruptions"], "policy": policy}
    assert snap["scenario"]["disruptions"][0] == {**OUT[0], "magnitude": 1.0, "ramp": 0}


def test_snapshot_excludes_canvas_layout(env):
    c, _ = env
    n = setup_net(c)
    assert all("x" in node for node in n["nodes"])
    _, r = run(c, n["id"])
    snap = c.get(f"/api/runs/{r['id']}").json()["network"]
    assert all("x" not in node and "y" not in node for node in snap["nodes"])


def test_run_list_exposes_only_the_hash_not_the_snapshot(env):
    c, _ = env
    n = setup_net(c)
    _, r = run(c, n["id"])
    (item,) = c.get("/api/runs").json()
    assert item["network_hash"] == r["network_hash"] and "network" not in item and "timeseries" not in item


def test_snapshot_is_written_by_the_run_not_computed_on_read(env):
    c, Session = env
    n = setup_net(c)
    _, r = run(c, n["id"])
    with Session() as db:
        stored = db.get(Run, r["id"]).network_snapshot
    assert stored["hash"] == r["network_hash"] and stored["nodes"] and stored["lanes"]


# ------------------------------------------------------------------ immutability
def heavy_edit(c, nid):
    """Rename nodes, change parameters, delete a retailer with its lane, move everything, change the network name."""
    def mod_nodes(ns):
        ns[:] = [n for n in ns if n["key"] != "R4"]
        for n in ns:
            n["name"] = "Renamed " + n["key"]
            n["x"], n["y"] = 7.0, 9.0
        next(n for n in ns if n["key"] == "S1")["capacity"] = 10
        next(n for n in ns if n["key"] == "S1")["reliability"] = 0.2
        next(n for n in ns if n["key"] == "W1")["storage_capacity"] = 700
        next(n for n in ns if n["key"] == "R1")["demand_mean"] = 40
        ns.append({"key": "S9", "name": "Brand new", "type": "supplier", "capacity": 50})
    def mod_lanes(ls):
        ls[:] = [l for l in ls if l["target"] != "R4"]
        for l in ls:
            l["lead_time"] += 1
        ls.append({"source": "S9", "target": "M1", "lead_time": 2})
    return put(c, nid, mod_nodes, mod_lanes, name="Completely different")


@pytest.mark.parametrize("policy", [LEGACY, AGENT])
def test_editing_the_network_never_changes_a_saved_run_in_any_way(env, policy):
    c, _ = env
    n = setup_net(c)
    _, r = run(c, n["id"], policy)
    before = everything(c, r["id"])
    heavy_edit(c, n["id"])
    assert c.get(f"/api/networks/{n['id']}").json()["name"] == "Completely different"       # the edit really happened
    assert everything(c, r["id"]) == before


def test_editing_leaves_decision_traces_selectable_for_agents_that_no_longer_exist(env):
    c, _ = env
    n = setup_net(c)
    _, r = run(c, n["id"], AGENT)
    r4_before = c.get(f"/api/runs/{r['id']}/decisions", params={"agent": "R4", "limit": 2000}).json()
    assert r4_before["total"] > 0
    heavy_edit(c, n["id"])                                                         # R4 is gone from the network
    assert c.get(f"/api/runs/{r['id']}/decisions", params={"agent": "R4", "limit": 2000}).json() == r4_before
    assert "R4" in [x["key"] for x in c.get(f"/api/runs/{r['id']}").json()["network"]["nodes"]]


def test_comparisons_of_existing_runs_are_unchanged_by_later_edits(env):
    c, _ = env
    n = setup_net(c)
    _, a = run(c, n["id"], AGENT, dis=[], name="base")
    _, b = run(c, n["id"], AGENT, dis=OUT, name="outage")
    before = c.post("/api/compare", json={"run_ids": [a["id"], b["id"]]}).json()
    heavy_edit(c, n["id"])
    assert c.post("/api/compare", json={"run_ids": [a["id"], b["id"]]}).json() == before


def test_a_run_on_the_edited_network_has_its_own_snapshot_and_cannot_be_compared_with_the_old_one(env):
    c, _ = env
    n = setup_net(c)
    _, old = run(c, n["id"], AGENT, dis=[])
    heavy_edit(c, n["id"])
    _, new = run(c, n["id"], AGENT, dis=[])
    assert new["network_hash"] != old["network_hash"]
    assert c.get(f"/api/runs/{new['id']}").json()["network"]["name"] == "Completely different"
    assert c.get(f"/api/runs/{old['id']}").json()["network"]["name"] == "Original"
    r = c.post("/api/compare", json={"run_ids": [old["id"], new["id"]]})
    assert r.status_code == 422 and "different network topologies" in r.json()["detail"]["errors"][0]
    _, new2 = run(c, n["id"], AGENT, dis=OUT)
    assert c.post("/api/compare", json={"run_ids": [new["id"], new2["id"]]}).status_code == 200


def test_rerunning_a_scenario_after_an_edit_creates_a_new_run_and_keeps_the_old_one(env):
    c, _ = env
    n = setup_net(c)
    sc, old = run(c, n["id"], AGENT)
    before = everything(c, old["id"])
    heavy_edit(c, n["id"])
    again = c.post(f"/api/scenarios/{sc['id']}/run").json()
    assert again["id"] != old["id"] and again["network_hash"] != old["network_hash"]
    assert again["metrics"] != old["metrics"]                                     # different network, different outcome
    assert everything(c, old["id"]) == before


def test_layout_and_name_only_edits_do_not_change_the_topology_hash_so_runs_stay_comparable(env):
    c, _ = env
    n = setup_net(c)
    _, a = run(c, n["id"], AGENT, dis=[])
    def cosmetic(ns):
        for x in ns:
            x["name"] = "Pretty " + x["key"]
            x["x"], x["y"] = 1.0, 2.0
    put(c, n["id"], cosmetic, name="Cosmetic rename")
    _, b = run(c, n["id"], AGENT, dis=OUT)
    assert a["network_hash"] == b["network_hash"]
    assert c.post("/api/compare", json={"run_ids": [a["id"], b["id"]]}).status_code == 200


@pytest.mark.parametrize("label,mod_nodes,mod_lanes", [
    ("node parameter", lambda ns: next(n for n in ns if n["key"] == "S1").update(capacity=77), None),
    ("lane parameter", None, lambda ls: ls[0].update(lead_time=ls[0]["lead_time"] + 1)),
    ("remove a lane", None, lambda ls: ls.pop(3)),                                  # W1->D1 removed: D1 becomes a draft-only network
])
def test_simulation_relevant_edits_change_the_hash(env, label, mod_nodes, mod_lanes):
    c, _ = env
    n = setup_net(c)
    _, a = run(c, n["id"], dis=[])
    if label == "remove a lane":
        r = c.put(f"/api/networks/{n['id']}", json=network_body("x", mod_nodes, mod_lanes, allow_incomplete=True))
        assert r.status_code == 200 and r.json()["ready"] is False
        return                                                                       # not runnable: covered by the readiness tests
    put(c, n["id"], mod_nodes, mod_lanes)
    _, b = run(c, n["id"], dis=[])
    assert a["network_hash"] != b["network_hash"], label


def test_deleting_a_network_archives_it_and_never_removes_its_runs(env):
    c, _ = env
    n = setup_net(c)
    _, r = run(c, n["id"], AGENT)
    before = everything(c, r["id"])
    assert c.delete(f"/api/networks/{n['id']}").status_code == 200
    assert everything(c, r["id"]) == before


# ------------------------------------------------------------------ runs without a snapshot (pre-migration data)
def test_compare_warns_but_works_when_a_run_has_no_snapshot(env):
    c, Session = env
    n = setup_net(c)
    _, a = run(c, n["id"], dis=[])
    _, b = run(c, n["id"], dis=OUT)
    with Session() as db:
        db.get(Run, a["id"]).network_snapshot = None
        db.commit()
    res = c.post("/api/compare", json={"run_ids": [a["id"], b["id"]]})
    assert res.status_code == 200
    assert any("no stored network snapshot" in w for w in res.json()["warnings"])
    assert c.get(f"/api/runs/{a['id']}").json()["network"] is None


# ------------------------------------------------------------------ the hash itself
def test_hash_ignores_order_names_and_layout_but_not_parameters():
    nodes, lanes = template_dicts()
    base = topology_hash(normalized_nodes(nodes), normalized_lanes(lanes))
    shuffled_n, shuffled_l = copy.deepcopy(nodes), copy.deepcopy(lanes)
    random.Random(1).shuffle(shuffled_n)
    random.Random(2).shuffle(shuffled_l)
    assert topology_hash(normalized_nodes(shuffled_n), normalized_lanes(shuffled_l)) == base
    renamed = copy.deepcopy(nodes)
    for n in renamed:
        n["name"] = "zzz"
        n["x"], n["y"] = 5, 6
    assert topology_hash(normalized_nodes(renamed), normalized_lanes(lanes)) == base
    changed = copy.deepcopy(nodes)
    changed[0]["capacity"] += 1
    assert topology_hash(normalized_nodes(changed), normalized_lanes(lanes)) != base
    sparse_vs_full = [NodeSpec.from_dict(n).to_dict() for n in nodes]                # defaults applied or not: same topology
    assert topology_hash(sparse_vs_full, normalized_lanes(lanes)) == base


# ------------------------------------------------------------------ the engines themselves are untouched
@pytest.mark.parametrize("policy,cls", [(LEGACY, Simulation), (AGENT, AgentSimulation)])
def test_api_results_equal_a_direct_engine_run_so_snapshots_changed_nothing_about_simulation(env, policy, cls):
    c, _ = env
    n = setup_net(c)
    _, r = run(c, n["id"], policy, horizon=40, seed=3)
    nodes, lanes = template_dicts()
    from supplymind.engine import Disruption
    direct = cls([NodeSpec.from_dict(x) for x in nodes], [LaneSpec.from_dict(x) for x in lanes], 40, 3,
                 [Disruption.from_dict(d) for d in OUT], policy).run()
    assert r["metrics"]["fill_rate"] == direct["metrics"]["fill_rate"]
    assert r["metrics"]["costs"] == direct["metrics"]["costs"]
    assert r["timeseries"] == json.loads(json.dumps(direct["timeseries"]))


# ------------------------------------------------------------------ numbers: 10 and 10.0 are the same capacity
def test_integer_and_float_spellings_of_the_same_value_hash_identically():
    nodes, lanes = [dict(n) for n in normalized_nodes(template_dicts()[0])], normalized_lanes(template_dicts()[1])
    floaty = [{**n, "capacity": float(n["capacity"]), "unit_cost": float(n["unit_cost"])} for n in nodes]
    floaty_lanes = [{**l, "lead_time": float(l["lead_time"]), "capacity": float(l["capacity"])} for l in lanes]
    assert topology_hash(nodes, lanes) == topology_hash(floaty, floaty_lanes)
    changed = [{**n, "capacity": n["capacity"] + 0.5} if i == 0 else n for i, n in enumerate(nodes)]
    assert topology_hash(nodes, lanes) != topology_hash(changed, lanes)


def test_saving_a_network_through_the_api_without_real_changes_keeps_runs_comparable(env):
    """Regression (found by the canvas e2e): the API stores floats (pydantic) while templates use ints, so re-saving an
    unchanged network used to change the topology hash and make old and new runs incomparable."""
    c, _ = env
    n = c.post("/api/networks/from-template/four_tier").json()
    _, a = run(c, n["id"], AGENT, dis=[])
    nodes = [{**x, "x": i * 10, "y": 5} for i, x in enumerate(n["nodes"])]                  # also moved on the canvas
    lanes = [{"lead_time": 2, "unit_cost": 0.5, "capacity": 10000, **l} for l in n["lanes"]]
    assert c.put(f"/api/networks/{n['id']}", json={"name": n["name"], "nodes": nodes, "lanes": lanes}).status_code == 200
    _, b = run(c, n["id"], AGENT, dis=OUT)
    assert a["network_hash"] == b["network_hash"]
    assert c.post("/api/compare", json={"run_ids": [a["id"], b["id"]]}).status_code == 200


def test_runs_with_an_old_style_stored_hash_still_compare_with_new_runs(env):
    c, Session = env
    n = setup_net(c)
    _, a = run(c, n["id"], AGENT, dis=[])
    _, b = run(c, n["id"], AGENT, dis=OUT)
    with Session() as db:                                                                     # a snapshot written before canonicalisation
        r = db.get(Run, a["id"])
        snap = dict(r.network_snapshot)
        snap["hash"] = "0" * 32
        r.network_snapshot = snap
        db.commit()
    assert c.post("/api/compare", json={"run_ids": [a["id"], b["id"]]}).status_code == 200
