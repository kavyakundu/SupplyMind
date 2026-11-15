"""Opening a database created by the previous release must keep every row, add the new columns, and freeze history."""
import json
import sqlite3

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect
from sqlalchemy.orm import sessionmaker

from conftest import template_dicts
from supplymind import db as dbmod
from supplymind.db import ensure_schema, make_engine
from supplymind.main import app
from supplymind.snapshots import normalized_lanes, normalized_nodes, topology_hash

# The schema exactly as the previous release created it (no networks.updated_at, no runs.network_snapshot).
OLD_DDL = """
CREATE TABLE networks (id INTEGER PRIMARY KEY, name VARCHAR(200) NOT NULL, description TEXT NOT NULL, nodes JSON NOT NULL,
                       lanes JSON NOT NULL, created_at DATETIME NOT NULL);
CREATE TABLE scenarios (id INTEGER PRIMARY KEY, network_id INTEGER NOT NULL REFERENCES networks(id) ON DELETE CASCADE,
                        name VARCHAR(200) NOT NULL, horizon INTEGER NOT NULL, seed INTEGER NOT NULL, disruptions JSON NOT NULL,
                        policy JSON NOT NULL, created_at DATETIME NOT NULL);
CREATE TABLE runs (id INTEGER PRIMARY KEY, scenario_id INTEGER NOT NULL REFERENCES scenarios(id) ON DELETE CASCADE,
                   status VARCHAR(20) NOT NULL, metrics JSON NOT NULL, timeseries JSON NOT NULL, duration_ms FLOAT NOT NULL,
                   created_at DATETIME NOT NULL);
CREATE TABLE events (id INTEGER PRIMARY KEY, run_id INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE, day INTEGER NOT NULL,
                     type VARCHAR(40) NOT NULL, node VARCHAR(80) NOT NULL, target VARCHAR(80), qty FLOAT NOT NULL, reason TEXT NOT NULL);
CREATE TABLE decisions (id INTEGER PRIMARY KEY, run_id INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE, day INTEGER NOT NULL,
                        agent VARCHAR(80) NOT NULL, kind VARCHAR(40) NOT NULL, reason TEXT NOT NULL);
"""
METRICS = {"engine": "agent", "fill_rate": 0.987, "lost_sales": 12, "costs": {"total": 123.4}}
SERIES = [{"day": 0, "demand": 10, "served": 10, "fill_rate": 1.0, "inventory": 5, "inventory_by_node": {"M1": 5}}]


@pytest.fixture()
def old_db(tmp_path):
    path = tmp_path / "old.db"
    nodes, lanes = template_dicts()
    cn = sqlite3.connect(path)
    cn.executescript(OLD_DDL)
    cn.execute("INSERT INTO networks VALUES (1, 'Old network', 'made by the previous release', ?, ?, '2026-01-02 03:04:05')",
               (json.dumps(nodes), json.dumps(lanes)))
    cn.execute("INSERT INTO scenarios VALUES (1, 1, 'old scenario', 40, 7, ?, ?, '2026-01-02 03:05:00')",
               (json.dumps([{"type": "supplier_outage", "start": 10, "duration": 5, "target": "S1", "magnitude": 1.0, "ramp": 0}]),
                json.dumps({"engine": "agent"})))
    cn.execute("INSERT INTO runs VALUES (1, 1, 'completed', ?, ?, 12.5, '2026-01-02 03:06:00')", (json.dumps(METRICS), json.dumps(SERIES)))
    cn.execute("INSERT INTO events VALUES (1, 1, 3, 'ORDER_PLACED', 'R1', 'D1', 25, 'old event')")
    cn.execute("INSERT INTO decisions VALUES (1, 1, 3, 'R1', 'order', 'old decision')")
    cn.commit()
    cn.close()
    return path


def columns(eng, table):
    return {c["name"] for c in inspect(eng).get_columns(table)}


def test_old_database_gets_the_new_columns_without_losing_a_row(old_db):
    eng = make_engine(f"sqlite:///{old_db}")
    assert "network_snapshot" not in columns(eng, "runs") and "updated_at" not in columns(eng, "networks")
    assert "archived_at" not in columns(eng, "networks")
    result = ensure_schema(eng)
    assert sorted(result["added_columns"]) == ["decisions.detail", "networks.archived_at", "networks.updated_at", "runs.network_snapshot"]
    assert result["backfilled_runs"] == 1
    assert "network_snapshot" in columns(eng, "runs") and {"updated_at", "archived_at"} <= columns(eng, "networks")
    cn = sqlite3.connect(old_db)
    assert json.loads(cn.execute("SELECT metrics FROM runs WHERE id=1").fetchone()[0]) == METRICS      # untouched
    assert json.loads(cn.execute("SELECT timeseries FROM runs WHERE id=1").fetchone()[0]) == SERIES
    assert cn.execute("SELECT name, created_at FROM networks").fetchone() == ("Old network", "2026-01-02 03:04:05")
    assert cn.execute("SELECT updated_at FROM networks").fetchone() == (None,)
    assert cn.execute("SELECT reason FROM events").fetchone() == ("old event",)
    assert cn.execute("SELECT reason FROM decisions").fetchone() == ("old decision",)
    cn.close()


def test_history_from_before_snapshots_is_frozen_and_labelled_reconstructed(old_db):
    eng = make_engine(f"sqlite:///{old_db}")
    ensure_schema(eng)
    nodes, lanes = template_dicts()
    cn = sqlite3.connect(old_db)
    snap = json.loads(cn.execute("SELECT network_snapshot FROM runs WHERE id=1").fetchone()[0])
    cn.close()
    assert snap["reconstructed"] is True
    assert snap["hash"] == topology_hash(normalized_nodes(nodes), normalized_lanes(lanes))
    assert snap["scenario"]["name"] == "old scenario" and snap["scenario"]["seed"] == 7 and snap["name"] == "Old network"
    assert len(snap["nodes"]) == 10 and len(snap["lanes"]) == 9


def test_migration_is_idempotent_and_never_rewrites_an_existing_snapshot(old_db):
    eng = make_engine(f"sqlite:///{old_db}")
    ensure_schema(eng)
    cn = sqlite3.connect(old_db)
    first = cn.execute("SELECT network_snapshot FROM runs WHERE id=1").fetchone()[0]
    cn.close()
    again = ensure_schema(eng)
    assert again == {"added_columns": [], "backfilled_runs": 0}
    cn = sqlite3.connect(old_db)
    assert cn.execute("SELECT network_snapshot FROM runs WHERE id=1").fetchone()[0] == first     # byte-identical, captured_at too
    cn.close()


def test_a_fresh_database_needs_no_column_additions(tmp_path):
    eng = make_engine(f"sqlite:///{tmp_path / 'fresh.db'}")
    assert ensure_schema(eng) == {"added_columns": [], "backfilled_runs": 0}


def test_run_whose_network_or_scenario_is_missing_is_skipped_not_crashed(old_db):
    cn = sqlite3.connect(old_db)
    cn.execute("PRAGMA foreign_keys = OFF")
    cn.execute("INSERT INTO runs VALUES (2, 999, 'completed', '{}', '[]', 1.0, '2026-01-02 03:07:00')")      # orphan run
    cn.commit()
    cn.close()
    result = ensure_schema(make_engine(f"sqlite:///{old_db}"))
    assert result["backfilled_runs"] == 1                                                                      # only the valid one


def test_the_api_works_on_a_migrated_database_and_new_runs_get_real_snapshots(old_db):
    eng = make_engine(f"sqlite:///{old_db}")
    ensure_schema(eng)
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
        (net,) = c.get("/api/networks").json()
        assert (net["name"], net["scenario_count"], net["run_count"], net["ready"]) == ("Old network", 1, 1, True)
        assert net["updated_at"] == net["created_at"]                                          # old rows fall back to created_at
        old = c.get("/api/runs/1").json()
        assert old["metrics"] == METRICS and old["network"]["reconstructed"] is True
        assert c.get("/api/runs/1/events").json()[0]["reason"] == "old event"
        new = c.post("/api/scenarios/1/run").json()                                            # the old scenario still runs
        assert new["id"] == 2 and c.get("/api/runs/2").json()["network"]["reconstructed"] is False
        # editing the migrated network never touches the migrated run
        before = json.dumps(c.get("/api/runs/1").json(), sort_keys=True)
        nodes, lanes = template_dicts()
        nodes[0]["capacity"] = 1
        assert c.put("/api/networks/1", json={"name": "edited", "nodes": nodes, "lanes": lanes}).status_code == 200
        assert json.dumps(c.get("/api/runs/1").json(), sort_keys=True) == before
    finally:
        app.dependency_overrides.clear()


def test_application_startup_migrates_an_old_database(old_db, monkeypatch):
    eng = make_engine(f"sqlite:///{old_db}")
    monkeypatch.setattr(dbmod, "engine", eng)
    with TestClient(app):                                      # entering the context runs the lifespan startup
        pass
    assert "network_snapshot" in columns(eng, "runs") and "updated_at" in columns(eng, "networks")
    assert "network_id" in columns(eng, "jobs") and "snapshot" in columns(eng, "jobs")          # PC-07: the job table is created on an old database
