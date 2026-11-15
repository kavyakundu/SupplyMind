"""Generate deterministic frontend test fixtures from the REAL API (in-memory DB, fixed seeds).

Run:  python tests/frontend_fixtures.py        (from backend/, with the venv active)
Writes ../frontend/src/test/fixtures/*.json. `tests/test_frontend_contract.py` fails if the committed files
drift from what the API returns today, so the frontend tests always exercise the real contract.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient            # noqa: E402
from sqlalchemy.orm import sessionmaker               # noqa: E402

from supplymind import db as dbmod                    # noqa: E402
from supplymind.main import app                       # noqa: E402

OUT_DIR = ROOT.parent / "frontend" / "src" / "test" / "fixtures"
OUTAGE = [{"type": "supplier_outage", "start": 10, "duration": 15, "target": "S1", "magnitude": 1.0, "ramp": 0}]
AGENT_POLICY = {"engine": "agent", "rerouting": True, "replenishment": "base_stock", "outage_signalling": "explicit",
                "status_delay": 2, "learning": "observed", "expedite": True}


def normalize(o):
    """Replace wall-clock values so the committed fixtures are byte-for-byte reproducible."""
    if isinstance(o, dict):
        return {k: ("2026-01-01T00:00:00" if k in ("created_at", "updated_at", "captured_at") or (k in ("archived_at", "started_at", "finished_at") and v is not None) else
                    12.5 if k == "duration_ms" else normalize(v)) for k, v in o.items()}
    if isinstance(o, list):
        return [normalize(i) for i in o]
    return o


def build_fixtures() -> dict:
    return normalize(_build())


def _build() -> dict:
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
    try:
        c = TestClient(app)
        fx: dict = {}
        net = c.post("/api/networks/from-template/four_tier").json()
        fx["network"] = net

        def scenario(name, policy, dis, horizon=40, seed=7):
            r = c.post("/api/scenarios", json={"network_id": net["id"], "name": name, "horizon": horizon, "seed": seed,
                                               "disruptions": dis, "policy": policy})
            assert r.status_code == 201, r.text
            return r.json()

        sc_out = scenario("Agent outage", AGENT_POLICY, OUTAGE)
        sc_base = scenario("Agent baseline", AGENT_POLICY, [])
        sc_legacy = scenario("Legacy baseline", {"engine": "legacy", "rerouting": True}, [])
        sc_other_seed = scenario("Agent outage seed 8", AGENT_POLICY, OUTAGE, seed=8)
        sc_long = scenario("Agent outage long", AGENT_POLICY, OUTAGE, horizon=60)
        runs = {k: c.post(f"/api/scenarios/{s['id']}/run").json() for k, s in
                [("outage", sc_out), ("baseline", sc_base), ("legacy", sc_legacy), ("other_seed", sc_other_seed), ("long", sc_long)]}
        fx["scenarios"] = c.get("/api/scenarios", params={"network_id": net["id"]}).json()
        fx["runs_list"] = c.get("/api/runs").json()
        fx["runs"] = runs
        rid = runs["outage"]["id"]
        fx["events"] = c.get(f"/api/runs/{rid}/events", params={"limit": 60}).json()
        fx["events_stockout"] = c.get(f"/api/runs/{rid}/events", params={"type": "STOCKOUT", "limit": 60}).json()
        keys = [n["key"] for n in net["nodes"]] + ["LOGISTICS"]
        fx["decisions"] = {k: c.get(f"/api/runs/{rid}/decisions", params={"agent": k, "limit": 2000}).json()["items"] for k in keys}
        fx["decision_page_example"] = c.get(f"/api/runs/{rid}/decisions", params={"agent": "M1", "limit": 5}).json()
        fx["compare_ok"] = c.post("/api/compare", json={"run_ids": [runs["baseline"]["id"], rid]}).json()
        fx["compare_seed_warning"] = c.post("/api/compare", json={"run_ids": [rid, runs["other_seed"]["id"]]}).json()
        bad = c.post("/api/compare", json={"run_ids": [rid, runs["long"]["id"]]})
        assert bad.status_code == 422
        fx["compare_horizon_422"] = bad.json()
        bad2 = c.post("/api/scenarios", json={"network_id": net["id"], "name": "x", "policy": {"engine": "quantum"}})
        assert bad2.status_code == 422
        fx["scenario_422"] = bad2.json()
        fx["not_found_404"] = c.get("/api/runs/99999").json()

        # --- network designer backend (validation, drafts, readiness) ---
        import copy
        nodes = copy.deepcopy(net["nodes"])
        lanes = copy.deepcopy(net["lanes"])
        fx["validate_ok"] = c.post("/api/networks/validate", json={"name": "ok", "nodes": nodes, "lanes": lanes}).json()
        broken_nodes = copy.deepcopy(nodes)
        broken_nodes[0]["capacity"] = -5                                   # invalid field value -> located issue
        broken_lanes = [l for l in lanes if l["target"] != "W1"] + [dict(lanes[0])]   # unsupplied W1 + duplicate lane
        fx["validate_issues"] = c.post("/api/networks/validate", json={"nodes": broken_nodes, "lanes": broken_lanes}).json()
        draft_lanes = [l for l in lanes if l["target"] != "W1"]
        fx["network_draft"] = c.post("/api/networks", json={"name": "Draft", "nodes": nodes, "lanes": draft_lanes,
                                                            "allow_incomplete": True}).json()
        strict = c.post("/api/networks", json={"name": "Strict", "nodes": nodes, "lanes": draft_lanes})
        assert strict.status_code == 422
        fx["network_strict_422"] = strict.json()
        refused = c.post("/api/scenarios", json={"network_id": fx["network_draft"]["id"], "name": "x", "horizon": 20})
        assert refused.status_code == 422
        fx["scenario_not_ready_422"] = refused.json()
        # --- archiving (a network with runs is archived, never deleted) ---
        anet = c.post("/api/networks", json={"name": "Has history", "nodes": nodes, "lanes": lanes}).json()
        asc = c.post("/api/scenarios", json={"network_id": anet["id"], "name": "hist", "horizon": 20, "seed": 1,
                                             "policy": {"engine": "agent"}}).json()
        c.post(f"/api/scenarios/{asc['id']}/run")
        archived = c.delete(f"/api/networks/{anet['id']}")
        assert archived.status_code == 200
        fx["network_archived"] = archived.json()
        edit = c.put(f"/api/networks/{anet['id']}", json={"name": "x", "nodes": nodes, "lanes": lanes})
        assert edit.status_code == 409
        fx["network_archived_409"] = edit.json()
        # --- node field contract: pydantic bounds + the engine-proven relevance table ---
        from node_relevance import RELEVANT, TUNABLE
        from supplymind.schemas import NodeIn
        props = NodeIn.model_json_schema()["properties"]
        def bounds(p):
            branches = [b for b in p.get("anyOf", [p]) if b.get("type") != "null"]       # Optional[float] -> its numeric branch
            out = {k: v for b in branches for k, v in b.items() if k in ("minimum", "maximum", "exclusiveMinimum")}
            return {**out, "default": p.get("default")}
        fx["node_schema"] = {f: bounds(props[f]) for f in TUNABLE}
        from supplymind.schemas import LaneIn
        lprops = LaneIn.model_json_schema()["properties"]
        fx["lane_schema"] = {f: bounds(lprops[f]) for f in ("lead_time", "unit_cost", "capacity")}
        fx["position_schema"] = {f: bounds(props[f]) for f in ("x", "y")}
        fx["node_relevance"] = RELEVANT
        # --- background jobs: one real response per status (PC-07) ---
        from supplymind import jobs as jobsmod
        def job_scenario(name, seed):
            return c.post("/api/scenarios", json={"network_id": net["id"], "name": name, "horizon": 20, "seed": seed,
                                                  "policy": {"engine": "agent"}}).json()["id"]
        jf = {}
        jf["completed"] = c.post(f"/api/scenarios/{job_scenario('job completed', 21)}/jobs").json()
        jobsmod.run_all(Session)
        jf["completed"] = c.get(f"/api/jobs/{jf['completed']['id']}").json()
        jf["failed"] = c.post(f"/api/scenarios/{job_scenario('job failed', 22)}/jobs").json()
        assert jobsmod.claim_next(Session, "fixture") == jf["failed"]["id"]
        jobsmod.fail_interrupted(Session)
        jf["failed"] = c.get(f"/api/jobs/{jf['failed']['id']}").json()
        jf["cancelled"] = c.post(f"/api/scenarios/{job_scenario('job cancelled', 23)}/jobs").json()
        jf["cancelled"] = c.post(f"/api/jobs/{jf['cancelled']['id']}/cancel").json()
        jf["running"] = c.post(f"/api/scenarios/{job_scenario('job running', 24)}/jobs").json()
        assert jobsmod.claim_next(Session, "fixture") == jf["running"]["id"]
        jf["running"] = c.get(f"/api/jobs/{jf['running']['id']}").json()
        jf["queued"] = c.post(f"/api/scenarios/{job_scenario('job queued', 25)}/jobs").json()
        fx["jobs"] = jf
        # --- Monte-Carlo batches (PC-08): real responses for the states the page has to show ---
        from supplymind import montecarlo as mc
        OUT_ALL = [{"type": "supplier_outage", "start": 10, "duration": 25, "target": None, "magnitude": 1.0, "ramp": 0}]
        mc_sc = c.post("/api/scenarios", json={"network_id": net["id"], "name": "mc scenario", "horizon": 40, "seed": 1, "disruptions": OUT_ALL,
                                               "policy": {"engine": "agent"}}).json()["id"]
        bf = {}
        paired = c.post(f"/api/scenarios/{mc_sc}/batches", json={"mode": "paired", "trials": 6, "base_seed": 1}).json()
        bf["queued"] = paired
        bf["queued_detail"] = c.get(f"/api/batches/{paired['id']}").json()
        mc.run_all_trials(Session)
        bf["paired_completed"] = c.get(f"/api/batches/{paired['id']}").json()
        bf["paired_trials"] = c.get(f"/api/batches/{paired['id']}/trials").json()
        single = c.post(f"/api/scenarios/{mc_sc}/batches", json={"mode": "monte_carlo", "trials": 4, "base_seed": 10, "confidence": 0.9}).json()
        mc.run_all_trials(Session)
        bf["monte_carlo_completed"] = c.get(f"/api/batches/{single['id']}").json()
        bf["monte_carlo_trials"] = c.get(f"/api/batches/{single['id']}/trials").json()
        partial = c.post(f"/api/scenarios/{mc_sc}/batches", json={"mode": "paired", "trials": 4, "base_seed": 30}).json()
        assert mc.claim_trial(Session, "fixture") is not None
        mc.fail_interrupted(Session)                                          # trial 0 failed (interrupted); the others still queued
        mc.run_all_trials(Session)
        bf["partial_failed"] = c.get(f"/api/batches/{partial['id']}").json()
        bf["partial_trials"] = c.get(f"/api/batches/{partial['id']}/trials").json()
        cancelled = c.post(f"/api/scenarios/{mc_sc}/batches", json={"mode": "monte_carlo", "trials": 3, "base_seed": 50}).json()
        bf["cancelled"] = c.post(f"/api/batches/{cancelled['id']}/cancel").json()
        running = c.post(f"/api/scenarios/{mc_sc}/batches", json={"mode": "monte_carlo", "trials": 4, "base_seed": 70}).json()
        assert mc.claim_trial(Session, "fixture") is not None
        bf["running"] = c.get(f"/api/batches/{running['id']}").json()
        bf["running_trials"] = c.get(f"/api/batches/{running['id']}/trials").json()
        fx["batches"] = bf
        return fx
    finally:
        app.dependency_overrides.clear()


def write(fx: dict) -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for k, v in fx.items():
        (OUT_DIR / f"{k}.json").write_text(json.dumps(v, indent=1, sort_keys=True), encoding="utf-8")


if __name__ == "__main__":
    data = build_fixtures()
    write(data)
    print(f"wrote {len(data)} fixtures to {OUT_DIR}")
