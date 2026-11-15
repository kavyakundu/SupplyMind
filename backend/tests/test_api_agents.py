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


def net(c):
    return c.post("/api/networks/from-template/four_tier").json()


def scenario(c, nid, policy=None, dis=None, horizon=100, seed=1, name="s"):
    r = c.post("/api/scenarios", json={"network_id": nid, "name": name, "horizon": horizon, "seed": seed,
                                       "disruptions": dis or [], "policy": policy or {}})
    return r


OUT = [{"type": "supplier_outage", "start": 20, "duration": 30, "target": "S1"}]


def test_template_carries_storage_prices_and_advertised_reliability(client):
    n = net(client)
    by = {x["key"]: x for x in n["nodes"]}
    assert by["W1"]["storage_capacity"] > 0 and by["R1"]["unit_price"] > by["S1"]["unit_cost"]
    assert by["S1"]["advertised_reliability"] == 0.95


def test_agent_engine_is_selected_by_policy_and_legacy_stays_selectable(client):
    n = net(client)
    sid = scenario(client, n["id"], {"engine": "agent"}, OUT).json()["id"]
    r = client.post(f"/api/scenarios/{sid}/run").json()
    m = r["metrics"]
    assert m["engine"] == "agent" and m["bullwhip"] and m["information"] and m["agents"]["M1"]["beliefs"]
    assert m["conservation"]["initial_stock"] + m["conservation"]["supplied"] == \
        m["conservation"]["served"] + m["conservation"]["final_stock"] + m["conservation"]["in_transit"]
    legacy_id = scenario(client, n["id"], {"engine": "legacy"}, OUT).json()["id"]          # explicit selection still works
    lm = client.post(f"/api/scenarios/{legacy_id}/run").json()["metrics"]
    assert "engine" not in lm and "agents" not in lm


def test_agent_run_is_reproducible_and_persisted(client):
    n = net(client)
    sid = scenario(client, n["id"], {"engine": "agent", "outage_signalling": "silent"}, OUT, seed=4).json()["id"]
    a = client.post(f"/api/scenarios/{sid}/run").json()
    b = client.post(f"/api/scenarios/{sid}/run").json()
    assert a["metrics"] == b["metrics"] and a["timeseries"] == b["timeseries"]
    assert client.get(f"/api/runs/{a['id']}").json()["metrics"] == a["metrics"]
    ev = client.get(f"/api/runs/{a['id']}/events", params={"type": "OUTAGE_DETECTED"}).json()
    assert ev and ev[0]["node"] == "M1" and ev[0]["target"] == "S1" and ev[0]["day"] > 20
    assert client.get(f"/api/runs/{a['id']}/events", params={"type": "ORDER_ACCEPTED", "limit": 5}).json()


@pytest.mark.parametrize("policy", [{"engine": "quantum"}, {"status_delay": 0}, {"mystery": 1}, {"rerouting": "yes"},
                                    {"allocation": "random"}, {"smoothing_days": 99}])
def test_invalid_policy_is_rejected(client, policy):
    n = net(client)
    r = scenario(client, n["id"], policy)
    assert r.status_code == 422 and r.json()["detail"]["errors"]


def test_new_disruption_options_validated_and_stored(client):
    n = net(client)
    ok = scenario(client, n["id"], {"engine": "agent"},
                  [{"type": "supplier_outage", "start": 10, "duration": 20, "target": "S1", "magnitude": 0.5, "ramp": 4}])
    assert ok.status_code == 201 and ok.json()["disruptions"][0]["ramp"] == 4
    bad = scenario(client, n["id"], {}, [{"type": "supplier_outage", "start": 10, "duration": 20, "target": "S1", "magnitude": 1.7}])
    assert bad.status_code == 422


def test_storage_validation_on_network_creation(client):
    n = net(client)
    nodes = [dict(x) for x in n["nodes"]]
    next(x for x in nodes if x["key"] == "W1")["storage_capacity"] = 10        # initial inventory 400 > 10
    r = client.post("/api/networks", json={"name": "bad", "nodes": nodes, "lanes": n["lanes"]})
    assert r.status_code == 422 and "storage_capacity" in str(r.json())


def test_compare_exposes_disruptions_and_policy_of_each_run(client):
    n = net(client)
    ids = []
    for pol in ({"engine": "agent"}, {"engine": "agent", "outage_signalling": "silent"}):
        sid = scenario(client, n["id"], pol, OUT).json()["id"]
        ids.append(client.post(f"/api/scenarios/{sid}/run").json()["id"])
    res = client.post("/api/compare", json={"run_ids": ids}).json()
    rows = res["rows"]
    assert rows[0]["policy"] != rows[1]["policy"] and rows[1]["policy"]["outage_signalling"] == "silent"
    assert rows[0]["disruptions"][0]["target"] == "S1"
    assert "gross_profit" in rows[0]["metrics"]


def test_information_regime_changes_outcome_through_the_api(client):
    n = net(client)
    lags = {}
    for mode in ("explicit", "silent"):
        sid = scenario(client, n["id"], {"engine": "agent", "outage_signalling": mode}, OUT, horizon=120).json()["id"]
        lags[mode] = client.post(f"/api/scenarios/{sid}/run").json()["metrics"]["information"]["avg_detection_lag"]
    assert lags["silent"] > lags["explicit"] >= 1


# ---------------------------- decision traces ----------------------------------------------------
def run_agent(c, policy=None, dis=OUT, horizon=100, seed=1):
    n = net(c)
    sid = scenario(c, n["id"], {"engine": "agent", **(policy or {})}, dis, horizon=horizon, seed=seed).json()["id"]
    return n, c.post(f"/api/scenarios/{sid}/run").json()


def test_decision_trace_lists_each_agents_own_decisions(client):
    _, r = run_agent(client)
    d = client.get(f"/api/runs/{r['id']}/decisions", params={"agent": "M1", "limit": 2000}).json()
    assert d["total"] == len(d["items"]) > 0 and all(i["agent"] == "M1" for i in d["items"])
    assert set(d["kinds"]) >= {"order", "produce", "ship"}
    days = [i["day"] for i in d["items"]]
    assert days == sorted(days)
    assert all(i["reason"] for i in d["items"])


def test_outage_story_is_visible_in_the_traces(client):
    _, r = run_agent(client)
    s1 = client.get(f"/api/runs/{r['id']}/decisions", params={"agent": "S1", "kind": "went_down"}).json()["items"]
    assert s1 and s1[0]["day"] == 20
    m1 = client.get(f"/api/runs/{r['id']}/decisions", params={"agent": "M1", "kind": "detected_outage"}).json()["items"]
    assert m1 and m1[0]["day"] > 20 and "S1" in m1[0]["reason"]                # buyer finds out later than the supplier
    lg = client.get(f"/api/runs/{r['id']}/decisions", params={"agent": "LOGISTICS"}).json()
    assert lg["total"] > 0 and set(lg["kinds"]) <= {"standard", "expedite"}


def test_filters_pagination_and_totals(client):
    _, r = run_agent(client)
    base = client.get(f"/api/runs/{r['id']}/decisions", params={"agent": "R1", "limit": 5}).json()
    assert len(base["items"]) == 5 and base["total"] > 5                       # total ignores limit
    page2 = client.get(f"/api/runs/{r['id']}/decisions", params={"agent": "R1", "limit": 5, "offset": 5}).json()["items"]
    assert page2 and page2[0] != base["items"][0]
    one_day = client.get(f"/api/runs/{r['id']}/decisions", params={"agent": "R1", "day_from": 10, "day_to": 10}).json()
    assert all(i["day"] == 10 for i in one_day["items"])
    only_orders = client.get(f"/api/runs/{r['id']}/decisions", params={"agent": "R1", "kind": "order"}).json()
    assert only_orders["total"] > 0 and {i["kind"] for i in only_orders["items"]} == {"order"}
    assert only_orders["kinds"] == base["kinds"]                               # kind counts cover the whole agent


def test_every_order_event_has_a_matching_decision_with_the_same_reasoning(client):
    _, r = run_agent(client)
    ev = client.get(f"/api/runs/{r['id']}/events", params={"type": "ORDER_PLACED", "node": "R1", "limit": 5000}).json()
    ev = [e for e in ev if e["node"] == "R1"]
    dec = client.get(f"/api/runs/{r['id']}/decisions", params={"agent": "R1", "kind": "order", "limit": 2000}).json()["items"]
    assert len(ev) == len(dec) > 0
    for e, d in zip(ev, dec):
        assert e["day"] == d["day"] and str(int(e["qty"])) in d["reason"] and e["target"] in d["reason"]


def test_legacy_runs_have_no_decision_trace_and_unknown_run_404(client):
    n = net(client)
    sid = scenario(client, n["id"], {"engine": "legacy"}, OUT).json()["id"]
    run = client.post(f"/api/scenarios/{sid}/run").json()
    assert client.get(f"/api/runs/{run['id']}/decisions").json() == {"total": 0, "kinds": {}, "items": []}
    assert client.get("/api/runs/999/decisions").status_code == 404


def test_decision_traces_are_reproducible_and_survive_network_deletion(client):
    n, a = run_agent(client, seed=3)
    sid = client.get("/api/runs", params={"scenario_id": a["scenario_id"]}).json()[0]["scenario_id"]
    b = client.post(f"/api/scenarios/{sid}/run").json()
    da = client.get(f"/api/runs/{a['id']}/decisions", params={"limit": 2000}).json()
    db_ = client.get(f"/api/runs/{b['id']}/decisions", params={"limit": 2000}).json()
    assert da == db_ and da["total"] > 0
    assert client.delete(f"/api/networks/{n['id']}").json()["archived"] is True          # archived, not deleted
    assert client.get(f"/api/runs/{a['id']}/decisions", params={"limit": 2000}).json() == da
