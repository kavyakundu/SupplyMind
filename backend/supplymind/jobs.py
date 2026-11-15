"""Background simulation runs (PC-07): a small database-backed job queue, executed by worker threads inside the API process.

Why this and not Celery/Redis: SupplyMind is a single-process SQLite application. A job table gives persistence (status survives
page reloads and restarts), atomic claiming (one conditional UPDATE) and cancellation without any extra infrastructure.
Limits: one API process (see docs/TECHNICAL_ARCHITECTURE.md §16); simulations are CPU-bound Python, so workers share the GIL.

Lifecycle:  queued -> running -> completed | failed | cancelled      (queued -> cancelled; a terminal job never changes again)

* Submission freezes network + scenario into `Job.snapshot`. The worker runs ONLY from that snapshot, and the resulting Run stores the
  same snapshot, so editing/archiving the network afterwards cannot change a queued or running job, nor its run.
* Claiming is `UPDATE ... WHERE id=? AND status='queued'`: of two workers only one sees rowcount 1 -> no duplicate execution.
* Completion writes the Run, its events/decisions and the job's `completed` status in ONE transaction, guarded by
  `WHERE status='running' AND worker_id=<me>`. A job that was cancelled, swept or taken over in the meantime writes nothing.
* Workers heartbeat while running. A sweeper fails running jobs whose heartbeat is stale; at start-up every job left `running`
  by a previous process is failed as "interrupted" (never completed, never silently re-run); the user can retry it.
"""
from __future__ import annotations

import logging
import os
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Callable

from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from . import limits
from .engine import AgentSimulation, Disruption, LaneSpec, NodeSpec, Simulation
from .orm import DecisionRow, EventRow, Job, Run

log = logging.getLogger("supplymind.jobs")

QUEUED, RUNNING, COMPLETED, FAILED, CANCELLED = "queued", "running", "completed", "failed", "cancelled"
ACTIVE = (QUEUED, RUNNING)
TERMINAL = (COMPLETED, FAILED, CANCELLED)

HEARTBEAT_SECONDS = 1.0            # progress / heartbeat / cancel check cadence
STALE_SECONDS = float(os.environ.get("SUPPLYMIND_JOB_STALE_SECONDS", "60"))
POLL_SECONDS = 0.25
SWEEP_SECONDS = 10.0


def _now() -> datetime:
    """Naive UTC, the way SQLite stores timestamps here."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


class JobAborted(Exception):
    """Raised inside a running simulation (by the progress callback) to stop it; carries the terminal status to record."""

    def __init__(self, status: str, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def engine_name(policy: dict | None) -> str:
    return "agent" if (policy or {}).get("engine") == "agent" else "legacy"


def build_engine(snapshot: dict):
    """The engine for a snapshot. Raises ValueError for a configuration the engine refuses."""
    sc = snapshot["scenario"]
    cls = AgentSimulation if engine_name(sc.get("policy")) == "agent" else Simulation
    return cls([NodeSpec.from_dict(n) for n in snapshot["nodes"]], [LaneSpec.from_dict(l) for l in snapshot["lanes"]],
               sc["horizon"], sc["seed"], [Disruption.from_dict(d) for d in sc["disruptions"]], sc["policy"])


# ---- submission -------------------------------------------------------------------------------------------------------------
def active_count(db: Session) -> int:
    from sqlalchemy import func
    return db.scalar(select(func.count()).select_from(Job).where(Job.status.in_(ACTIVE))) or 0


def find_duplicate(db: Session, scenario_id: int, snapshot_hash: str, scenario_cfg: dict) -> Job | None:
    """An active job for the same scenario with the same frozen configuration: running it twice would give identical results."""
    for j in db.scalars(select(Job).where(Job.scenario_id == scenario_id, Job.status.in_(ACTIVE)).order_by(Job.id)):
        s = j.snapshot
        if s.get("hash") == snapshot_hash and {k: s["scenario"].get(k) for k in ("horizon", "seed", "disruptions", "policy")} == \
                {k: scenario_cfg.get(k) for k in ("horizon", "seed", "disruptions", "policy")}:
            return j
    return None


def create_job(db: Session, scenario_id: int, snapshot: dict, *, key: str | None = None, retry_of: int | None = None) -> Job:
    sc = snapshot["scenario"]
    job = Job(scenario_id=scenario_id, network_id=snapshot.get("network_id"), status=QUEUED, engine=engine_name(sc.get("policy")), snapshot=snapshot,
              work=len(snapshot["lanes"]) * sc["horizon"], progress_total=sc["horizon"], idempotency_key=key, retry_of=retry_of)
    db.add(job)
    db.commit()
    return job


# ---- state changes ------------------------------------------------------------------------------------------------------------
def cancel(db: Session, job_id: int) -> Job | None:
    """Queued -> cancelled at once. Running -> cancellation requested (the worker stops at its next progress check).
    Returns the job (None when it does not exist); a terminal job is returned unchanged."""
    now = _now()
    n = db.execute(update(Job).where(Job.id == job_id, Job.status == QUEUED)
                   .values(status=CANCELLED, finished_at=now, cancel_requested=True,
                           error={"code": "cancelled", "message": "cancelled before it started"})).rowcount
    if not n:
        db.execute(update(Job).where(Job.id == job_id, Job.status == RUNNING).values(cancel_requested=True))
    db.commit()
    db.expire_all()
    return db.get(Job, job_id)


def claim_next(SessionF: sessionmaker, worker_id: str) -> int | None:
    """Atomically move the oldest queued job to running for this worker. None when nothing is queued."""
    with SessionF() as db:
        for jid in db.scalars(select(Job.id).where(Job.status == QUEUED).order_by(Job.id).limit(5)).all():
            now = _now()
            n = db.execute(update(Job).where(Job.id == jid, Job.status == QUEUED, Job.cancel_requested == False)   # noqa: E712
                           .values(status=RUNNING, worker_id=worker_id, started_at=now, heartbeat_at=now,
                                   attempts=Job.attempts + 1, progress_day=0)).rowcount
            db.commit()
            if n == 1:
                return jid
    return None


def _finish_failed(SessionF: sessionmaker, job_id: int, worker_id: str, status: str, error: dict) -> None:
    with SessionF() as db:
        db.execute(update(Job).where(Job.id == job_id, Job.status == RUNNING, Job.worker_id == worker_id)
                   .values(status=status, finished_at=_now(), error=error))
        db.commit()


def execute(SessionF: sessionmaker, job_id: int, worker_id: str, stop: threading.Event | None = None) -> str:
    """Run a job this worker has claimed. Returns the final status. Never raises for a failing simulation."""
    with SessionF() as db:
        job = db.get(Job, job_id)
        if job is None or job.status != RUNNING or job.worker_id != worker_id:
            return "skipped"
        snapshot = job.snapshot
    last = [time.monotonic()]

    def progress(done: int, total: int) -> None:
        if stop is not None and stop.is_set():
            raise JobAborted(FAILED, "interrupted", "the server was shut down while this job was running")
        if time.monotonic() - last[0] < HEARTBEAT_SECONDS and done < total:
            return
        last[0] = time.monotonic()
        with SessionF() as db:
            n = db.execute(update(Job).where(Job.id == job_id, Job.status == RUNNING, Job.worker_id == worker_id)
                           .values(progress_day=done, progress_total=total, heartbeat_at=_now())).rowcount
            db.commit()
            if n != 1:                                          # swept or taken over: stop quietly, write nothing
                raise JobAborted("lost", "lost", "this job is no longer owned by this worker")
            if db.scalar(select(Job.cancel_requested).where(Job.id == job_id)):
                raise JobAborted(CANCELLED, "cancelled", "cancelled by the user while running")

    try:
        sim = build_engine(snapshot)
        t0 = time.perf_counter()
        res = sim.run(progress)
        ms = round((time.perf_counter() - t0) * 1000, 1)
    except JobAborted as a:
        if a.status != "lost":
            _finish_failed(SessionF, job_id, worker_id, a.status, {"code": a.code, "message": a.message})
        return a.status
    except ValueError as e:                                     # the engine refused the configuration
        _finish_failed(SessionF, job_id, worker_id, FAILED, {"code": "invalid_configuration", "message": str(e)})
        return FAILED
    except Exception:                                           # a defect: details only in the log
        error_id = uuid.uuid4().hex[:12]
        log.exception("job %s failed unexpectedly (error %s)", job_id, error_id)
        _finish_failed(SessionF, job_id, worker_id, FAILED,
                       {"code": "internal_error", "message": "the simulation stopped unexpectedly; it can be retried", "error_id": error_id})
        return FAILED

    # ---- result: Run + events + decisions + job status in ONE transaction ----------------------------------------------------
    with SessionF() as db:
        try:
            run = Run(scenario_id=snapshot["scenario"]["id"], status="completed", metrics=res["metrics"], timeseries=res["timeseries"],
                      duration_ms=ms, network_snapshot=snapshot)             # the job's frozen snapshot, written once
            db.add(run)
            db.flush()
            n = db.execute(update(Job).where(Job.id == job_id, Job.status == RUNNING, Job.worker_id == worker_id,
                                             Job.cancel_requested == False)                       # noqa: E712
                           .values(status=COMPLETED, finished_at=_now(), run_id=run.id, progress_day=snapshot["scenario"]["horizon"],
                                   error=None)).rowcount
            if n != 1:                                          # cancelled / swept while finishing: keep nothing
                db.rollback()
                with SessionF() as d2:
                    row = d2.get(Job, job_id)
                    if row is not None and row.status == RUNNING and row.worker_id == worker_id and row.cancel_requested:
                        _finish_failed(SessionF, job_id, worker_id, CANCELLED, {"code": "cancelled", "message": "cancelled by the user while running"})
                        return CANCELLED
                return "lost"
            db.execute(EventRow.__table__.insert(), [{**e, "run_id": run.id} for e in res["events"]])
            if res.get("decisions"):
                db.execute(DecisionRow.__table__.insert(), [{**d, "run_id": run.id} for d in res["decisions"]])
            db.commit()
            return COMPLETED
        except Exception:
            db.rollback()                                       # no partial run, events or decisions
            error_id = uuid.uuid4().hex[:12]
            log.exception("job %s could not store its result (error %s)", job_id, error_id)
            _finish_failed(SessionF, job_id, worker_id, FAILED,
                           {"code": "storage_error", "message": "the simulation finished but its result could not be stored; it can be retried",
                            "error_id": error_id})
            return FAILED


def run_one(SessionF: sessionmaker, worker_id: str = "inline", stop: threading.Event | None = None) -> str | None:
    """Claim and execute one queued job. None when the queue is empty."""
    jid = claim_next(SessionF, worker_id)
    return None if jid is None else execute(SessionF, jid, worker_id, stop)


def run_all(SessionF: sessionmaker, worker_id: str = "inline") -> int:
    """Drain the queue in the calling thread (tests and scripts)."""
    n = 0
    while run_one(SessionF, worker_id) is not None:
        n += 1
    return n


# ---- recovery ---------------------------------------------------------------------------------------------------------------
def fail_interrupted(SessionF: sessionmaker) -> int:
    """At start-up: a job still `running` belongs to a process that no longer exists (single-process deployment). Fail it, visibly."""
    with SessionF() as db:
        n = db.execute(update(Job).where(Job.status == RUNNING)
                       .values(status=FAILED, finished_at=_now(),
                               error={"code": "interrupted", "message": "the server stopped while this job was running; retry it"})).rowcount
        db.commit()
        return n


def sweep_stale(SessionF: sessionmaker, stale_after: float | None = None) -> int:
    """Fail running jobs whose worker stopped heartbeating (a crashed or hung worker thread)."""
    cutoff = _now() - timedelta(seconds=STALE_SECONDS if stale_after is None else stale_after)
    with SessionF() as db:
        n = db.execute(update(Job).where(Job.status == RUNNING, Job.heartbeat_at < cutoff)
                       .values(status=FAILED, finished_at=_now(),
                               error={"code": "stalled", "message": "the worker stopped responding; retry the job"})).rowcount
        db.commit()
        return n


# ---- workers ------------------------------------------------------------------------------------------------------------------
def worker_count() -> int:
    try:
        return max(0, int(os.environ.get("SUPPLYMIND_WORKERS", "2")))
    except ValueError:
        return 2


class Workers:
    """Daemon threads that poll the job table. `start()` first fails jobs a previous process left running."""

    def __init__(self, SessionF: sessionmaker, n: int | None = None):
        self.SessionF, self.n = SessionF, worker_count() if n is None else n
        self.stop = threading.Event()
        self.threads: list[threading.Thread] = []

    def start(self) -> int:
        from . import montecarlo                                # Monte-Carlo trials share these workers (PC-08)
        recovered = fail_interrupted(self.SessionF) + montecarlo.fail_interrupted(self.SessionF)
        if recovered:
            log.warning("%d job(s) left running by a previous process were marked failed (interrupted)", recovered)
        for i in range(self.n):
            t = threading.Thread(target=self._loop, args=(f"w{os.getpid()}-{i}-{uuid.uuid4().hex[:6]}", i == 0), daemon=True,
                                 name=f"supplymind-worker-{i}")
            t.start()
            self.threads.append(t)
        return recovered

    def _loop(self, worker_id: str, sweeper: bool) -> None:
        from . import montecarlo
        next_sweep = 0.0
        while not self.stop.is_set():
            try:
                if sweeper and time.monotonic() >= next_sweep:
                    next_sweep = time.monotonic() + SWEEP_SECONDS
                    sweep_stale(self.SessionF)
                    montecarlo.sweep_stale(self.SessionF)
                # ordinary jobs first; a Monte-Carlo trial only when no job is waiting (and a trial slot is free)
                if run_one(self.SessionF, worker_id, self.stop) is None and montecarlo.run_one_trial(self.SessionF, worker_id, self.stop) is None:
                    self.stop.wait(POLL_SECONDS)
            except Exception:                                   # the loop itself must survive a database hiccup
                log.exception("worker %s: error in the job loop", worker_id)
                self.stop.wait(1.0)

    def shutdown(self, timeout: float = 5.0) -> None:
        self.stop.set()
        for t in self.threads:
            t.join(timeout)
