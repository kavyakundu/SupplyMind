"""PC-05: every input is bounded, no input can produce HTTP 500, oversized work is refused. Bounds live in supplymind/limits.py.
Each boundary is tested on BOTH sides: the largest allowed value is accepted, the next one is refused (422)."""
import copy
import json

import pytest
from fastapi.testclient import TestClient

from supplymind import limits
from supplymind.main import app
from supplymind.orm import Run
from test_run_snapshots import setup_net


def raw(c, method, url, body):
    """Send JSON that may contain Infinity / NaN (Python's encoder writes them; many clients do too)."""
    return c.request(method, url, content=json.dumps(body, allow_nan=True), headers={"content-type": "application/json"})


def scen(c, nid, **kw):
    return raw(c, "POST", "/api/scenarios", {"network_id": nid, "name": "s", "horizon": 30, "seed": 1, **kw})


def dis(**kw):
    return {"type": "demand_spike", "start": 1, "duration": 5, "magnitude": 2.0, "target": None, **kw}


def refused(r, *fragments):
    assert r.status_code == 422, (r.status_code, r.text[:200])
    text = json.dumps(r.json())
    for f in fragments:
        assert f in text, (f, text[:300])


@pytest.fixture()
def net(env):
    c, _ = env
    return c, setup_net(c)


# ======================================= published limits ================================================
def test_limits_are_published_and_match_the_constants(env):
    c, _ = env
    got = c.get("/api/limits").json()
    assert got == limits.as_dict()
    assert got["max_nodes"] == 300 and got["seed_range"] == [-2**31, 2**31 - 1] and got["max_request_body_bytes"] == 2_000_000


# ======================================= seed ============================================================
@pytest.mark.parametrize("seed,ok", [(0, True), (-5, True), (2**31 - 1, True), (-2**31, True), (2**31, False), (-2**31 - 1, False),
                                     (2**63, False), (10**30, False), (-10**30, False)])
def test_seed_range(net, seed, ok):
    c, n = net
    r = scen(c, n["id"], seed=seed)
    assert (r.status_code == 201) if ok else (r.status_code == 422), r.text[:200]


def test_the_largest_seed_really_runs(net):
    c, n = net
    sc = scen(c, n["id"], seed=2**31 - 1).json()
    assert c.post(f"/api/scenarios/{sc['id']}/run").status_code == 201


# ======================================= non-finite numbers ==============================================
@pytest.mark.parametrize("bad", [float("inf"), float("-inf"), float("nan")])
def test_non_finite_numbers_are_rejected_everywhere(net, bad):
    c, n = net
    refused(scen(c, n["id"], disruptions=[dis(magnitude=bad)]))
    nodes = copy.deepcopy(n["nodes"])
    for x in nodes:
        if x["type"] == "retailer":
            x["demand_mean"] = bad
    assert raw(c, "POST", "/api/networks", {"name": "x", "nodes": nodes, "lanes": n["lanes"]}).status_code == 422
    nodes = copy.deepcopy(n["nodes"])
    nodes[0]["holding_cost"] = bad
    assert raw(c, "PUT", f"/api/networks/{n['id']}", {"name": "x", "nodes": nodes, "lanes": n["lanes"]}).status_code == 422


def test_the_dry_run_validator_reports_a_non_finite_field_as_a_located_issue_not_a_crash(net):
    c, n = net
    nodes = copy.deepcopy(n["nodes"])
    nodes[0]["capacity"] = float("inf")
    r = raw(c, "POST", "/api/networks/validate", {"nodes": nodes, "lanes": n["lanes"]})
    assert r.status_code == 200 and any(i["code"] == "invalid_field" and i["node"] == nodes[0]["key"] for i in r.json()["issues"])


# ======================================= disruptions =====================================================
@pytest.mark.parametrize("kw,ok", [
    (dict(type="demand_spike", magnitude=20.0), True), (dict(type="demand_spike", magnitude=20.5), False), (dict(type="demand_spike", magnitude=1e9), False),
    (dict(type="transport_delay", magnitude=365), True), (dict(type="transport_delay", magnitude=366), False), (dict(type="transport_delay", magnitude=1e6), False),
    (dict(type="supplier_outage", magnitude=1.0, target="S1"), True), (dict(type="supplier_outage", magnitude=1.5, target="S1"), False),
    (dict(type="capacity_loss", magnitude=0.5, target="W1"), True), (dict(type="capacity_loss", magnitude=0.5, target=None), True),
    (dict(start=29), True), (dict(start=30), False), (dict(start=10**12), False), (dict(duration=1000), True), (dict(duration=1001), False),
    (dict(duration=10**12), False), (dict(ramp=1000), True), (dict(ramp=1001), False), (dict(ramp=10**12), False), (dict(magnitude=-1), False),
])
def test_disruption_bounds(net, kw, ok):
    c, n = net
    r = scen(c, n["id"], disruptions=[dis(**kw)])
    assert (r.status_code == 201) if ok else (r.status_code == 422), (kw, r.text[:200])


def test_a_disruption_after_the_horizon_is_refused_with_an_explanation(net):
    c, n = net
    refused(scen(c, n["id"], horizon=30, disruptions=[dis(start=30)]), "after the end of the 30-day horizon", "never affect the run")


def test_capacity_loss_on_a_retailer_is_refused_because_it_would_do_nothing(net):
    c, n = net
    refused(scen(c, n["id"], disruptions=[dis(type="capacity_loss", target="R1", magnitude=0.3)]), "R1", "retailers have no capacity")


def test_number_of_disruptions(net):
    c, n = net
    assert scen(c, n["id"], disruptions=[dis()] * 50).status_code == 201
    assert scen(c, n["id"], disruptions=[dis()] * 51).status_code == 422


# ======================================= text lengths ====================================================
@pytest.mark.parametrize("field,limit", [("name", 200), ("description", 5000)])
def test_network_text_lengths(env, field, limit):
    c, _ = env
    body = lambda n: network_body_with(field, "x" * n)
    assert c.post("/api/networks", json=body(limit)).status_code == 201
    assert c.post("/api/networks", json=body(limit + 1)).status_code == 422


def network_body_with(field, value):
    from conftest import network_body
    b = network_body("n")
    b[field] = value
    return b


def test_scenario_and_node_name_lengths(net):
    c, n = net
    assert scen(c, n["id"], name="x" * 200).status_code == 201 and scen(c, n["id"], name="x" * 201).status_code == 422
    nodes = copy.deepcopy(n["nodes"])
    nodes[0]["name"] = "x" * 201
    assert c.post("/api/networks", json={"name": "x", "nodes": nodes, "lanes": n["lanes"]}).status_code == 422
    assert scen(c, n["id"], disruptions=[dis(target="x" * 41)]).status_code == 422


# ======================================= node and lane numbers ===========================================
@pytest.mark.parametrize("field,top", [("capacity", 10_000_000), ("initial_inventory", 10_000_000), ("reorder_point", 10_000_000),
                                       ("order_up_to", 10_000_000), ("storage_capacity", 10_000_000), ("unit_cost", 1_000_000),
                                       ("holding_cost", 1_000_000), ("stockout_penalty", 1_000_000), ("unit_price", 1_000_000),
                                       ("demand_mean", 100_000), ("bom_ratio", 100)])
def test_node_field_upper_bounds(net, field, top):
    c, n = net
    def with_value(v):
        nodes = copy.deepcopy(n["nodes"])
        nodes[0][field] = v
        return raw(c, "POST", "/api/networks/validate", {"nodes": nodes, "lanes": n["lanes"]}).json()
    assert not any(i["code"] == "invalid_field" and i["field"] == field for i in with_value(top)["issues"])
    assert any(i["code"] == "invalid_field" and i["field"] == field for i in with_value(top * 10 + 1)["issues"])
    assert any(i["code"] == "invalid_field" and i["field"] == field for i in with_value(1e300)["issues"])


def test_lane_bounds(net):
    c, n = net
    def with_lane(**kw):
        lanes = copy.deepcopy(n["lanes"])
        lanes[0].update(kw)
        return c.post("/api/networks", json={"name": "x", "nodes": n["nodes"], "lanes": lanes}).status_code
    assert with_lane(lead_time=365) == 201 and with_lane(lead_time=366) == 422 and with_lane(lead_time=10**9) == 422
    assert with_lane(capacity=10_000_000) == 201 and with_lane(capacity=10_000_001) == 422
    assert with_lane(unit_cost=1_000_000) == 201 and with_lane(unit_cost=1_000_001) == 422


def test_network_size_limits(env):
    c, _ = env
    nodes = [{"key": f"S{i}", "name": "s", "type": "supplier"} for i in range(150)] + [{"key": f"R{i}", "name": "r", "type": "retailer", "demand_mean": 5} for i in range(150)]
    lanes = [{"source": f"S{i % 150}", "target": f"R{i}"} for i in range(150)]
    assert c.post("/api/networks", json={"name": "300", "nodes": nodes, "lanes": lanes}).status_code == 201           # exactly the maximum
    nodes.append({"key": "R999", "name": "r", "type": "retailer", "demand_mean": 5})
    lanes301 = lanes + [{"source": "S0", "target": "R999"}]                                                          # valid in every other respect
    assert c.post("/api/networks", json={"name": "301", "nodes": nodes, "lanes": lanes301}).status_code == 422
    assert c.post("/api/networks/validate", json={"nodes": nodes, "lanes": lanes301}).status_code == 422             # also in the dry run
    assert c.post("/api/networks", json={"name": "ok", "nodes": nodes[:300], "lanes": lanes}).status_code == 201
    many = [{"source": "S0", "target": "R0"}] * 1501
    assert c.post("/api/networks", json={"name": "lanes", "nodes": nodes[:300], "lanes": many}).status_code == 422


# ======================================= ids, paging, queries: never a 500 ===============================
HUGE = 10**30


def test_huge_ids_are_404_not_500(net):
    c, n = net
    sc = scen(c, n["id"]).json()
    rid = c.post(f"/api/scenarios/{sc['id']}/run").json()["id"]
    for url in (f"/api/runs/{HUGE}", f"/api/networks/{HUGE}", f"/api/scenarios/{HUGE}", f"/api/runs/{HUGE}/events", f"/api/runs/{HUGE}/decisions"):
        assert c.get(url).status_code == 404, url
    assert c.post(f"/api/scenarios/{HUGE}/run").status_code == 404 and c.delete(f"/api/networks/{HUGE}").status_code == 404
    assert c.get(f"/api/runs/{rid}").status_code == 200
    assert c.get("/api/runs", params={"network_id": HUGE}).json() == [] and c.get("/api/runs", params={"scenario_id": HUGE}).json() == []
    assert c.get("/api/scenarios", params={"network_id": HUGE}).json() == []
    assert c.post("/api/compare", json={"run_ids": [HUGE, rid]}).status_code == 404
    assert scen(c, HUGE).status_code == 422                                                                           # body id above the range
    assert c.get("/api/runs/0").status_code == 404 and c.get("/api/runs/-3").status_code == 404


@pytest.mark.parametrize("query,ok", [("offset=0", True), ("offset=-1", False), (f"offset={HUGE}", False), ("limit=0", False), ("limit=5000", True), ("limit=5001", False),
                                      (f"day_from={HUGE}", False), ("day_from=-1", False), (f"day_to={HUGE}", False), ("day_from=3&day_to=9", True)])
def test_event_query_bounds(net, query, ok):
    c, n = net
    rid = c.post(f"/api/scenarios/{scen(c, n['id']).json()['id']}/run").json()["id"]
    assert (c.get(f"/api/runs/{rid}/events?{query}").status_code == 200) == ok


@pytest.mark.parametrize("query,ok", [("offset=-1", False), (f"offset={HUGE}", False), ("limit=0", False), ("limit=2000", True), ("limit=2001", False), (f"day_from={HUGE}", False)])
def test_decision_query_bounds(net, query, ok):
    c, n = net
    rid = c.post(f"/api/scenarios/{scen(c, n['id']).json()['id']}/run").json()["id"]
    assert (c.get(f"/api/runs/{rid}/decisions?{query}").status_code == 200) == ok


def test_run_and_scenario_lists_are_paginated_with_a_default_that_keeps_old_clients_working(net):
    c, n = net
    sid = scen(c, n["id"]).json()["id"]
    ids = [c.post(f"/api/scenarios/{sid}/run").json()["id"] for _ in range(4)]
    assert [r["id"] for r in c.get("/api/runs").json()] == sorted(ids, reverse=True)                                 # default: everything (<= 1000)
    assert [r["id"] for r in c.get("/api/runs", params={"limit": 2}).json()] == sorted(ids, reverse=True)[:2]
    assert [r["id"] for r in c.get("/api/runs", params={"limit": 2, "offset": 2}).json()] == sorted(ids, reverse=True)[2:]
    assert c.get("/api/runs", params={"limit": 0}).status_code == 422 and c.get("/api/runs", params={"limit": 1001}).status_code == 422
    assert c.get("/api/runs", params={"offset": -1}).status_code == 422
    assert len(c.get("/api/scenarios", params={"limit": 1}).json()) == 1 and c.get("/api/scenarios", params={"limit": 1001}).status_code == 422


def test_compare_is_capped(net):
    c, n = net
    rid = c.post(f"/api/scenarios/{scen(c, n['id']).json()['id']}/run").json()["id"]
    assert c.post("/api/compare", json={"run_ids": [rid] * 20}).status_code == 200
    assert c.post("/api/compare", json={"run_ids": [rid] * 21}).status_code == 422 and c.post("/api/compare", json={"run_ids": [rid]}).status_code == 422


# ======================================= request size, work budget, unexpected errors ===================
def test_oversized_request_bodies_are_refused_before_parsing(env):
    c, _ = env
    r = c.post("/api/networks/validate", content=b'{"nodes":[],"lanes":[],"name":"' + b"x" * 3_000_000 + b'"}', headers={"content-type": "application/json"})
    assert r.status_code == 413 and "too large" in r.json()["detail"]["errors"][0]
    small = c.post("/api/networks/validate", json={"nodes": [], "lanes": [], "name": "x" * 150})
    assert small.status_code == 200


def test_a_scenario_is_allowed_beyond_the_synchronous_budget_but_not_beyond_the_job_budget(net, monkeypatch):
    c, n = net                                                                                  # template: 9 lanes
    assert scen(c, n["id"], horizon=1000).status_code == 201                                      # 9,000 lane-days: fine
    monkeypatch.setattr(limits, "MAX_LANE_DAYS", 9 * 100)                                         # synchronous budget: 100 days here
    assert scen(c, n["id"], horizon=101).status_code == 201                                       # fine: it can run as a background job (PC-07)
    monkeypatch.setattr(limits, "MAX_JOB_LANE_DAYS", 9 * 200)                                     # job budget: 200 days here
    assert scen(c, n["id"], horizon=200).status_code == 201
    refused(scen(c, n["id"], horizon=201), "too large even for a background job", "9 lanes x 201 days")


def test_a_run_beyond_the_synchronous_budget_is_refused_synchronously_and_points_at_jobs(net, monkeypatch):
    c, n = net
    monkeypatch.setattr(limits, "MAX_LANE_DAYS", 9 * 100)
    sid = scen(c, n["id"], horizon=101).json()["id"]
    refused(c.post(f"/api/scenarios/{sid}/run"), "too large for a synchronous request", "9 lanes x 101 days", "/jobs")
    assert c.post(f"/api/scenarios/{sid}/jobs").status_code == 201                                # the same run is accepted as a job


def test_the_budget_is_checked_again_when_the_scenario_is_run_and_a_refused_run_leaves_no_rows(net, monkeypatch, env):
    c, Session = env[0], env[1]
    _, n = net
    sid = scen(c, n["id"], horizon=500).json()["id"]
    monkeypatch.setattr(limits, "MAX_LANE_DAYS", 100)                                             # e.g. the network grew since
    r = c.post(f"/api/scenarios/{sid}/run")
    refused(r, "too large for a synchronous request")
    with Session() as db:
        assert db.query(Run).count() == 0


def test_the_default_budget_refuses_the_audits_slow_network(env):
    """185 nodes / 456 lanes x 365 days took 32 s in one request: 166,440 lane-days > 100,000."""
    assert limits.work_error(456, 365) and limits.work_error(92, 365) is None and limits.work_error(9, 1000) is None
    assert limits.job_work_error(456, 365) is None and limits.job_work_error(1500, 1000)          # the largest possible input is still refused


def test_an_unexpected_engine_failure_is_a_structured_500_and_leaves_no_partial_data(net, env, monkeypatch):
    c, Session = env[0], env[1]
    _, n = net
    sid = scen(c, n["id"]).json()["id"]
    from supplymind.engine import AgentSimulation
    monkeypatch.setattr(AgentSimulation, "run", lambda self: (_ for _ in ()).throw(RuntimeError("boom: secret internal detail")))
    quiet = TestClient(app, raise_server_exceptions=False)
    r = quiet.post(f"/api/scenarios/{sid}/run")
    assert r.status_code == 500
    body = r.json()["detail"]
    assert body["errors"] == ["internal server error: the request could not be processed"] and len(body["error_id"]) == 12
    assert "secret" not in r.text and "RuntimeError" not in r.text                               # internals stay in the log
    with Session() as db:
        assert db.query(Run).count() == 0
