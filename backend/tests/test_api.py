import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from supplymind import db as dbmod
from supplymind.main import app


@pytest.fixture()
def client():
    eng = dbmod.make_engine("sqlite:///:memory:")
    dbmod.Base.metadata.create_all(eng)
    Session = sessionmaker(bind=eng, expire_on_commit=False)

    def override():
        s = Session()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[dbmod.get_db] = override
    yield TestClient(app)
    app.dependency_overrides.clear()


def setup_net(c):
    return c.post("/api/networks/from-template/four_tier").json()


def test_health_and_templates(client):
    assert client.get("/api/health").json() == {"status": "ok"}
    assert client.get("/api/templates").json()[0]["id"] == "four_tier"


def test_network_crud(client):
    n = setup_net(client)
    assert len(n["nodes"]) == 10
    assert client.get(f"/api/networks/{n['id']}").status_code == 200
    body = {"name": "renamed", "description": "", "nodes": n["nodes"], "lanes": n["lanes"]}
    assert client.put(f"/api/networks/{n['id']}", json=body).json()["name"] == "renamed"
    assert client.delete(f"/api/networks/{n['id']}").status_code == 204
    assert client.get(f"/api/networks/{n['id']}").status_code == 404


def test_invalid_network_rejected(client):
    body = {"name": "bad", "nodes": [{"key": "R", "name": "R", "type": "retailer"}], "lanes": []}
    assert client.post("/api/networks", json=body).status_code == 422


def test_run_persists_metrics_and_events(client):
    n = setup_net(client)
    s = client.post("/api/scenarios", json={
        "network_id": n["id"], "name": "outage", "horizon": 90, "seed": 3,
        "disruptions": [{"type": "supplier_outage", "start": 20, "duration": 30, "target": "S1"}]}).json()
    r = client.post(f"/api/scenarios/{s['id']}/run").json()
    assert r["metrics"]["fill_rate"] > 0 and len(r["timeseries"]) == 90
    assert client.get(f"/api/runs/{r['id']}").json()["metrics"] == r["metrics"]
    ev = client.get(f"/api/runs/{r['id']}/events", params={"type": "SUPPLIER_SWITCH"}).json()
    assert ev and ev[0]["target"] == "S2"
    assert client.get(f"/api/runs/{r['id']}/events", params={"node": "S1", "limit": 5}).json()


def test_bad_disruption_target(client):
    n = setup_net(client)
    r = client.post("/api/scenarios", json={
        "network_id": n["id"], "name": "x",
        "disruptions": [{"type": "supplier_outage", "start": 1, "duration": 2, "target": "NOPE"}]})
    assert r.status_code == 422


def test_compare(client):
    n = setup_net(client)
    ids = []
    cases = [("base", [], {"engine": "legacy"}),                 # explicit: since 2026-11-16 the default engine is the agent engine
             ("blind", [{"type": "supplier_outage", "start": 20, "duration": 40, "target": "S1"}],
              {"engine": "legacy", "rerouting": False})]
    for name, dis, pol in cases:
        s = client.post("/api/scenarios", json={"network_id": n["id"], "name": name, "horizon": 120, "seed": 1,
                                                "disruptions": dis, "policy": pol}).json()
        ids.append(client.post(f"/api/scenarios/{s['id']}/run").json()["id"])
    body = client.post("/api/compare", json={"run_ids": ids}).json()
    cmp = body["rows"]
    assert body["warnings"] == []
    assert cmp[1]["delta_vs_first"]["fill_rate"] < 0
    assert cmp[0]["delta_vs_first"]["fill_rate"] == 0
    assert "operating_cost" in cmp[0]["metrics"]


def session_override(Session):
    def override():
        s = Session()
        try:
            yield s
        finally:
            s.close()
    return override


def make_scenario(c, nid, name="s", horizon=60, seed=1, dis=None, policy=None):
    r = c.post("/api/scenarios", json={"network_id": nid, "name": name, "horizon": horizon, "seed": seed,
                                       "disruptions": dis or [], "policy": policy or {}})
    assert r.status_code == 201, r.text
    return r.json()


def test_outage_without_target_accepted_but_wrong_target_type_rejected(client):
    n = setup_net(client)
    ok = client.post("/api/scenarios", json={"network_id": n["id"], "name": "all", "disruptions": [
        {"type": "supplier_outage", "start": 5, "duration": 5, "target": None}]})
    assert ok.status_code == 201
    for bad in ({"type": "supplier_outage", "start": 5, "duration": 5, "target": "R1"},
                {"type": "demand_spike", "start": 5, "duration": 5, "target": "S1", "magnitude": 2},
                {"type": "capacity_loss", "start": 5, "duration": 5, "target": "W1", "magnitude": 3}):
        r = client.post("/api/scenarios", json={"network_id": n["id"], "name": "bad", "disruptions": [bad]})
        assert r.status_code == 422 and r.json()["detail"]["errors"], bad


def test_compare_requires_consistent_conditions(client):
    n = setup_net(client)
    a = client.post(f"/api/scenarios/{make_scenario(client, n['id'], horizon=60)['id']}/run").json()["id"]
    b = client.post(f"/api/scenarios/{make_scenario(client, n['id'], horizon=90)['id']}/run").json()["id"]
    assert client.post("/api/compare", json={"run_ids": [a, b]}).status_code == 422
    c = client.post(f"/api/scenarios/{make_scenario(client, n['id'], horizon=60, seed=2)['id']}/run").json()["id"]
    res = client.post("/api/compare", json={"run_ids": [a, c]}).json()
    assert res["warnings"] and "seed" in res["warnings"][0]
    other = setup_net(client)
    d = client.post(f"/api/scenarios/{make_scenario(client, other['id'], horizon=60)['id']}/run").json()["id"]
    assert client.post("/api/compare", json={"run_ids": [a, d]}).status_code == 422


def test_same_scenario_run_twice_is_identical_and_events_match_metrics(client):
    n = setup_net(client)
    s = make_scenario(client, n["id"], horizon=60, seed=5,
                      dis=[{"type": "supplier_outage", "start": 10, "duration": 20, "target": "S1"}])
    r1 = client.post(f"/api/scenarios/{s['id']}/run").json()
    r2 = client.post(f"/api/scenarios/{s['id']}/run").json()
    assert r1["id"] != r2["id"]
    assert r1["metrics"] == r2["metrics"] and r1["timeseries"] == r2["timeseries"]
    e1 = client.get(f"/api/runs/{r1['id']}/events", params={"limit": 5000}).json()
    e2 = client.get(f"/api/runs/{r2['id']}/events", params={"limit": 5000}).json()
    assert e1 == e2 and len(e1) > 0
    assert [e["day"] for e in e1] == sorted(e["day"] for e in e1)
    lost = sum(e["qty"] for e in e1 if e["type"] == "STOCKOUT")
    assert lost == r1["metrics"]["lost_sales"]


def test_persistence_survives_engine_restart(tmp_path):
    url = f"sqlite:///{tmp_path / 'p.db'}"
    results = {}
    for phase in ("write", "read"):
        eng = dbmod.make_engine(url)
        dbmod.Base.metadata.create_all(eng)
        Session = sessionmaker(bind=eng, expire_on_commit=False)

        app.dependency_overrides[dbmod.get_db] = session_override(Session)
        c = TestClient(app)
        if phase == "write":
            n = setup_net(c)
            s = make_scenario(c, n["id"], horizon=60, dis=[{"type": "demand_spike", "start": 10, "duration": 10, "target": None, "magnitude": 2}])
            run = c.post(f"/api/scenarios/{s['id']}/run").json()
            results = {"run": run, "nid": n["id"], "sid": s["id"],
                       "events": c.get(f"/api/runs/{run['id']}/events", params={"limit": 5000}).json()}
        else:
            run = c.get(f"/api/runs/{results['run']['id']}").json()
            assert run["metrics"] == results["run"]["metrics"] and run["timeseries"] == results["run"]["timeseries"]
            assert c.get(f"/api/runs/{run['id']}/events", params={"limit": 5000}).json() == results["events"]
            assert c.get(f"/api/scenarios/{results['sid']}").json()["disruptions"][0]["type"] == "demand_spike"
            assert len(c.get(f"/api/networks/{results['nid']}").json()["nodes"]) == 10
            assert c.get("/api/runs", params={"scenario_id": results["sid"]}).json()[0]["id"] == run["id"]
        eng.dispose()
    app.dependency_overrides.clear()


def test_deleting_a_network_with_runs_archives_it_and_keeps_all_history(client):
    # Superseded behaviour: this used to cascade-delete runs. History is never deleted automatically any more.
    n = setup_net(client)
    s = make_scenario(client, n["id"])
    run = client.post(f"/api/scenarios/{s['id']}/run").json()
    r = client.delete(f"/api/networks/{n['id']}")
    assert r.status_code == 200 and r.json()["archived"] is True
    assert client.get(f"/api/runs/{run['id']}").status_code == 200
    assert client.get(f"/api/scenarios/{s['id']}").status_code == 200
    assert [x["id"] for x in client.get("/api/runs").json()] == [run["id"]]


def test_unknown_ids_and_bad_payloads(client):
    assert client.post("/api/scenarios/999/run").status_code == 404
    assert client.get("/api/runs/999/events").status_code == 404
    assert client.post("/api/compare", json={"run_ids": [1]}).status_code == 422
    assert client.post("/api/scenarios", json={"network_id": 1, "name": "x", "horizon": 0}).status_code in (404, 422)
    n = setup_net(client)
    assert client.post("/api/scenarios", json={"network_id": n["id"], "name": "x", "horizon": 5000}).status_code == 422
