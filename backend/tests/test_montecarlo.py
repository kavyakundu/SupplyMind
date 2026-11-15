"""PC-08: Monte-Carlo batches and paired-baseline experiments. Trials are driven synchronously (`montecarlo.run_all_trials`)."""
import math
import threading
import time

import pytest
from sqlalchemy import func, select

from supplymind import jobs, limits, mcstats, montecarlo
from supplymind.engine import AgentSimulation, Disruption, LaneSpec, NodeSpec, Simulation, TEMPLATES
from supplymind.orm import Batch, BatchTrial, Job
from test_run_snapshots import setup_net

OUTAGE_ALL = [{"type": "supplier_outage", "start": 10, "duration": 25, "target": None, "magnitude": 1.0, "ramp": 0}]
SPIKE = [{"type": "demand_spike", "start": 10, "duration": 10, "target": None, "magnitude": 3.0, "ramp": 0}]


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(jobs, "HEARTBEAT_SECONDS", 0.0)


@pytest.fixture()
def net(env):
    c, _ = env
    return c, setup_net(c)


def scenario(c, nid, engine="agent", horizon=40, seed=3, dis=None, **kw):
    r = c.post("/api/scenarios", json={"network_id": nid, "name": "mc", "horizon": horizon, "seed": seed, "disruptions": OUTAGE_ALL if dis is None else dis,
                                       "policy": {"engine": engine}, **kw})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def batch(c, sid, **body):
    r = c.post(f"/api/scenarios/{sid}/batches", json=body)
    assert r.status_code in (200, 201), r.text
    return r.json()


def trials(c, bid, **q):
    return c.get(f"/api/batches/{bid}/trials", params=q).json()


def direct(nodes, lanes, engine, horizon, seed, dis, policy=None):
    cls = AgentSimulation if engine == "agent" else Simulation
    return cls([NodeSpec.from_dict(n) for n in nodes], [LaneSpec.from_dict(l) for l in lanes], horizon, seed,
               [Disruption.from_dict(d) for d in dis], {"engine": engine, **(policy or {})}).run()


def tpl():
    t = TEMPLATES["four_tier"]()
    return t["nodes"], t["lanes"]


# ---------------------------------------------------------------------------------------------------- design and validation
def test_a_batch_has_one_queued_trial_per_seed_and_a_frozen_design(net, env):
    c, Session = env[0], env[1]
    _, n = net
    sid = scenario(c, n["id"])
    b = batch(c, sid, mode="paired", trials=5, base_seed=100)
    assert b["status"] == "queued" and b["mode"] == "paired" and b["n_trials"] == 5 and b["seed_strategy"] == "sequential" and b["base_seed"] == 100
    assert b["progress"]["queued"] == 5 and b["progress"]["fraction"] == 0.0 and b["engines"] == {"treatment": "agent", "baseline": "agent"}
    assert b["arms"]["treatment"]["disruptions"] == OUTAGE_ALL and b["arms"]["baseline"]["disruptions"] == []          # baseline default: no disruption
    assert b["arms"]["baseline"]["policy"] == b["arms"]["treatment"]["policy"] and b["arms"]["baseline"]["horizon"] == 40
    ts = trials(c, b["id"])
    assert [(t["idx"], t["seed"], t["status"]) for t in ts] == [(i, 100 + i, "queued") for i in range(5)]
    assert c.get(f"/api/batches/{b['id']}").json()["results"]["trials_completed"] == 0
    assert [x["id"] for x in c.get("/api/batches").json()] == [b["id"]] and c.get("/api/batches?status=running").json() == []
    assert c.get(f"/api/batches?network_id={n['id']}").json()[0]["id"] == b["id"] and c.get("/api/batches?scenario_id=99").json() == []


def test_seed_strategies(net):
    c, n = net
    sid = scenario(c, n["id"], seed=7)
    assert [t["seed"] for t in trials(c, batch(c, sid, trials=3)["id"])] == [7, 8, 9]                                      # default base: scenario seed
    assert [t["seed"] for t in trials(c, batch(c, sid, trials=3, seed_strategy="explicit", seeds=[5, -3, 99])["id"])] == [5, -3, 99]
    for body, text in [({"trials": 3, "seed_strategy": "explicit", "seeds": [1, 1, 2]}, "distinct"),
                       ({"trials": 3, "seed_strategy": "explicit", "seeds": [1, 2]}, "exactly 3 seeds"),
                       ({"trials": 3, "seed_strategy": "explicit"}, "exactly 3 seeds"),
                       ({"trials": 3, "seed_strategy": "explicit", "seeds": [1, 2, 2**31]}, "between"),
                       ({"trials": 5, "base_seed": limits.SEED_MAX - 2}, "exceeds the largest seed")]:
        r = c.post(f"/api/scenarios/{sid}/batches", json=body)
        assert r.status_code == 422 and text in str(r.json()), (body, r.text)


def test_invalid_experiments_are_refused_with_reasons(net, env, monkeypatch):
    c, Session = env[0], env[1]
    _, n = net
    sid = scenario(c, n["id"])
    url = f"/api/scenarios/{sid}/batches"
    assert c.post("/api/scenarios/999/batches", json={}).status_code == 404
    for body, text in [({"trials": 0}, "trials"), ({"trials": limits.MAX_TRIALS + 1}, "trials"), ({"confidence": 0.3}, "confidence"),
                       ({"confidence": 1.0}, "confidence"), ({"mode": "x"}, "mode"), ({"seed_strategy": "random"}, "seed_strategy"),
                       ({"mode": "monte_carlo", "baseline": {}}, "only makes sense for mode 'paired'"),
                       ({"mode": "paired", "baseline": {"disruptions": OUTAGE_ALL}}, "identical"),
                       ({"mode": "paired", "treatment": {"policy": {"engine": "quantum"}}}, "treatment"),
                       ({"mode": "paired", "baseline": {"policy": {"nope": 1}}}, "unknown policy key"),
                       ({"mode": "paired", "treatment": {"disruptions": [{"type": "supplier_outage", "start": 500, "duration": 5, "target": "S1", "magnitude": 1}]}}, "after the end of the 40-day horizon")]:
        r = c.post(url, json=body)
        assert r.status_code == 422, (body, r.status_code, r.text[:200])
        assert text in str(r.json()), (body, r.text[:300])
    monkeypatch.setattr(limits, "MAX_BATCH_LANE_DAYS", 100)
    r = c.post(url, json={"trials": 5, "mode": "paired"})
    assert r.status_code == 422 and "too large" in str(r.json())
    monkeypatch.setattr(limits, "MAX_BATCH_LANE_DAYS", 10**9)
    monkeypatch.setattr(limits, "MAX_ACTIVE_BATCHES", 1)
    batch(c, sid, trials=2)
    r = c.post(url, json={"trials": 2})
    assert r.status_code == 429 and "too many" in str(r.json())
    with Session() as db:
        assert db.scalar(select(func.count()).select_from(Batch)) == 1


def test_idempotency_key_returns_the_same_batch(net, env):
    c, Session = env[0], env[1]
    _, n = net
    sid = scenario(c, n["id"])
    a = c.post(f"/api/scenarios/{sid}/batches", json={"trials": 2}, headers={"Idempotency-Key": "k1"})
    b = c.post(f"/api/scenarios/{sid}/batches", json={"trials": 2}, headers={"Idempotency-Key": "k1"})
    assert a.status_code == 201 and b.status_code == 200 and a.json()["id"] == b.json()["id"]
    other = scenario(c, n["id"], seed=9)
    assert c.post(f"/api/scenarios/{other}/batches", json={}, headers={"Idempotency-Key": "k1"}).status_code == 409
    with Session() as db:
        assert db.scalar(select(func.count()).select_from(BatchTrial)) == 2


# ---------------------------------------------------------------------------------------------------- reproducibility, both engines
@pytest.mark.parametrize("engine", ["legacy", "agent"])
def test_every_trial_is_an_ordinary_run_with_its_seed(net, env, engine):
    """A trial's stored summary equals the summary of the same scenario run on its own with that seed (both arms, both engines)."""
    c, Session = env[0], env[1]
    _, n = net
    sid = scenario(c, n["id"], engine=engine)
    b = batch(c, sid, mode="paired", trials=3, base_seed=40)
    assert montecarlo.run_all_trials(Session) == 3
    assert c.get(f"/api/batches/{b['id']}").json()["status"] == "completed"
    for t in trials(c, b["id"]):
        assert t["status"] == "completed" and t["attempts"] == 1 and t["duration_ms"] > 0 and t["error"] is None
        for arm, dis in (("treatment", OUTAGE_ALL), ("baseline", [])):
            alone = c.post("/api/scenarios", json={"network_id": n["id"], "name": "alone", "horizon": 40, "seed": t["seed"], "disruptions": dis,
                                                   "policy": {"engine": engine}}).json()["id"]
            run = c.post(f"/api/scenarios/{alone}/run").json()
            assert t["result"][arm] == montecarlo.summarize(run["metrics"], 40, run["timeseries"]), (engine, arm, t["seed"])


@pytest.mark.parametrize("engine", ["legacy", "agent"])
def test_the_same_design_gives_identical_results_independent_of_execution_order(net, env, engine):
    c, Session = env[0], env[1]
    _, n = net
    sid = scenario(c, n["id"], engine=engine)
    b1 = batch(c, sid, mode="paired", trials=4, base_seed=1)
    montecarlo.run_all_trials(Session)
    b2 = batch(c, sid, mode="paired", trials=4, base_seed=1)
    # run the second batch's trials in reverse order, interleaved with an ordinary job: no shared state may leak between trials
    jid = c.post(f"/api/scenarios/{sid}/jobs").json()["id"]
    with Session() as db:
        order = list(db.scalars(select(BatchTrial.id).where(BatchTrial.batch_id == b2["id"]).order_by(BatchTrial.idx.desc())))
    for tid in order:
        from sqlalchemy import update
        with Session() as db:                                                  # claim exactly this trial
            db.execute(update(BatchTrial).where(BatchTrial.id == tid).values(status="running", worker_id="x", attempts=1))
            db.commit()
        montecarlo.execute_trial(Session, tid, "x")
        jobs.run_one(Session)
    r1, r2 = [[t["result"] for t in trials(c, b["id"])] for b in (b1, b2)]
    assert r1 == r2 and c.get(f"/api/jobs/{jid}").json()["status"] == "completed"


def test_different_trials_explore_different_random_conditions():
    nodes, lanes = tpl()
    series = {s: [r["demand"] for r in direct(nodes, lanes, "agent", 60, s, [])["timeseries"]] for s in (1, 2, 3, 4)}
    assert len({tuple(v) for v in series.values()}) == 4                           # no two seeds share a demand stream
    def corr(a, b):
        ma, mb = sum(a) / len(a), sum(b) / len(b)
        cov = sum((x - ma) * (y - mb) for x, y in zip(a, b))
        return cov / math.sqrt(sum((x - ma) ** 2 for x in a) * sum((y - mb) ** 2 for y in b))
    for a in (1, 2, 3):
        for b in (2, 3, 4):
            if a < b:
                assert abs(corr(series[a], series[b])) < 0.5, (a, b)               # neighbouring seeds are not correlated streams


# ---------------------------------------------------------------------------------------------------- paired baseline: what is matched
@pytest.mark.parametrize("engine", ["legacy", "agent"])
def test_demand_is_identical_in_baseline_and_outage_treatment_for_the_same_seed(engine):
    nodes, lanes = tpl()
    for seed in (1, 2, 3):
        base = direct(nodes, lanes, engine, 50, seed, [])
        treat = direct(nodes, lanes, engine, 50, seed, OUTAGE_ALL)
        assert [r["demand"] for r in base["timeseries"]] == [r["demand"] for r in treat["timeseries"]]
        assert base["metrics"]["total_demand"] == treat["metrics"]["total_demand"]
        assert base["metrics"]["fill_rate"] > treat["metrics"]["fill_rate"]                # and the intervention is what differs


@pytest.mark.parametrize("engine", ["legacy", "agent"])
def test_a_demand_spike_changes_the_mean_but_not_the_underlying_random_draw(engine):
    nodes, lanes = tpl()
    base = direct(nodes, lanes, engine, 40, 5, [])["timeseries"]
    spike = direct(nodes, lanes, engine, 40, 5, SPIKE)["timeseries"]
    for day, (b, s) in enumerate(zip(base, spike)):
        if 10 <= day < 20:
            assert s["demand"] >= b["demand"]                                      # coupled (same uniform, larger mean) ...
        else:
            assert s["demand"] == b["demand"]                                      # ... identical outside the spike
    assert sum(s["demand"] for s in spike[10:20]) > 2 * sum(b["demand"] for b in base[10:20])        # and genuinely larger inside it


def test_the_two_engines_do_not_share_demand_streams_and_the_batch_says_so(net, env):
    """Limitation, verified: legacy and agent key their random draws differently, so a cross-engine pair is not a matched pair."""
    nodes, lanes = tpl()
    a = [r["demand"] for r in direct(nodes, lanes, "agent", 40, 1, [])["timeseries"]]
    l = [r["demand"] for r in direct(nodes, lanes, "legacy", 40, 1, [])["timeseries"]]
    assert a != l
    c, Session = env[0], env[1]
    _, n = net
    sid = scenario(c, n["id"], engine="agent", dis=[])
    b = batch(c, sid, mode="paired", trials=3, treatment={"policy": {"engine": "legacy"}})
    montecarlo.run_all_trials(Session)
    res = c.get(f"/api/batches/{b['id']}").json()
    assert res["engines"] == {"treatment": "legacy", "baseline": "agent"}
    text = " ".join(res["warnings"])
    assert "DIFFERENT ENGINES" in text and "NOT matched" in text
    pc = res["results"]["pairing_check"]
    assert pc["engines_differ"] is True and pc["identical_total_demand"] < pc["pairs"]
    assert any("pairing assumption is not fully met" in w for w in res["results"]["warnings"])


def test_a_same_engine_paired_batch_reports_matched_demand_and_a_negative_effect(net, env):
    c, Session = env[0], env[1]
    _, n = net
    sid = scenario(c, n["id"])
    b = batch(c, sid, mode="paired", trials=8, base_seed=1)
    montecarlo.run_all_trials(Session)
    r = c.get(f"/api/batches/{b['id']}").json()["results"]
    assert r["trials_completed"] == 8 and r["partial"] is False and r["pairing_check"]["identical_total_demand"] == 8
    assert r["pairing_check"]["max_abs_demand_difference"] == 0 and r["pairing_check"]["engines_differ"] is False
    fill = r["metrics"]["fill_rate"]
    assert fill["baseline"]["mean"] > fill["treatment"]["mean"] and fill["paired"]["diff"]["mean"] < 0
    assert fill["paired"]["worse"] == 8 and fill["paired"]["fraction_better"] == 0.0
    d = fill["paired"]["diff"]
    assert d["mean"] == pytest.approx(fill["treatment"]["mean"] - fill["baseline"]["mean"]) and d["ci"]["high"] < 0       # whole interval below zero
    lost = r["metrics"]["lost_sales"]["paired"]
    assert lost["higher_is_better"] is False and lost["diff"]["mean"] > 0 and lost["worse"] == 8                         # more lost sales is worse
    inv = r["metrics"]["avg_inventory"]["paired"]
    assert inv["higher_is_better"] is None and inv["better"] is None                                                      # no winner is invented
    assert r["metrics"]["service_retained"]["treatment"]["mean"] < 1.0
    # the same experiment recomputed from the stored per-trial summaries by hand
    ts = trials(c, b["id"])
    manual = [t["result"]["treatment"]["fill_rate"] - t["result"]["baseline"]["fill_rate"] for t in ts]
    assert d["mean"] == pytest.approx(sum(manual) / 8) and d["median"] == pytest.approx(sorted(manual)[3] / 2 + sorted(manual)[4] / 2)
    assert r["resilience"]["recovery_days"]["n"] <= 8 and sum(r["resilience"]["treatment_outcomes"].values()) == 8
    assert any("very unreliable" in w for w in r["warnings"])


def test_a_monte_carlo_batch_without_baseline_summarises_the_spread(net, env):
    c, Session = env[0], env[1]
    _, n = net
    sid = scenario(c, n["id"], engine="legacy")
    b = batch(c, sid, mode="monte_carlo", trials=6, seed_strategy="explicit", seeds=[11, 12, 13, 14, 15, 16], confidence=0.9)
    assert b["engines"] == {"treatment": "legacy"} and b["arms"]["baseline"] is None
    montecarlo.run_all_trials(Session)
    r = c.get(f"/api/batches/{b['id']}").json()["results"]
    assert r["confidence"] == 0.9 and "paired" not in r["metrics"]["fill_rate"] and "baseline" not in r["metrics"]["fill_rate"] and "pairing_check" not in r
    m = r["metrics"]["fill_rate"]["treatment"]
    vals = [t["result"]["treatment"]["fill_rate"] for t in trials(c, b["id"])]
    assert m["n"] == 6 and m["mean"] == pytest.approx(sum(vals) / 6) and m["min"] == min(vals) and m["max"] == max(vals)
    assert m["sd"] == pytest.approx(mcstats.describe(vals)["sd"]) and m["ci"]["level"] == 0.9 and any("ONE configuration" in w for w in r["warnings"])


def test_strategy_comparison_under_the_same_disruption(net, env):
    c, Session = env[0], env[1]
    _, n = net
    sid = scenario(c, n["id"])
    b = batch(c, sid, mode="paired", trials=4, baseline={"disruptions": OUTAGE_ALL, "policy": {"rerouting": False}}, treatment={"policy": {"rerouting": True}})
    assert b["arms"]["baseline"]["policy"]["rerouting"] is False and b["arms"]["treatment"]["policy"]["rerouting"] is True
    montecarlo.run_all_trials(Session)
    r = c.get(f"/api/batches/{b['id']}").json()["results"]
    assert r["pairing_check"]["identical_total_demand"] == 4 and r["metrics"]["fill_rate"]["paired"]["n"] == 4
    assert not any("DIFFERENT ENGINES" in w for w in r["warnings"])


# ---------------------------------------------------------------------------------------------------- failures, cancel, retry
def test_a_failing_trial_gives_a_partial_result_and_only_that_trial_is_retried(net, env, monkeypatch):
    c, Session = env[0], env[1]
    _, n = net
    sid = scenario(c, n["id"])
    b = batch(c, sid, mode="monte_carlo", trials=4, base_seed=10)
    real = AgentSimulation.run
    monkeypatch.setattr(AgentSimulation, "run", lambda self, progress=None: (_ for _ in ()).throw(RuntimeError("boom: secret")) if self.seed == 12 else real(self, progress))
    montecarlo.run_all_trials(Session)
    g = c.get(f"/api/batches/{b['id']}").json()
    assert g["status"] == "failed" and g["progress"]["completed"] == 3 and g["progress"]["failed"] == 1
    assert g["error"]["code"] == "trials_failed" and "1 of 4" in g["error"]["message"] and g["finished_at"]
    bad = trials(c, b["id"], status="failed")
    assert [t["seed"] for t in bad] == [12] and bad[0]["error"]["code"] == "internal_error" and bad[0]["error"]["error_id"] and "secret" not in str(g) + str(bad)
    r = g["results"]
    assert r["partial"] is True and r["trials_completed"] == 3 and r["trials_failed"] == 1 and any("PARTIAL RESULT" in w for w in r["warnings"])
    assert r["metrics"]["fill_rate"]["treatment"]["n"] == 3
    before = {t["idx"]: (t["attempts"], t["finished_at"], t["result"]) for t in trials(c, b["id"], status="completed")}

    monkeypatch.setattr(AgentSimulation, "run", real)                         # the cause is gone
    rr = c.post(f"/api/batches/{b['id']}/retry-failed")
    assert rr.status_code == 200 and rr.json()["status"] == "running" and rr.json()["progress"]["queued"] == 1 and rr.json()["error"] is None
    assert montecarlo.run_all_trials(Session) == 1                             # exactly the failed trial runs again
    g = c.get(f"/api/batches/{b['id']}").json()
    assert g["status"] == "completed" and g["results"]["partial"] is False and g["results"]["trials_completed"] == 4
    after = {t["idx"]: (t["attempts"], t["finished_at"], t["result"]) for t in trials(c, b["id"], status="completed")}
    assert all(after[i] == before[i] for i in before)                          # completed trials were not touched
    assert after[2][0] == 2                                                    # the retried trial records its second attempt
    assert c.post(f"/api/batches/{b['id']}/retry-failed").status_code == 409


def test_engine_rejection_and_storage_errors_are_failed_trials(net, env, monkeypatch):
    c, Session = env[0], env[1]
    _, n = net
    b = batch(c, scenario(c, n["id"]), trials=2)
    monkeypatch.setattr(AgentSimulation, "run", lambda self, progress=None: (_ for _ in ()).throw(ValueError("lane a->b is broken")))
    montecarlo.run_all_trials(Session)
    assert {t["error"]["message"] for t in trials(c, b["id"])} == {"lane a->b is broken"}
    assert trials(c, b["id"])[0]["error"]["code"] == "invalid_configuration" and c.get(f"/api/batches/{b['id']}").json()["status"] == "failed"
    assert c.get(f"/api/batches/{b['id']}").json()["results"]["trials_completed"] == 0


def test_cancelling_before_anything_ran(net, env):
    c, Session = env[0], env[1]
    _, n = net
    b = batch(c, scenario(c, n["id"]), trials=3)
    r = c.post(f"/api/batches/{b['id']}/cancel")
    assert r.status_code == 200 and r.json()["status"] == "cancelled" and r.json()["progress"]["cancelled"] == 3 and r.json()["finished_at"]
    assert montecarlo.run_all_trials(Session) == 0
    assert c.post(f"/api/batches/{b['id']}/cancel").status_code == 409 and c.post(f"/api/batches/{b['id']}/retry-failed").status_code == 409


def test_cancelling_midway_keeps_completed_trials_and_stops_the_rest(net, env, monkeypatch):
    c, Session = env[0], env[1]
    _, n = net
    b = batch(c, scenario(c, n["id"], horizon=30), trials=5, base_seed=1)
    real = AgentSimulation.run

    def cancelling(self, progress=None):
        if self.seed == 3:                                                     # the third trial is running when the user cancels
            def watch(done, total):
                if done == 5:
                    assert c.post(f"/api/batches/{b['id']}/cancel").json()["cancel_requested"] is True
                progress(done, total)
            return real(self, watch)
        return real(self, progress)
    monkeypatch.setattr(AgentSimulation, "run", cancelling)
    montecarlo.run_all_trials(Session)
    g = c.get(f"/api/batches/{b['id']}").json()
    assert g["status"] == "cancelled" and g["progress"]["completed"] == 2 and g["progress"]["cancelled"] == 3
    assert [t["status"] for t in trials(c, b["id"])] == ["completed", "completed", "cancelled", "cancelled", "cancelled"]
    assert g["results"]["trials_completed"] == 2 and g["results"]["partial"] is True and g["results"]["trials_cancelled"] == 3


# ---------------------------------------------------------------------------------------------------- duplicates, slots, priority
def test_each_trial_is_claimed_by_exactly_one_worker_under_a_race(tmp_path, monkeypatch):
    from supplymind import db as dbmod
    from sqlalchemy.orm import sessionmaker
    monkeypatch.setenv("SUPPLYMIND_MC_SLOTS", "100")
    eng = dbmod.make_engine(f"sqlite:///{tmp_path / 'race.db'}")
    dbmod.Base.metadata.create_all(eng)
    SF = sessionmaker(bind=eng, expire_on_commit=False)
    with SF() as db:
        db.add(Batch(scenario_id=1, mode="monte_carlo", snapshot={}, arms={}, n_trials=24, seed_strategy="sequential"))
        db.flush()
        db.add_all([BatchTrial(batch_id=1, idx=i, seed=i) for i in range(24)])
        db.commit()
    got, lock = [], threading.Lock()

    def worker(name):
        while (tid := montecarlo.claim_trial(SF, name)) is not None:
            with lock:
                got.append(tid)
    ts = [threading.Thread(target=worker, args=(f"w{i}",)) for i in range(4)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sorted(got) == list(range(1, 25))
    with SF() as db:
        assert {t.attempts for t in db.scalars(select(BatchTrial))} == {1}


def test_trial_concurrency_is_bounded_and_a_foreign_worker_cannot_finish_a_trial(net, env, monkeypatch):
    c, Session = env[0], env[1]
    _, n = net
    batch(c, scenario(c, n["id"]), trials=3)
    monkeypatch.setenv("SUPPLYMIND_MC_SLOTS", "1")
    first = montecarlo.claim_trial(Session, "w1")
    assert first is not None and montecarlo.claim_trial(Session, "w2") is None                  # the slot is taken
    assert montecarlo.execute_trial(Session, first, "w2") == "skipped"                         # not the owner
    assert montecarlo.execute_trial(Session, first, "w1") == "completed"
    assert montecarlo.claim_trial(Session, "w2") is not None                                    # slot free again
    monkeypatch.setenv("SUPPLYMIND_MC_SLOTS", "")
    monkeypatch.setenv("SUPPLYMIND_WORKERS", "2")
    assert montecarlo.trial_slots() == 1                                                       # default: workers - 1, so one worker stays free
    monkeypatch.setenv("SUPPLYMIND_WORKERS", "5")
    assert montecarlo.trial_slots() == 4


def test_ordinary_jobs_are_not_starved_by_a_large_batch_on_real_workers(tmp_path, monkeypatch):
    """Intent: an ordinary job submitted WHILE a large Monte-Carlo batch is running must be served by the free worker without waiting behind the batch, and the batch must
    still complete on the same workers. Measurement (machine independent): (1) fairness is counted in trials, not seconds: while the job waits, at most two batch trials may
    complete (a starved job would wait for all 60); (2) liveness/performance is judged against the machine's own speed: the 60 trials of 200 days run serially on the one trial
    slot, so they must finish within 4x (60 x the measured cost of one such trial) + 15 s, which still catches an overhead regression (polling, locking, database) of 4x or more
    but does not depend on how fast the machine happens to be (a fixed 60 s limit failed whenever the machine was 3x slower than on the day it was written)."""
    from supplymind import db as dbmod
    from sqlalchemy.orm import sessionmaker
    from supplymind.engine import AgentSimulation, LaneSpec, NodeSpec
    from supplymind.orm import Network, Scenario
    from supplymind.snapshots import build_snapshot
    from conftest import network_body
    monkeypatch.delenv("SUPPLYMIND_MC_SLOTS", raising=False)
    monkeypatch.setattr(jobs, "POLL_SECONDS", 0.02)
    monkeypatch.setattr(jobs, "HEARTBEAT_SECONDS", 1.0)                       # the default cadence: a database write per simulated day would dominate
    eng = dbmod.make_engine(f"sqlite:///{tmp_path / 'p.db'}")
    dbmod.Base.metadata.create_all(eng)
    SF = sessionmaker(bind=eng, expire_on_commit=False)
    TRIALS, HORIZON = 60, 200
    with SF() as db:
        b = network_body()
        nw = Network(name="n", description="", nodes=b["nodes"], lanes=b["lanes"])
        db.add(nw); db.flush()
        long_sc = Scenario(network_id=nw.id, name="long", horizon=HORIZON, seed=1, disruptions=[], policy={"engine": "agent"})
        short_sc = Scenario(network_id=nw.id, name="short", horizon=10, seed=1, disruptions=[], policy={"engine": "agent"})
        db.add_all([long_sc, short_sc]); db.flush()
        cfg = montecarlo.arm_config({"horizon": HORIZON, "disruptions": [], "policy": {"engine": "agent"}}, None, {})
        montecarlo.create_batch(db, scenario_id=long_sc.id, snapshot=build_snapshot(nw, long_sc), arms={"treatment": cfg, "baseline": None}, mode="monte_carlo",
                                name="big", seeds=list(range(TRIALS)), strategy="sequential", base_seed=0, confidence=0.95, key=None)
        short_snapshot = build_snapshot(nw, short_sc)
    nodes, lanes = [NodeSpec.from_dict(x) for x in b["nodes"]], [LaneSpec.from_dict(x) for x in b["lanes"]]
    costs = []
    for i in range(3):                                                        # the machine's own cost of one trial (the first run warms caches and is discarded)
        t0 = time.perf_counter()
        AgentSimulation(nodes, lanes, HORIZON, i, [], {"engine": "agent"}).run()
        costs.append(time.perf_counter() - t0)
    trial_cost = min(costs[1:])
    budget = 4 * TRIALS * trial_cost + 15                                     # seconds for the whole batch on its single slot

    def count(db, status):
        return db.scalar(select(func.count()).select_from(BatchTrial).where(BatchTrial.status == status))

    w = jobs.Workers(SF, 2)
    w.start()
    try:
        start = time.time()
        while time.time() < start + budget:                                   # wait until the batch is genuinely under way (a trial has started)
            with SF() as db:
                if count(db, "running") + count(db, "completed") > 0:
                    break
            time.sleep(0.01)
        with SF() as db:
            done_at_submission = count(db, "completed")
            jid = jobs.create_job(db, short_sc.id, short_snapshot).id          # the ordinary job arrives while the batch is running
        job_latency = None
        t_submit = time.time()
        while time.time() < start + budget:
            with SF() as db:
                if db.get(Job, jid).status == "completed":
                    job_latency = time.time() - t_submit
                    done_when_job_finished = count(db, "completed")
                    queued_when_job_finished = count(db, "queued")
                    break
            time.sleep(0.01)
        assert job_latency is not None, "the ordinary job never completed"
        assert done_when_job_finished - done_at_submission <= 2, (done_at_submission, done_when_job_finished)       # not queued behind the batch
        assert queued_when_job_finished > TRIALS // 2                                                                 # and the batch still had most of its work left
        while time.time() < start + budget:                                   # the batch then completes on the same workers
            with SF() as db:
                if db.get(Batch, 1).status == "completed":
                    break
            time.sleep(0.1)
        with SF() as db:
            st = {k: count(db, k) for k in ("queued", "running", "completed", "failed")}
            assert db.get(Batch, 1).status == "completed", (st, f"budget {budget:.0f} s = 4 x {TRIALS} x {trial_cost:.2f} s + 15")
            assert st["completed"] == TRIALS and st["failed"] == 0
    finally:
        w.shutdown()


# ---------------------------------------------------------------------------------------------------- restart, stale, persistence
def test_trials_running_in_a_dead_process_are_failed_and_can_be_retried(net, env):
    c, Session = env[0], env[1]
    _, n = net
    b = batch(c, scenario(c, n["id"]), trials=3)
    first = montecarlo.claim_trial(Session, "old-process")
    assert c.get(f"/api/batches/{b['id']}").json()["status"] == "running" and first
    assert montecarlo.fail_interrupted(Session) == 1                                          # the restart
    g = c.get(f"/api/batches/{b['id']}").json()
    assert g["status"] == "running" and g["progress"]["failed"] == 1 and g["progress"]["queued"] == 2                  # queued trials survive
    bad = trials(c, b["id"], status="failed")[0]
    assert bad["error"]["code"] == "interrupted" and bad["result"] is None
    montecarlo.run_all_trials(Session)
    assert c.get(f"/api/batches/{b['id']}").json()["status"] == "failed"
    c.post(f"/api/batches/{b['id']}/retry-failed")
    montecarlo.run_all_trials(Session)
    g = c.get(f"/api/batches/{b['id']}").json()
    assert g["status"] == "completed" and g["results"]["trials_completed"] == 3


def test_a_stalled_trial_is_swept_and_its_worker_cannot_complete_it(net, env):
    c, Session = env[0], env[1]
    _, n = net
    b = batch(c, scenario(c, n["id"]), trials=1)
    tid = montecarlo.claim_trial(Session, "hung")
    assert montecarlo.sweep_stale(Session, stale_after=3600) == 0
    time.sleep(0.01)
    assert montecarlo.sweep_stale(Session, stale_after=0) == 1
    assert trials(c, b["id"])[0]["error"]["code"] == "stalled"
    assert montecarlo.execute_trial(Session, tid, "hung") == "skipped" and trials(c, b["id"])[0]["status"] == "failed"


def test_results_survive_a_restart_through_the_application_lifespan(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from sqlalchemy.orm import sessionmaker
    from supplymind import db as dbmod, main
    from conftest import network_body
    monkeypatch.setenv("SUPPLYMIND_WORKERS", "0")
    monkeypatch.setenv("SUPPLYMIND_MC_SLOTS", "4")                                     # the dead process's trial must not block the others
    eng = dbmod.make_engine(f"sqlite:///{tmp_path / 'restart.db'}")
    monkeypatch.setattr(dbmod, "engine", eng)
    SF = sessionmaker(bind=eng, expire_on_commit=False)

    def _db():
        with SF() as s:
            yield s
    main.app.dependency_overrides[dbmod.get_db] = _db
    try:
        with TestClient(main.app) as c:
            nid = c.post("/api/networks", json=network_body()).json()["id"]
            sid = c.post("/api/scenarios", json={"network_id": nid, "name": "s", "horizon": 20, "seed": 1, "disruptions": OUTAGE_ALL, "policy": {"engine": "agent"}}).json()["id"]
            bid = c.post(f"/api/scenarios/{sid}/batches", json={"mode": "paired", "trials": 4}).json()["id"]
            montecarlo.claim_trial(SF, "first")                                    # one trial running when the process "dies"
            montecarlo.run_all_trials(SF)
        monkeypatch.setenv("SUPPLYMIND_WORKERS", "2")
        with TestClient(main.app) as c:                                            # new process
            g = c.get(f"/api/batches/{bid}").json()
            assert g["progress"]["completed"] == 3 and g["progress"]["failed"] == 1 and g["status"] == "failed"
            assert g["results"]["trials_completed"] == 3 and g["results"]["metrics"]["fill_rate"]["paired"]["n"] == 3
            assert c.post(f"/api/batches/{bid}/retry-failed").status_code == 200
            deadline = time.time() + 30
            while time.time() < deadline and c.get(f"/api/batches/{bid}").json()["status"] != "completed":
                time.sleep(0.1)
            assert c.get(f"/api/batches/{bid}").json()["status"] == "completed"
    finally:
        main.app.dependency_overrides.clear()


# ---------------------------------------------------------------------------------------------------- integration with runs and networks
def test_a_trial_can_be_reproduced_as_an_ordinary_job_with_full_detail(net, env):
    c, Session = env[0], env[1]
    _, n = net
    sid = scenario(c, n["id"])
    b = batch(c, sid, mode="paired", trials=3, base_seed=20)
    montecarlo.run_all_trials(Session)
    t = trials(c, b["id"])[1]
    for arm, dis in (("treatment", OUTAGE_ALL), ("baseline", [])):
        j = c.post(f"/api/batches/{b['id']}/trials/1/jobs", params={"arm": arm})
        assert j.status_code == 201 and j.json()["seed"] == t["seed"] and j.json()["status"] == "queued"
    jobs.run_all(Session)
    for jid, arm in ((1, "treatment"), (2, "baseline")):
        done = c.get(f"/api/jobs/{jid}").json()
        run = c.get(f"/api/runs/{done['run_id']}").json()
        assert montecarlo.summarize(run["metrics"], 40, run["timeseries"]) == t["result"][arm]
        assert run["scenario"]["seed"] == 21 and run["scenario"]["disruptions"] == (OUTAGE_ALL if arm == "treatment" else [])
        assert run["timeseries"] and f"batch {b['id']} · trial 1 · {arm}" in run["scenario"]["name"]
    assert c.post(f"/api/batches/{b['id']}/trials/9/jobs").status_code == 404
    mc = batch(c, sid, mode="monte_carlo", trials=1)
    assert c.post(f"/api/batches/{mc['id']}/trials/0/jobs", params={"arm": "baseline"}).status_code == 409


def test_batches_do_not_change_ordinary_runs_and_ordinary_runs_do_not_change_batches(net, env):
    c, Session = env[0], env[1]
    _, n = net
    sid = scenario(c, n["id"])
    alone = c.post(f"/api/scenarios/{sid}/run").json()
    b = batch(c, sid, trials=3)
    montecarlo.run_all_trials(Session)
    again = c.post(f"/api/scenarios/{sid}/run").json()
    assert alone["metrics"] == again["metrics"]
    assert len(c.get("/api/runs").json()) == 2                                  # batches create no runs of their own
    with Session() as db:
        assert db.scalar(select(func.count()).select_from(Job)) == 0


def test_a_network_with_an_active_batch_cannot_be_deleted_and_one_with_results_is_archived(net, env):
    c, Session = env[0], env[1]
    _, n = net
    sid = scenario(c, n["id"])
    b = batch(c, sid, trials=2)
    assert c.delete(f"/api/networks/{n['id']}").status_code == 409
    montecarlo.run_all_trials(Session)
    r = c.delete(f"/api/networks/{n['id']}")
    assert r.status_code == 200 and r.json()["archived"] is True                  # batch results are history: archived, not deleted
    assert c.get(f"/api/batches/{b['id']}").json()["results"]["trials_completed"] == 2
    assert c.post(f"/api/scenarios/{sid}/batches", json={}).status_code == 409


def test_non_finite_summary_values_are_stored_as_missing_and_counted():
    s = montecarlo.summarize({"fill_rate": float("nan"), "revenue": float("inf"), "stockout_days": 4, "lost_sales": 3, "resilience": {}}, 40)
    assert s["fill_rate"] is None and s["revenue"] is None and s["service_days"] == pytest.approx(0.9) and s["lost_sales"] == 3
    assert montecarlo.summarize({"stockout_days": None}, 40)["service_days"] is None


def test_endpoints_404_and_filters(net):
    c, n = net
    assert c.get("/api/batches/9").status_code == 404 and c.get("/api/batches/9/trials").status_code == 404
    assert c.post("/api/batches/9/cancel").status_code == 404 and c.post("/api/batches/9/retry-failed").status_code == 404
    b = batch(c, scenario(c, n["id"]), trials=2)
    assert c.get(f"/api/batches/{b['id']}/trials/5").status_code == 404 and c.get(f"/api/batches/{b['id']}/trials/1").json()["seed"] == b["base_seed"] + 1
    assert c.get(f"/api/batches/{b['id']}/trials?status=bogus").status_code == 422 and len(trials(c, b["id"], limit=1)) == 1
    assert c.get("/api/batches?status=bogus").status_code == 422
    d = c.get("/api/limits").json()
    assert d["max_trials_per_batch"] == limits.MAX_TRIALS and d["max_active_batches"] == limits.MAX_ACTIVE_BATCHES
