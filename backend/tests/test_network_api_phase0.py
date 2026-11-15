"""Network API: strict default, drafts, dry-run validation, readiness gating, layout, usage counts."""
import copy

import pytest

from conftest import network_body, template_dicts
from supplymind.orm import Network

OUT = [{"type": "supplier_outage", "start": 10, "duration": 10, "target": "S1"}]


def create(c, body, expect=201):
    r = c.post("/api/networks", json=body)
    assert r.status_code == expect, r.text
    return r.json()


def drop_into(key):
    return lambda ls: [ls.remove(l) for l in list(ls) if l["target"] == key]


def no_retailers(nodes, lanes):
    return [n for n in nodes if n["type"] != "retailer"], [l for l in lanes if not l["target"].startswith("R")]


# ------------------------------------------------------------------ strict default is unchanged
def test_strict_default_rejects_an_unsupplied_node_with_the_original_error_format(env):
    c, _ = env
    r = c.post("/api/networks", json=network_body(mod_lanes=drop_into("W1")))
    assert r.status_code == 422
    d = r.json()["detail"]
    assert d["errors"] == ["node 'W1' (warehouse) has no upstream lane"]           # same strings as before
    assert [i["code"] for i in d["issues"] if i["severity"] == "error"] == ["no_upstream"]   # plus structured issues


def test_strict_default_still_rejects_the_original_invalid_payload(env):
    c, _ = env
    assert c.post("/api/networks", json={"name": "bad", "nodes": [{"key": "R", "name": "R", "type": "retailer"}], "lanes": []}).status_code == 422


@pytest.mark.parametrize("verb", ["post", "put"])
def test_duplicate_lanes_are_rejected_on_create_and_update(env, verb):
    c, _ = env
    body = network_body(mod_lanes=lambda ls: ls.append(dict(ls[0])))
    if verb == "post":
        r = c.post("/api/networks", json=body)
    else:
        nid = create(c, network_body())["id"]
        r = c.put(f"/api/networks/{nid}", json=body)
    assert r.status_code == 422
    assert any("duplicate lane S1->M1" in e for e in r.json()["detail"]["errors"])
    assert any(i["code"] == "duplicate_lane" and i["lane"] == ["S1", "M1"] for i in r.json()["detail"]["issues"])


def test_networks_without_supplier_or_demand_can_still_be_saved_as_before(env):
    c, _ = env
    nodes, lanes = no_retailers(*template_dicts())
    n = create(c, {"name": "no demand", "nodes": nodes, "lanes": lanes})          # strict default, 201 as before
    assert n["ready"] is False and "no_demand" in [i["code"] for i in n["issues"]]


# ------------------------------------------------------------------ drafts (allow_incomplete)
def test_draft_with_an_unsupplied_node_can_be_saved_but_is_not_ready(env):
    c, _ = env
    n = create(c, network_body(mod_lanes=drop_into("W1"), allow_incomplete=True))
    assert n["ready"] is False
    assert [i["code"] for i in n["issues"] if i["severity"] == "error"] == ["no_upstream"]
    again = c.get(f"/api/networks/{n['id']}").json()
    assert again["ready"] is False and again["issues"] == n["issues"]


def test_structural_errors_block_saving_even_for_drafts(env):
    c, _ = env
    r = c.post("/api/networks", json=network_body(mod_lanes=lambda ls: ls.append(dict(ls[0])), allow_incomplete=True))
    assert r.status_code == 422
    r = c.post("/api/networks", json=network_body(mod_lanes=lambda ls: ls.append({"source": "D1", "target": "D2"}), allow_incomplete=True))
    assert r.status_code == 422


def test_a_draft_can_be_completed_with_put(env):
    c, _ = env
    n = create(c, network_body(mod_lanes=drop_into("W1"), allow_incomplete=True))
    fixed = c.put(f"/api/networks/{n['id']}", json=network_body())
    assert fixed.status_code == 200 and fixed.json()["ready"] is True


def test_drafts_and_incomplete_networks_can_never_be_simulated(env):
    c, _ = env
    draft = create(c, network_body(mod_lanes=drop_into("W1"), allow_incomplete=True))
    r = c.post("/api/scenarios", json={"network_id": draft["id"], "name": "x", "horizon": 20})
    assert r.status_code == 422
    assert "node 'W1' (warehouse) has no upstream lane" in r.json()["detail"]["errors"]


# ------------------------------------------------------------------ readiness: simulation always needs supply and demand
@pytest.mark.parametrize("label,shape", [
    ("no retailers", "retailers"),
    ("all demand zero", "zero"),
    ("no suppliers", "suppliers"),
])
def test_scenarios_on_networks_missing_supply_or_demand_are_refused(env, label, shape):
    c, _ = env
    nodes, lanes = template_dicts()
    if shape == "retailers":
        nodes, lanes = no_retailers(nodes, lanes)
    elif shape == "zero":
        for n in nodes:
            if n["type"] == "retailer":
                n["demand_mean"] = 0
    else:
        nodes = [n for n in nodes if n["type"] != "supplier"]
        lanes = [l for l in lanes if l["source"] not in ("S1", "S2")]
        # the manufacturer is now unsupplied: save it as a draft
    n = create(c, {"name": label, "nodes": nodes, "lanes": lanes, "allow_incomplete": True})
    r = c.post("/api/scenarios", json={"network_id": n["id"], "name": "x", "horizon": 20})
    assert r.status_code == 422, label
    assert r.json()["detail"]["errors"]


def test_running_an_existing_scenario_is_refused_after_its_network_becomes_unready(env):
    c, _ = env
    n = create(c, network_body())
    sid = c.post("/api/scenarios", json={"network_id": n["id"], "name": "s", "horizon": 20, "policy": {"engine": "agent"}}).json()["id"]
    assert c.post(f"/api/scenarios/{sid}/run").status_code == 201
    nodes, lanes = no_retailers(*template_dicts())
    c.put(f"/api/networks/{n['id']}", json={"name": "N", "nodes": nodes, "lanes": lanes})
    r = c.post(f"/api/scenarios/{sid}/run")
    assert r.status_code == 422 and any("positive demand" in e for e in r.json()["detail"]["errors"])


def test_a_ready_network_is_simulated_on_both_engines(env):
    c, _ = env
    n = create(c, network_body())
    for pol in ({}, {"engine": "agent"}):
        sid = c.post("/api/scenarios", json={"network_id": n["id"], "name": "s", "horizon": 30, "policy": pol}).json()["id"]
        r = c.post(f"/api/scenarios/{sid}/run")
        assert r.status_code == 201 and r.json()["metrics"]["total_demand"] > 0


# ------------------------------------------------------------------ dry-run validation endpoint
def test_dry_run_reports_a_clean_network_and_persists_nothing(env):
    c, _ = env
    r = c.post("/api/networks/validate", json=network_body())
    assert r.status_code == 200
    assert r.json() == {"issues": [], "ready": True, "can_save": True, "can_save_draft": True}
    assert c.get("/api/networks").json() == []


def test_dry_run_returns_located_issues_with_severity_and_stage(env):
    c, _ = env
    d = c.post("/api/networks/validate", json=network_body(mod_lanes=drop_into("W1"))).json()
    assert d["ready"] is False and d["can_save"] is False and d["can_save_draft"] is True
    (i,) = [x for x in d["issues"] if x["code"] == "no_upstream"]
    assert (i["severity"], i["stage"], i["node"]) == ("error", "completeness", "W1")


def test_dry_run_turns_invalid_field_values_into_located_issues_instead_of_a_request_error(env):
    c, _ = env
    def bad(ns):
        ns[0]["capacity"] = -5
        ns[1]["reliability"] = 3
        ns[2]["type"] = "teleporter"
    d = c.post("/api/networks/validate", json=network_body(mod_nodes=bad)).json()
    found = {(i["node"], i["field"]) for i in d["issues"] if i["code"] == "invalid_field"}
    assert {("S1", "capacity"), ("S2", "reliability"), ("M1", "type")} <= found
    assert all(i["severity"] == "error" and i["stage"] == "structure" for i in d["issues"] if i["code"] == "invalid_field")
    assert d["can_save"] is False and d["can_save_draft"] is False
    # nodes that failed to parse are not also reported as "unknown node" for every lane that touches them
    assert not [i for i in d["issues"] if i["code"] == "unknown_endpoint"]


def test_dry_run_handles_empty_and_malformed_payloads(env):
    c, _ = env
    d = c.post("/api/networks/validate", json={"nodes": [], "lanes": []}).json()
    assert sorted(i["code"] for i in d["issues"]) == ["no_demand", "no_supplier"]
    assert d["can_save"] is True and d["ready"] is False
    d = c.post("/api/networks/validate", json={"nodes": [{}], "lanes": [{"source": "A"}]}).json()
    assert any(i["code"] == "invalid_field" and i["field"] == "key" for i in d["issues"])
    assert any(i["code"] == "invalid_field" and i["lane"] is None for i in d["issues"])
    assert c.post("/api/networks/validate", json={"nodes": "nope"}).status_code == 422       # not even a list: request error


def test_dry_run_matches_what_saving_would_do(env):
    c, _ = env
    for mod in (None, drop_into("W1"), lambda ls: ls.append(dict(ls[0]))):
        body = network_body(mod_lanes=mod)
        dry = c.post("/api/networks/validate", json=body).json()
        saved = c.post("/api/networks", json=body).status_code
        assert (saved == 201) == dry["can_save"], mod


# ------------------------------------------------------------------ layout, usage counts, timestamps
def test_node_positions_round_trip_and_are_optional(env):
    c, _ = env
    def place(ns):
        ns[0].update(x=120.5, y=-40)
    n = create(c, network_body(mod_nodes=place))
    got = {x["key"]: x for x in c.get(f"/api/networks/{n['id']}").json()["nodes"]}
    assert (got["S1"]["x"], got["S1"]["y"]) == (120.5, -40) and got["S2"]["x"] is None
    assert c.post("/api/networks", json=network_body(mod_nodes=lambda ns: ns[0].update(x=10**9))).status_code == 422


def test_sample_networks_without_positions_keep_working(env):
    c, _ = env
    n = c.post("/api/networks/from-template/four_tier").json()
    assert all("x" not in node for node in n["nodes"])            # stored sparse, exactly as before
    assert n["ready"] is True and n["issues"] == []


def test_usage_counts_in_get_and_list(env):
    c, _ = env
    a = create(c, network_body("A"))
    b = create(c, network_body("B"))
    assert (a["scenario_count"], a["run_count"]) == (0, 0)
    sid = c.post("/api/scenarios", json={"network_id": a["id"], "name": "s", "horizon": 20}).json()["id"]
    c.post(f"/api/scenarios/{sid}/run")
    c.post(f"/api/scenarios/{sid}/run")
    c.post("/api/scenarios", json={"network_id": a["id"], "name": "t", "horizon": 20})
    got = c.get(f"/api/networks/{a['id']}").json()
    assert (got["scenario_count"], got["run_count"]) == (2, 2)
    listed = {n["id"]: n for n in c.get("/api/networks").json()}
    assert (listed[a["id"]]["scenario_count"], listed[a["id"]]["run_count"]) == (2, 2)
    assert (listed[b["id"]]["scenario_count"], listed[b["id"]]["run_count"]) == (0, 0)


def test_updated_at_is_set_by_put_and_falls_back_to_created_at(env):
    c, _ = env
    n = create(c, network_body())
    assert n["updated_at"] == n["created_at"]
    after = c.put(f"/api/networks/{n['id']}", json=network_body("renamed")).json()
    assert after["updated_at"] > after["created_at"] and after["name"] == "renamed"


def test_unready_stored_networks_report_their_problems_on_get(env):
    c, Session = env
    nodes, lanes = template_dicts()
    lanes.append(copy.deepcopy(lanes[0]))                          # a duplicate lane stored by an older version / direct DB write
    with Session() as db:
        db.add(Network(name="legacy dup", description="", nodes=nodes, lanes=lanes))
        db.commit()
        nid = db.query(Network).one().id
    got = c.get(f"/api/networks/{nid}").json()
    assert got["ready"] is False and any(i["code"] == "duplicate_lane" for i in got["issues"])
    assert c.post("/api/scenarios", json={"network_id": nid, "name": "x"}).status_code == 422
