"""PC-07: background simulation jobs. The queue is driven synchronously (`jobs.run_all`); worker threads are tested separately."""
import threading
import time

import pytest
from sqlalchemy import func, select

from supplymind import jobs, limits
from supplymind.engine import AgentSimulation, Simulation
from supplymind.orm import DecisionRow, EventRow, Job, Network, Run
from test_run_snapshots import OUT, setup_net


@pytest.fixture(autouse=True)
def fast_heartbeat(monkeypatch):
    monkeypatch.setattr(jobs, "HEARTBEAT_SECONDS", 0.0)          # progress is written every day, cancel is noticed at once


@pytest.fixture()
def net(env):
    c, _ = env
    return c, setup_net(c)


def scenario(c, nid, engine="agent", horizon=40, seed=3, dis=None, name="s", **kw):
    r = c.post("/api/scenarios", json={"network_id": nid, "name": name, "horizon": horizon, "seed": seed,
                                       "disruptions": OUT if dis is None else dis, "policy": {"engine": engine}, **kw})
    assert r.status_code == 201, r.text
    return r.json()


def submit(c, sid, **headers):
    return c.post(f"/api/scenarios/{sid}/jobs", headers=headers)


def counts(Session):
    with Session() as db:
        return {t.__tablename__: db.scalar(select(func.count()).select_from(t)) for t in (Job, Run, EventRow, DecisionRow)}


# ---------------------------------------------------------------------------------------------------- creation and listing
def test_submitting_creates_a_queued_job_and_no_run(net, env):
    c, Session = env[0], env[1]
    _, n = net
    sid = scenario(c, n["id"])["id"]
    r = submit(c, sid)
    assert r.status_code == 201
    j = r.json()
    assert j["status"] == "queued" and j["scenario_id"] == sid and j["engine"] == "agent" and j["run_id"] is None
    assert j["horizon"] == 40 and j["network_id"] == n["id"] and j["network_hash"] and j["error"] is None
    assert j["progress"] == {"day": 0, "total": 40, "fraction": 0.0} and j["started_at"] is None and j["finished_at"] is None
    assert counts(Session)["runs"] == 0
    assert c.get(f"/api/jobs/{j['id']}").json() == j
    assert [x["id"] for x in c.get("/api/jobs").json()] == [j["id"]]
    assert c.get("/api/jobs?status=queued").json()[0]["id"] == j["id"] and c.get("/api/jobs?status=completed").json() == []
    assert c.get(f"/api/jobs?scenario_id={sid}").json()[0]["id"] == j["id"] and c.get("/api/jobs?scenario_id=999").json() == []
    assert c.get(f"/api/jobs/{j['id']}/run").status_code == 409
    assert c.get(f"/api/jobs?network_id={n['id']}").json()[0]["id"] == j["id"] and c.get("/api/jobs?network_id=999").json() == []


def test_invalid_submissions(net, env):
    c, Session = env[0], env[1]
    _, n = net
    assert submit(c, 999).status_code == 404
    assert c.get("/api/jobs/999").status_code == 404 and c.post("/api/jobs/999/cancel").status_code == 404
    assert c.get("/api/jobs/99999999999999999999").status_code == 404 or c.get("/api/jobs/99999999999999999999").status_code == 422
    assert c.get("/api/jobs?status=bogus").status_code == 422 and c.get("/api/jobs?limit=0").status_code == 422
    sid = scenario(c, n["id"])["id"]
    r = c.put(f"/api/networks/{n['id']}", json={"name": "draft", "description": "", "nodes": n["nodes"], "lanes": [l for l in n["lanes"] if l["target"] != "W1"],
                                                  "allow_incomplete": True})
    assert r.status_code == 200, r.text
    r = submit(c, sid)                                                    # a network edited into an unrunnable draft cannot be submitted
    assert r.status_code in (409, 422), r.text
    assert counts(Session)["jobs"] == 0


def test_a_job_larger_than_the_job_budget_is_refused(net, monkeypatch):
    c, n = net
    sid = scenario(c, n["id"], horizon=101)["id"]
    monkeypatch.setattr(limits, "MAX_JOB_LANE_DAYS", 9 * 100)
    r = submit(c, sid)
    assert r.status_code == 422 and "too large even for a background job" in str(r.json())


def test_the_number_of_active_jobs_is_bounded(net, monkeypatch):
    c, n = net
    monkeypatch.setattr(limits, "MAX_ACTIVE_JOBS", 2)
    ids = [scenario(c, n["id"], seed=i, name=f"s{i}")["id"] for i in range(3)]
    assert submit(c, ids[0]).status_code == 201 and submit(c, ids[1]).status_code == 201
    r = submit(c, ids[2])
    assert r.status_code == 429 and "too many jobs" in str(r.json())


# ---------------------------------------------------------------------------------------------------- execution, both engines
@pytest.mark.parametrize("engine", ["legacy", "agent"])
def test_a_job_produces_exactly_the_run_a_synchronous_run_produces(net, env, engine):
    c, Session = env[0], env[1]
    _, n = net
    sid = scenario(c, n["id"], engine=engine)["id"]
    sync = c.post(f"/api/scenarios/{sid}/run").json()
    j = submit(c, sid).json()
    assert jobs.run_all(Session) == 1
    done = c.get(f"/api/jobs/{j['id']}").json()
    assert done["status"] == "completed" and done["run_id"] and done["finished_at"] and done["started_at"] and done["attempts"] == 1
    assert done["progress"] == {"day": 40, "total": 40, "fraction": 1.0} and done["error"] is None and done["engine"] == engine
    run = c.get(f"/api/runs/{done['run_id']}").json()
    assert c.get(f"/api/jobs/{j['id']}/run").json() == run
    assert run["metrics"] == sync["metrics"] and run["timeseries"] == sync["timeseries"] and run["network_hash"] == sync["network_hash"]
    assert run["scenario"] == sync["scenario"] and run["network"]["nodes"] == sync["network"]["nodes"]
    # events and (agent) decision traces are identical, and complete
    ev = lambda rid: c.get(f"/api/runs/{rid}/events?limit=1000").json()
    assert ev(done["run_id"]) == ev(sync["id"])
    d1, d2 = c.get(f"/api/runs/{done['run_id']}/decisions").json(), c.get(f"/api/runs/{sync['id']}/decisions").json()
    assert d1 == d2
    if engine == "agent":
        assert d1["total"] > 0
    assert [r["id"] for r in c.get("/api/runs").json()][:2] == [done["run_id"], sync["id"]]          # normal run history
    assert c.post("/api/compare", json={"run_ids": [sync["id"], done["run_id"]]}).status_code == 200


def test_status_and_progress_are_persisted_while_the_job_runs(net, env, monkeypatch):
    c, Session = env[0], env[1]
    _, n = net
    sid = scenario(c, n["id"], horizon=30)["id"]
    jid = submit(c, sid).json()["id"]
    seen = []
    real = AgentSimulation.run

    def spy(self, progress=None):
        def watch(done, total):
            progress(done, total)
            with Session() as db:
                j = db.get(Job, jid)
                seen.append((j.status, j.progress_day, j.heartbeat_at is not None, j.run_id))
        return real(self, watch)
    monkeypatch.setattr(AgentSimulation, "run", spy)
    jobs.run_all(Session)
    assert [s[0] for s in seen] == ["running"] * 30 and [s[1] for s in seen] == list(range(1, 31)) and all(s[2] for s in seen)
    assert all(s[3] is None for s in seen)                                  # no result is visible before the job completes
    assert c.get(f"/api/jobs/{jid}").json()["status"] == "completed"


# ---------------------------------------------------------------------------------------------------- snapshot integrity
@pytest.mark.parametrize("engine", ["legacy", "agent"])
def test_editing_the_network_after_submission_does_not_change_the_run(net, env, engine):
    c, Session = env[0], env[1]
    _, n = net
    sid = scenario(c, n["id"], engine=engine)["id"]
    expected = c.post(f"/api/scenarios/{sid}/run").json()
    j = submit(c, sid).json()
    nodes = [dict(x) for x in n["nodes"]]
    for x in nodes:
        if x["type"] == "retailer":
            x["demand_mean"] = x["demand_mean"] * 5                     # a very different network
        if x["type"] == "manufacturer":
            x["capacity"] = 1
    r = c.put(f"/api/networks/{n['id']}", json={"name": "Edited", "description": "", "nodes": nodes, "lanes": n["lanes"]})
    assert r.status_code == 200, r.text
    jobs.run_all(Session)
    done = c.get(f"/api/jobs/{j['id']}").json()
    run = c.get(f"/api/runs/{done['run_id']}").json()
    assert run["metrics"] == expected["metrics"] and run["network_hash"] == expected["network_hash"]
    assert run["network"]["name"] == "Original" and run["network"]["nodes"] == expected["network"]["nodes"]
    # a job submitted NOW sees the edit
    j2 = submit(c, sid).json()
    jobs.run_all(Session)
    run2 = c.get(f"/api/runs/{c.get(f'/api/jobs/{j2['id']}').json()['run_id']}").json()
    assert run2["network_hash"] != run["network_hash"] and run2["network"]["name"] == "Edited"


def test_a_network_with_a_pending_job_cannot_be_deleted_and_an_archived_one_still_finishes(net, env):
    c, Session = env[0], env[1]
    _, n = net
    sid = scenario(c, n["id"])["id"]
    c.post(f"/api/scenarios/{sid}/run")                                 # gives the network history, so deleting archives it
    j = submit(c, sid).json()
    assert c.delete(f"/api/networks/{n['id']}").status_code == 409     # pending job
    c.post(f"/api/jobs/{j['id']}/cancel")
    assert c.delete(f"/api/networks/{n['id']}").status_code == 200     # now archived
    j2 = c.post(f"/api/jobs/{j['id']}/retry")                           # retry runs from the stored snapshot
    assert j2.status_code == 201
    jobs.run_all(Session)
    assert c.get(f"/api/jobs/{j2.json()['id']}").json()["status"] == "completed"
    assert submit(c, sid).status_code == 409                            # archived networks accept no new submissions


def test_deleting_a_network_without_history_removes_its_finished_jobs(net, env):
    c, Session = env[0], env[1]
    _, n = net
    jid = submit(c, scenario(c, n["id"])["id"]).json()["id"]
    c.post(f"/api/jobs/{jid}/cancel")                                    # cancelled: no run, so no history
    assert c.delete(f"/api/networks/{n['id']}").status_code == 204
    assert counts(Session)["jobs"] == 0 and c.get(f"/api/jobs?network_id={n['id']}").json() == []   # a new network reusing the id shows none


def test_the_job_snapshot_is_what_the_run_stores(net, env):
    c, Session = env[0], env[1]
    _, n = net
    sid = scenario(c, n["id"])["id"]
    jid = submit(c, sid).json()["id"]
    with Session() as db:
        frozen = db.get(Job, jid).snapshot
    jobs.run_all(Session)
    with Session() as db:
        run = db.get(Run, db.get(Job, jid).run_id)
        assert run.network_snapshot == frozen and db.get(Job, jid).snapshot == frozen
        assert db.get(Network, n["id"]).nodes is not None


# ---------------------------------------------------------------------------------------------------- duplicates and idempotency
def test_an_equivalent_active_job_is_returned_instead_of_a_duplicate(net, env):
    c, Session = env[0], env[1]
    _, n = net
    sid = scenario(c, n["id"])["id"]
    a = submit(c, sid)
    b = submit(c, sid)
    assert a.status_code == 201 and b.status_code == 200 and b.json()["id"] == a.json()["id"] and b.json()["deduplicated"] is True
    assert counts(Session)["jobs"] == 1
    jobs.run_all(Session)
    assert submit(c, sid).status_code == 201                            # once finished, a new run of the scenario is allowed
    assert counts(Session)["jobs"] == 2


def test_an_idempotency_key_returns_the_same_job_even_after_it_finished(net, env):
    c, Session = env[0], env[1]
    _, n = net
    s1, s2 = scenario(c, n["id"])["id"], scenario(c, n["id"], seed=9, name="other")["id"]
    a = submit(c, s1, **{"Idempotency-Key": "abc"})
    jobs.run_all(Session)
    b = submit(c, s1, **{"Idempotency-Key": "abc"})
    assert a.status_code == 201 and b.status_code == 200 and b.json()["id"] == a.json()["id"] and b.json()["status"] == "completed"
    assert submit(c, s2, **{"Idempotency-Key": "abc"}).status_code == 409
    assert counts(Session)["jobs"] == 1 and counts(Session)["runs"] == 1


def test_a_job_is_executed_by_exactly_one_worker_even_under_a_race(tmp_path, monkeypatch):
    """Two real threads claim from a file database: each queued job is claimed once."""
    from supplymind import db as dbmod
    from sqlalchemy.orm import sessionmaker
    eng = dbmod.make_engine(f"sqlite:///{tmp_path / 'race.db'}")
    dbmod.Base.metadata.create_all(eng)
    SF = sessionmaker(bind=eng, expire_on_commit=False)
    with SF() as db:
        for i in range(12):
            db.add(Job(scenario_id=i + 1, engine="agent", snapshot={}, work=1))
        db.commit()
    got, lock = [], threading.Lock()

    def worker(name):
        while (jid := jobs.claim_next(SF, name)) is not None:
            with lock:
                got.append(jid)
    ts = [threading.Thread(target=worker, args=(f"w{i}",)) for i in range(4)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sorted(got) == list(range(1, 13))                                    # every job claimed, none twice
    with SF() as db:
        assert {j.attempts for j in db.scalars(select(Job))} == {1}


def test_a_job_that_is_not_owned_by_the_caller_is_not_executed(net, env):
    c, Session = env[0], env[1]
    _, n = net
    jid = submit(c, scenario(c, n["id"])["id"]).json()["id"]
    assert jobs.execute(Session, jid, "someone") == "skipped"                   # still queued: nothing claimed it
    assert jobs.claim_next(Session, "w1") == jid and jobs.claim_next(Session, "w2") is None
    assert jobs.execute(Session, jid, "w2") == "skipped"                        # claimed by w1
    assert counts(Session)["runs"] == 0


# ---------------------------------------------------------------------------------------------------- failure handling
def test_a_failing_simulation_marks_the_job_failed_without_partial_results(net, env, monkeypatch):
    c, Session = env[0], env[1]
    _, n = net
    jid = submit(c, scenario(c, n["id"])["id"]).json()["id"]
    monkeypatch.setattr(AgentSimulation, "run", lambda self, progress=None: (_ for _ in ()).throw(RuntimeError("boom: secret")))
    jobs.run_all(Session)
    j = c.get(f"/api/jobs/{jid}").json()
    assert j["status"] == "failed" and j["run_id"] is None and j["finished_at"]
    assert j["error"]["code"] == "internal_error" and j["error"]["error_id"]
    assert "secret" not in str(j)
    assert counts(Session)["runs"] == 0 and counts(Session)["events"] == 0
    assert c.get(f"/api/jobs/{jid}/run").status_code == 409


def test_an_engine_rejection_is_reported_with_its_message(net, env, monkeypatch):
    c, Session = env[0], env[1]
    _, n = net
    jid = submit(c, scenario(c, n["id"])["id"]).json()["id"]
    monkeypatch.setattr(AgentSimulation, "run", lambda self, progress=None: (_ for _ in ()).throw(ValueError("lane a->b is broken")))
    jobs.run_all(Session)
    assert c.get(f"/api/jobs/{jid}").json()["error"] == {"code": "invalid_configuration", "message": "lane a->b is broken"}


def test_a_storage_failure_leaves_no_partial_run_events_or_decisions(net, env, monkeypatch):
    c, Session = env[0], env[1]
    _, n = net
    jid = submit(c, scenario(c, n["id"])["id"]).json()["id"]
    real = AgentSimulation.run

    def broken(self, progress=None):
        res = real(self, progress)
        res["decisions"] = [{"day": 0, "agent": "x", "kind": "k", "reason": None}] + res["decisions"]    # NOT NULL violation after the run is flushed
        res["events"] = res["events"] + [{"day": 0}]
        return res
    monkeypatch.setattr(AgentSimulation, "run", broken)
    jobs.run_all(Session)
    j = c.get(f"/api/jobs/{jid}").json()
    assert j["status"] == "failed" and j["error"]["code"] == "storage_error" and j["run_id"] is None
    assert counts(Session) == {"jobs": 1, "runs": 0, "events": 0, "decisions": 0}


def test_a_failed_job_can_be_retried_from_its_snapshot(net, env, monkeypatch):
    c, Session = env[0], env[1]
    _, n = net
    sid = scenario(c, n["id"])["id"]
    jid = submit(c, sid).json()["id"]
    with monkeypatch.context() as m:
        m.setattr(AgentSimulation, "run", lambda self, progress=None: (_ for _ in ()).throw(RuntimeError("x")))
        jobs.run_all(Session)
    assert c.post(f"/api/jobs/{jid}/retry").status_code == 201
    r = c.get("/api/jobs").json()[0]
    assert r["retry_of"] == jid and r["status"] == "queued" and r["id"] != jid
    jobs.run_all(Session)
    assert c.get(f"/api/jobs/{r['id']}").json()["status"] == "completed"
    assert c.get(f"/api/jobs/{jid}").json()["status"] == "failed"               # the failure stays on record
    assert c.post(f"/api/jobs/{r['id']}/retry").status_code == 409              # completed jobs are not retried


# ---------------------------------------------------------------------------------------------------- cancellation
def test_a_queued_job_can_be_cancelled_and_is_never_executed(net, env):
    c, Session = env[0], env[1]
    _, n = net
    jid = submit(c, scenario(c, n["id"])["id"]).json()["id"]
    r = c.post(f"/api/jobs/{jid}/cancel")
    assert r.status_code == 200 and r.json()["status"] == "cancelled" and r.json()["finished_at"]
    assert jobs.run_all(Session) == 0 and counts(Session)["runs"] == 0
    assert c.post(f"/api/jobs/{jid}/cancel").status_code == 409
    assert c.post(f"/api/jobs/{jid}/retry").status_code == 201                  # a cancelled job can be submitted again


def test_a_running_job_is_cancelled_cooperatively_and_leaves_no_run(net, env, monkeypatch):
    c, Session = env[0], env[1]
    _, n = net
    jid = submit(c, scenario(c, n["id"], horizon=50)["id"]).json()["id"]
    real = Simulation.run
    real_agent = AgentSimulation.run

    def cancelling(self, progress=None):
        def watch(done, total):
            if done == 10:
                assert c.post(f"/api/jobs/{jid}/cancel").json()["cancel_requested"] is True      # mid-run
            progress(done, total)
        return real_agent(self, watch)
    monkeypatch.setattr(AgentSimulation, "run", cancelling)
    jobs.run_all(Session)
    j = c.get(f"/api/jobs/{jid}").json()
    assert j["status"] == "cancelled" and j["run_id"] is None and j["progress"]["day"] < 50 and j["error"]["code"] == "cancelled"
    assert counts(Session)["runs"] == 0 and counts(Session)["events"] == 0


def test_a_cancel_that_arrives_after_the_last_day_still_wins(net, env, monkeypatch):
    c, Session = env[0], env[1]
    _, n = net
    jid = submit(c, scenario(c, n["id"], horizon=20)["id"]).json()["id"]
    real = AgentSimulation.run

    def late(self, progress=None):
        res = real(self, progress)
        c.post(f"/api/jobs/{jid}/cancel")                                       # after the progress callback saw the final day
        return res
    monkeypatch.setattr(AgentSimulation, "run", late)
    jobs.run_all(Session)
    assert c.get(f"/api/jobs/{jid}").json()["status"] == "cancelled" and counts(Session)["runs"] == 0


# ---------------------------------------------------------------------------------------------------- restart, stale workers, threads
def test_jobs_left_running_by_a_dead_process_are_failed_not_completed(net, env):
    c, Session = env[0], env[1]
    _, n = net
    a = submit(c, scenario(c, n["id"])["id"]).json()["id"]
    b = submit(c, scenario(c, n["id"], seed=8, name="b")["id"]).json()["id"]
    assert jobs.claim_next(Session, "old-process") == a                          # a is running when the "process dies"
    assert jobs.fail_interrupted(Session) == 1                                  # the restart
    ja, jb = c.get(f"/api/jobs/{a}").json(), c.get(f"/api/jobs/{b}").json()
    assert ja["status"] == "failed" and ja["error"]["code"] == "interrupted" and ja["run_id"] is None and ja["finished_at"]
    assert jb["status"] == "queued"                                              # queued work survives and is picked up
    jobs.run_all(Session)
    assert c.get(f"/api/jobs/{b}").json()["status"] == "completed"
    assert c.get(f"/api/jobs/{a}").json()["status"] == "failed"
    assert c.post(f"/api/jobs/{a}/retry").status_code == 201


def test_the_restart_through_the_application_lifespan(tmp_path, monkeypatch):
    """A real restart: a job running in the old process is failed when the new one starts; queued jobs then run on real worker threads."""
    from fastapi.testclient import TestClient
    from supplymind import db as dbmod, main
    from conftest import network_body
    monkeypatch.setenv("SUPPLYMIND_WORKERS", "0")
    eng = dbmod.make_engine(f"sqlite:///{tmp_path / 'restart.db'}")
    monkeypatch.setattr(dbmod, "engine", eng)
    from sqlalchemy.orm import sessionmaker as _sm
    _SF = _sm(bind=eng, expire_on_commit=False)

    def _db():
        with _SF() as s:
            yield s
    main.app.dependency_overrides[dbmod.get_db] = _db
    with TestClient(main.app) as c:                                              # first process
        nid = c.post("/api/networks", json=network_body()).json()["id"]
        sid = c.post("/api/scenarios", json={"network_id": nid, "name": "s", "horizon": 20, "seed": 1}).json()["id"]
        a = c.post(f"/api/scenarios/{sid}/jobs").json()["id"]
        from sqlalchemy.orm import sessionmaker
        SF = sessionmaker(bind=eng, expire_on_commit=False)
        assert jobs.claim_next(SF, "first-process") == a                         # running, then the process "dies"
    monkeypatch.setenv("SUPPLYMIND_WORKERS", "2")
    with TestClient(main.app) as c:                                              # second process
        j = c.get(f"/api/jobs/{a}").json()
        assert j["status"] == "failed" and j["error"]["code"] == "interrupted" and j["run_id"] is None
        r = c.post(f"/api/jobs/{a}/retry")
        assert r.status_code == 201
        deadline = time.time() + 30
        while time.time() < deadline and c.get(f"/api/jobs/{r.json()['id']}").json()["status"] not in jobs.TERMINAL:
            time.sleep(0.1)
        done = c.get(f"/api/jobs/{r.json()['id']}").json()
        assert done["status"] == "completed" and c.get(f"/api/runs/{done['run_id']}").status_code == 200
    main.app.dependency_overrides.clear()


def test_a_worker_that_stops_heartbeating_is_swept_and_cannot_complete_the_job(net, env):
    c, Session = env[0], env[1]
    _, n = net
    jid = submit(c, scenario(c, n["id"])["id"]).json()["id"]
    assert jobs.claim_next(Session, "hung") == jid
    assert jobs.sweep_stale(Session, stale_after=3600) == 0                      # fresh heartbeat: untouched
    time.sleep(0.01)
    assert jobs.sweep_stale(Session, stale_after=0) == 1
    assert c.get(f"/api/jobs/{jid}").json()["error"]["code"] == "stalled"
    assert jobs.execute(Session, jid, "hung") == "skipped"                       # it wakes up too late: nothing is written
    assert counts(Session)["runs"] == 0 and c.get(f"/api/jobs/{jid}").json()["status"] == "failed"


def test_a_slow_worker_whose_job_was_swept_writes_nothing(net, env, monkeypatch):
    c, Session = env[0], env[1]
    _, n = net
    jid = submit(c, scenario(c, n["id"], horizon=20)["id"]).json()["id"]
    real = AgentSimulation.run

    def swept_midway(self, progress=None):
        def watch(done, total):
            if done == 5:
                jobs.sweep_stale(Session, stale_after=0)
            progress(done, total)
        return real(self, watch)
    monkeypatch.setattr(AgentSimulation, "run", swept_midway)
    assert jobs.run_all(Session) == 1
    j = c.get(f"/api/jobs/{jid}").json()
    assert j["status"] == "failed" and j["error"]["code"] == "stalled" and counts(Session)["runs"] == 0


def test_real_worker_threads_run_queued_jobs(tmp_path):
    from supplymind import db as dbmod
    from sqlalchemy.orm import sessionmaker
    from supplymind.orm import Network, Scenario
    from supplymind.snapshots import build_snapshot
    from conftest import network_body
    eng = dbmod.make_engine(f"sqlite:///{tmp_path / 'w.db'}")
    dbmod.Base.metadata.create_all(eng)
    SF = sessionmaker(bind=eng, expire_on_commit=False)
    with SF() as db:
        b = network_body()
        nw = Network(name="n", description="", nodes=b["nodes"], lanes=b["lanes"])
        db.add(nw)
        db.flush()
        ids = []
        for i, engine in enumerate(["agent", "legacy", "agent", "legacy"]):
            sc = Scenario(network_id=nw.id, name=f"s{i}", horizon=30, seed=i, disruptions=[], policy={"engine": engine})
            db.add(sc)
            db.flush()
            j = jobs.create_job(db, sc.id, build_snapshot(nw, sc))
            ids.append(j.id)
    w = jobs.Workers(SF, 3)
    w.start()
    try:
        deadline = time.time() + 60
        while time.time() < deadline:
            with SF() as db:
                if all(db.get(Job, i).status in jobs.TERMINAL for i in ids):
                    break
            time.sleep(0.1)
    finally:
        w.shutdown()
    with SF() as db:
        rows = [db.get(Job, i) for i in ids]
        assert [r.status for r in rows] == ["completed"] * 4 and len({r.run_id for r in rows}) == 4 and {r.attempts for r in rows} == {1}
        assert db.scalar(select(func.count()).select_from(Run)) == 4


def test_listing_and_polling_do_not_return_the_snapshot_but_a_job_is_compact(net):
    c, n = net
    j = submit(c, scenario(c, n["id"])["id"]).json()
    assert "network" not in j and "snapshot" not in j


def test_published_limits_include_the_job_budgets(env):
    c, _ = env
    d = c.get("/api/limits").json()
    assert d["max_lane_days_per_job"] == limits.MAX_JOB_LANE_DAYS and d["max_active_jobs"] == limits.MAX_ACTIVE_JOBS
