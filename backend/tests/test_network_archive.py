"""Deleting a network never deletes history: networks with runs are archived (read-only), those without are removed."""
import json

from conftest import network_body
from supplymind.orm import DecisionRow, EventRow, Network, Run, Scenario
from test_run_snapshots import AGENT, OUT, everything, run, setup_net


def counts(Session):
    with Session() as db:
        return tuple(db.query(m).count() for m in (Network, Scenario, Run, EventRow, DecisionRow))


def archived_with_history(c, policy=AGENT):
    n = setup_net(c)
    sc, r = run(c, n["id"], policy)
    return n, sc, r


# ------------------------------------------------------------------ networks without history
def test_network_without_runs_is_deleted_normally(env):
    c, Session = env
    n = setup_net(c)
    assert c.delete(f"/api/networks/{n['id']}").status_code == 204
    assert c.get(f"/api/networks/{n['id']}").status_code == 404
    assert counts(Session) == (0, 0, 0, 0, 0)


def test_network_with_only_unrun_scenarios_is_deleted_with_them(env):
    c, Session = env
    n = setup_net(c)
    assert c.post("/api/scenarios", json={"network_id": n["id"], "name": "never run", "horizon": 30, "seed": 1}).status_code == 201
    assert c.delete(f"/api/networks/{n['id']}").status_code == 204
    assert counts(Session) == (0, 0, 0, 0, 0)


def test_deleting_an_unknown_network_is_404(env):
    assert env[0].delete("/api/networks/999").status_code == 404


# ------------------------------------------------------------------ networks with history
def test_network_with_runs_is_archived_not_deleted(env):
    c, Session = env
    n, sc, r = archived_with_history(c)
    before = counts(Session)
    res = c.delete(f"/api/networks/{n['id']}")
    assert res.status_code == 200
    body = res.json()
    assert body["archived"] is True and body["archived_at"] and body["id"] == n["id"] and body["run_count"] == 1
    assert counts(Session) == before
    got = c.get(f"/api/networks/{n['id']}").json()
    assert got["archived"] is True and got["name"] == n["name"]


def test_archiving_is_idempotent_and_keeps_the_first_timestamp(env):
    c, _ = env
    n, _, _ = archived_with_history(c)
    first = c.delete(f"/api/networks/{n['id']}").json()
    second = c.delete(f"/api/networks/{n['id']}")
    assert second.status_code == 200 and second.json()["archived_at"] == first["archived_at"]


def test_new_networks_report_not_archived(env):
    n = setup_net(env[0])
    assert n["archived"] is False and n["archived_at"] is None


def test_archived_network_cannot_be_edited(env):
    c, _ = env
    n, _, _ = archived_with_history(c)
    c.delete(f"/api/networks/{n['id']}")
    before = c.get(f"/api/networks/{n['id']}").json()
    r = c.put(f"/api/networks/{n['id']}", json=network_body("renamed"))
    assert r.status_code == 409 and "archived" in json.dumps(r.json())
    assert c.get(f"/api/networks/{n['id']}").json() == before


def test_archived_network_rejects_new_scenarios_and_new_runs(env):
    c, Session = env
    n, sc, r = archived_with_history(c)
    c.delete(f"/api/networks/{n['id']}")
    before = counts(Session)
    new = c.post("/api/scenarios", json={"network_id": n["id"], "name": "x", "horizon": 30, "seed": 1})
    assert new.status_code == 409
    rerun = c.post(f"/api/scenarios/{sc['id']}/run")
    assert rerun.status_code == 409 and "archived" in json.dumps(rerun.json())
    assert counts(Session) == before


def test_archived_edit_guard_applies_even_to_invalid_bodies(env):
    c, _ = env
    n, _, _ = archived_with_history(c)
    c.delete(f"/api/networks/{n['id']}")
    assert c.put(f"/api/networks/{n['id']}", json={"name": "x", "nodes": [], "lanes": []}).status_code == 409


# ------------------------------------------------------------------ listing and history access
def test_list_hides_archived_by_default_and_filters_on_request(env):
    c, _ = env
    n, _, _ = archived_with_history(c)
    keep = setup_net(c)
    c.delete(f"/api/networks/{n['id']}")

    def ids(q):
        return [x["id"] for x in c.get("/api/networks", params=q).json()]

    assert ids({}) == [keep["id"]]
    assert ids({"status": "active"}) == [keep["id"]]
    assert ids({"status": "archived"}) == [n["id"]]
    assert sorted(ids({"status": "all"})) == sorted([keep["id"], n["id"]])
    assert c.get("/api/networks", params={"status": "bogus"}).status_code == 422


def test_archived_network_history_is_listed_by_network_id(env):
    c, _ = env
    n, _, r1 = archived_with_history(c)
    _, r2 = run(c, n["id"], {}, name="legacy")
    other = setup_net(c)
    _, r3 = run(c, other["id"])
    c.delete(f"/api/networks/{n['id']}")
    mine = [x["id"] for x in c.get("/api/runs", params={"network_id": n["id"]}).json()]
    assert sorted(mine) == sorted([r1["id"], r2["id"]])
    assert [x["id"] for x in c.get("/api/runs", params={"network_id": other["id"]}).json()] == [r3["id"]]
    assert len(c.get("/api/scenarios", params={"network_id": n["id"]}).json()) == 2


def test_everything_about_a_run_is_unchanged_by_archiving(env):
    c, _ = env
    n, _, r = archived_with_history(c)
    before = everything(c, r["id"])
    series = c.get(f"/api/runs/{r['id']}").json()["timeseries"]
    c.delete(f"/api/networks/{n['id']}")
    assert everything(c, r["id"]) == before
    assert c.get(f"/api/runs/{r['id']}").json()["timeseries"] == series
    assert c.get(f"/api/runs/{r['id']}").json()["network"]["name"] == n["name"]


def test_decision_traces_stay_filterable_after_archiving(env):
    c, _ = env
    n, _, r = archived_with_history(c)
    params = {"agent": "R1", "kind": "order", "limit": 50}
    before = c.get(f"/api/runs/{r['id']}/decisions", params=params).json()
    c.delete(f"/api/networks/{n['id']}")
    after = c.get(f"/api/runs/{r['id']}/decisions", params=params).json()
    assert before["total"] > 0 and after == before
    assert c.get(f"/api/runs/{r['id']}/events", params={"type": "ORDER_PLACED"}).json()


# ------------------------------------------------------------------ comparisons
def test_comparisons_work_identically_after_archiving(env):
    c, _ = env
    n = setup_net(c)
    _, a = run(c, n["id"], AGENT, dis=[])
    _, b = run(c, n["id"], AGENT, dis=OUT)
    before = c.post("/api/compare", json={"run_ids": [a["id"], b["id"]]})
    c.delete(f"/api/networks/{n['id']}")
    after = c.post("/api/compare", json={"run_ids": [a["id"], b["id"]]})
    assert before.status_code == after.status_code == 200 and after.json() == before.json()


def test_comparison_uses_snapshots_not_the_current_scenario_rows(env):
    c, Session = env
    n = setup_net(c)
    _, a = run(c, n["id"], AGENT, dis=[], name="calm")
    sb, b = run(c, n["id"], AGENT, dis=OUT, name="outage")
    before = c.post("/api/compare", json={"run_ids": [a["id"], b["id"]]}).json()
    c.delete(f"/api/networks/{n['id']}")
    with Session() as db:                                     # tamper with the live rows: history must not follow
        s = db.get(Scenario, sb["id"])
        s.name, s.horizon, s.seed, s.disruptions, s.policy = "tampered", 999, 12345, [], {}
        db.commit()
    after = c.post("/api/compare", json={"run_ids": [a["id"], b["id"]]})
    assert after.status_code == 200 and after.json() == before
    assert [r["scenario"] for r in after.json()["rows"]] == ["calm", "outage"]


def test_comparison_across_two_archived_networks_is_still_refused(env):
    c, _ = env
    n1, _, r1 = archived_with_history(c)
    n2, _, r2 = archived_with_history(c)
    c.delete(f"/api/networks/{n1['id']}")
    c.delete(f"/api/networks/{n2['id']}")
    assert c.post("/api/compare", json={"run_ids": [r1["id"], r2["id"]]}).status_code == 422


# ------------------------------------------------------------------ no way to destroy history
def test_there_is_no_route_that_removes_a_network_with_runs(env):
    c, Session = env
    n, sc, r = archived_with_history(c)
    before = counts(Session)
    for _ in range(3):
        assert c.delete(f"/api/networks/{n['id']}").status_code == 200
    assert c.delete(f"/api/runs/{r['id']}").status_code in (404, 405)
    assert c.delete(f"/api/scenarios/{sc['id']}").status_code in (404, 405)
    assert c.delete(f"/api/networks/{n['id']}", params={"force": "true", "permanent": "true"}).status_code == 200
    assert counts(Session) == before


# ------------------------------------------------------------------ run lists carry the scenario as it ran
def test_run_list_and_detail_expose_the_snapshot_scenario_not_the_live_row(env):
    c, Session = env
    n = setup_net(c)
    sc, r = run(c, n["id"], AGENT, dis=OUT, name="as run")
    c.delete(f"/api/networks/{n['id']}")
    with Session() as db:
        s = db.get(Scenario, sc["id"])
        s.name, s.seed, s.disruptions = "tampered", 999, []
        db.commit()
    (listed,) = c.get("/api/runs", params={"network_id": n["id"]}).json()
    assert listed["scenario"]["name"] == "as run" and listed["scenario"]["seed"] == 3
    assert listed["scenario"]["disruptions"][0]["target"] == "S1" and listed["scenario"]["policy"] == AGENT
    detail = c.get(f"/api/runs/{r['id']}").json()
    assert detail["scenario"] == listed["scenario"] == detail["network"]["scenario"]
