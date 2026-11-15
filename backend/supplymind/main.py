import time
from typing import Literal
from contextlib import asynccontextmanager

from datetime import datetime, timezone

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Response
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from starlette.requests import Request
import logging
import uuid
from pydantic import ValidationError
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from . import db as dbmod
from . import jobs, limits, montecarlo
from .db import Base, ensure_schema, get_db
from .engine import (DEFAULT_ENGINE, AgentSimulation, Disruption, Issue, LaneSpec, NodeSpec, Simulation, TEMPLATES, blocking, is_ready,
                     legacy_engine_warnings, validate_disruptions, validate_network_issues, validate_policy)
from .orm import Batch, BatchTrial, DecisionRow, EventRow, Job, Network, Run, Scenario
from .snapshots import build_snapshot, snapshot_hash
from .schemas import BatchIn, CompareIn, LaneIn, NetworkIn, NetworkValidateIn, NodeIn, ScenarioIn


@asynccontextmanager
async def lifespan(app: FastAPI):
    ensure_schema(dbmod.engine)          # creates tables, adds new columns to old databases, freezes old history
    workers = jobs.Workers(sessionmaker(bind=dbmod.engine, expire_on_commit=False))   # the same engine ensure_schema just prepared
    workers.start()                      # fails jobs a previous process left running, then starts SUPPLYMIND_WORKERS threads (default 2)
    try:
        yield
    finally:
        workers.shutdown()


app = FastAPI(title="SupplyMind API", version="0.1.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
                   allow_methods=["*"], allow_headers=["*"])


@app.middleware("http")
async def limit_request_size(request: Request, call_next):
    """Reject oversized bodies before they are parsed (HTTP 413). Declared length only; pydantic bounds cover the rest."""
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > limits.MAX_BODY_BYTES:
        return JSONResponse({"detail": {"errors": [f"request body too large: {int(declared):,} bytes (limit {limits.MAX_BODY_BYTES:,})"]}}, status_code=413)
    return await call_next(request)


log = logging.getLogger("supplymind")


@app.exception_handler(Exception)
async def unexpected_error(request: Request, exc: Exception):
    """Anything not handled elsewhere: a structured body with a correlation id (details only in the server log)."""
    error_id = uuid.uuid4().hex[:12]
    log.exception("unhandled error %s on %s %s", error_id, request.method, request.url.path)
    return JSONResponse({"detail": {"errors": ["internal server error: the request could not be processed"], "error_id": error_id}}, status_code=500)


@app.exception_handler(RequestValidationError)
async def invalid_request(request: Request, exc: RequestValidationError):
    """FastAPI's default 422 body echoes the offending input; for Infinity/NaN that cannot be serialised (the error response itself
    crashed with HTTP 500). Keep type, location and message, drop the echoed value."""
    errors = [{"type": e.get("type"), "loc": list(e.get("loc", ())), "msg": e.get("msg")} for e in exc.errors()]
    return JSONResponse({"detail": errors}, status_code=422)


@app.get("/api/limits")
def get_limits():
    """The bounds enforced on every input (see supplymind/limits.py)."""
    return limits.as_dict()


def network_issues(n: Network) -> list[Issue]:
    return validate_network_issues([NodeSpec.from_dict(x) for x in n.nodes], [LaneSpec.from_dict(x) for x in n.lanes])


def usage_counts(db: Session, ids: list[int] | None = None) -> tuple[dict[int, int], dict[int, int]]:
    """(scenarios per network, runs per network) in two grouped queries."""
    sq = select(Scenario.network_id, func.count()).group_by(Scenario.network_id)
    rq = select(Scenario.network_id, func.count(Run.id)).join(Run, Run.scenario_id == Scenario.id).group_by(Scenario.network_id)
    if ids is not None:
        sq, rq = sq.where(Scenario.network_id.in_(ids)), rq.where(Scenario.network_id.in_(ids))
    return dict(db.execute(sq).all()), dict(db.execute(rq).all())


def net_out(n: Network, db: Session, usage: tuple[dict[int, int], dict[int, int]] | None = None):
    sc, rc = usage if usage is not None else usage_counts(db, [n.id])
    issues = network_issues(n)
    return {"id": n.id, "name": n.name, "description": n.description, "nodes": n.nodes, "lanes": n.lanes,
            "created_at": n.created_at.isoformat(), "updated_at": (n.updated_at or n.created_at).isoformat(),
            "archived": n.archived_at is not None, "archived_at": n.archived_at.isoformat() if n.archived_at else None,
            "scenario_count": sc.get(n.id, 0), "run_count": rc.get(n.id, 0),
            "issues": [i.to_dict() for i in issues], "ready": is_ready(issues),
            # PC-36: what the LEGACY engine would get wrong on this network (empty when it has no parallel nodes)
            "legacy_engine_warnings": legacy_engine_warnings([NodeSpec.from_dict(x) for x in n.nodes], [LaneSpec.from_dict(x) for x in n.lanes])}


def engine_of(policy: dict | None) -> str:
    """The engine a STORED scenario runs on. A scenario stored without `policy.engine` (created before 2026-11-16) keeps the
    legacy engine it was created with; only NEW scenarios default to DEFAULT_ENGINE (see create_scenario)."""
    return "agent" if (policy or {}).get("engine") == "agent" else "legacy"


def scen_out(s: Scenario, db: Session | None = None):
    warnings: list[dict] = []
    if db is not None and engine_of(s.policy) == "legacy":
        net = db.get(Network, s.network_id)
        if net is not None:
            warnings = legacy_engine_warnings([NodeSpec.from_dict(x) for x in net.nodes], [LaneSpec.from_dict(x) for x in net.lanes])
    return {"id": s.id, "network_id": s.network_id, "name": s.name, "horizon": s.horizon, "seed": s.seed,
            "disruptions": s.disruptions, "policy": s.policy, "created_at": s.created_at.isoformat(), "engine": engine_of(s.policy),
            "warnings": warnings}


def run_out(r: Run, with_ts=True):
    out = {"id": r.id, "scenario_id": r.scenario_id, "status": r.status, "metrics": r.metrics,
           "duration_ms": r.duration_ms, "created_at": r.created_at.isoformat(),
           "network_hash": snapshot_hash(r.network_snapshot),
           # the scenario exactly as it ran (from the immutable snapshot), so history never depends on live scenario rows
           "scenario": (r.network_snapshot or {}).get("scenario")}
    if with_ts:
        out["timeseries"] = r.timeseries
        out["network"] = r.network_snapshot          # the exact topology/configuration this run executed with (or null)
    return out


def check_network(body: NetworkIn):
    """Reject what must not be saved. Default: every structural and completeness error (original behaviour).
    With allow_incomplete: only structural errors. Readiness (no supplier / no demand) never blocks saving."""
    issues = validate_network_issues([NodeSpec.from_dict(n.model_dump()) for n in body.nodes],
                                     [LaneSpec.from_dict(l.model_dump()) for l in body.lanes])
    bad = blocking(issues, for_save=True, allow_incomplete=body.allow_incomplete)
    if bad:
        raise HTTPException(422, {"errors": [i.message for i in bad], "issues": [i.to_dict() for i in issues]})


def require_active(net: Network) -> None:
    """Archived networks are read-only: no edits and no new simulations. Their history stays fully available."""
    if net.archived_at is not None:
        raise HTTPException(409, {"errors": [f"network '{net.name}' is archived: it can no longer be edited or simulated; "
                                             "its simulation history remains available"]})


def require_ready(net: Network) -> None:
    """A simulation may only run on a complete, valid network."""
    issues = network_issues(net)
    bad = blocking(issues, for_save=False)
    if bad:
        raise HTTPException(422, {"errors": [i.message for i in bad], "issues": [i.to_dict() for i in issues]})


def get_or_404(db, model, id_):
    obj = db.get(model, id_) if limits.in_id_range(id_) else None       # an id beyond the database's range cannot exist (and would overflow SQLite)
    if not obj:
        raise HTTPException(404, f"{model.__name__} {id_} not found")
    return obj


@app.get("/api/health")
def health():
    return {"status": "ok"}


@app.get("/api/templates")
def templates():
    out = []
    for k, f in TEMPLATES.items():
        t = f()
        out.append({"id": k, "name": t["name"], "description": t["description"]})
    return out


@app.post("/api/networks", status_code=201)
def create_network(body: NetworkIn, db: Session = Depends(get_db)):
    check_network(body)
    n = Network(name=body.name, description=body.description,
                nodes=[x.model_dump() for x in body.nodes], lanes=[x.model_dump() for x in body.lanes])
    db.add(n)
    db.commit()
    return net_out(n, db)


@app.post("/api/networks/validate")
def validate_network_dry_run(body: NetworkValidateIn):
    """Validate a network without saving it. Field-level problems come back as located issues; nothing is persisted."""
    issues: list[Issue] = []
    nodes: list[NodeSpec] = []
    lanes: list[LaneSpec] = []
    bad_keys: set[str] = set()
    for i, raw in enumerate(body.nodes):
        key = raw.get("key") if isinstance(raw.get("key"), str) else None
        try:
            nodes.append(NodeSpec.from_dict(NodeIn.model_validate(raw).model_dump()))
        except ValidationError as e:
            if key:
                bad_keys.add(key)
            for err in e.errors():
                field = str(err["loc"][0]) if err["loc"] else None
                issues.append(Issue("error", "invalid_field", f"node '{key or i + 1}': {field}: {err['msg']}", "structure",
                                    node=key, field=field))
    for i, raw in enumerate(body.lanes):
        pair = (raw.get("source"), raw.get("target"))
        try:
            lanes.append(LaneSpec.from_dict(LaneIn.model_validate(raw).model_dump()))
        except ValidationError as e:
            for err in e.errors():
                field = str(err["loc"][0]) if err["loc"] else None
                issues.append(Issue("error", "invalid_field", f"lane {pair[0]}->{pair[1]}: {field}: {err['msg']}", "structure",
                                    lane=pair if all(isinstance(p, str) for p in pair) else None, field=field))
    found = validate_network_issues(nodes, lanes)
    # a node that failed field validation is absent from the list: do not also report lanes "pointing nowhere"
    found = [x for x in found if not (x.code in ("unknown_endpoint", "no_upstream") and (
        (x.lane and (x.lane[0] in bad_keys or x.lane[1] in bad_keys)) or (x.node in bad_keys)))]
    issues += found
    return {"issues": [x.to_dict() for x in issues], "ready": is_ready(issues),
            "can_save": not blocking(issues, for_save=True), "can_save_draft": not blocking(issues, for_save=True, allow_incomplete=True)}


@app.post("/api/networks/from-template/{tid}", status_code=201)
def from_template(tid: str, db: Session = Depends(get_db)):
    if tid not in TEMPLATES:
        raise HTTPException(404, "unknown template")
    t = TEMPLATES[tid]()
    n = Network(name=t["name"], description=t["description"], nodes=t["nodes"], lanes=t["lanes"])
    db.add(n)
    db.commit()
    return net_out(n, db)


@app.get("/api/networks")
def list_networks(status: Literal["active", "archived", "all"] = "active", db: Session = Depends(get_db)):
    """Active networks by default (so existing clients never see archived ones); `?status=archived|all` for the rest."""
    q = select(Network).order_by(Network.id.desc())
    if status == "active":
        q = q.where(Network.archived_at.is_(None))
    elif status == "archived":
        q = q.where(Network.archived_at.is_not(None))
    nets = list(db.scalars(q))
    usage = usage_counts(db)
    return [net_out(n, db, usage) for n in nets]


@app.get("/api/networks/{nid}")
def get_network(nid: int, db: Session = Depends(get_db)):
    return net_out(get_or_404(db, Network, nid), db)


@app.put("/api/networks/{nid}")
def update_network(nid: int, body: NetworkIn, db: Session = Depends(get_db)):
    n = get_or_404(db, Network, nid)
    require_active(n)
    check_network(body)
    n.name, n.description = body.name, body.description
    n.nodes = [x.model_dump() for x in body.nodes]
    n.lanes = [x.model_dump() for x in body.lanes]
    n.updated_at = datetime.now(timezone.utc)
    db.commit()                                       # runs keep their own snapshots: editing never touches history
    return net_out(n, db)


@app.delete("/api/networks/{nid}", status_code=204,
            responses={200: {"description": "The network has simulation history, so it was archived (not deleted)."}})
def delete_network(nid: int, db: Session = Depends(get_db)):
    """Networks without simulation runs are deleted (204). Networks WITH runs are archived instead (200, the archived
    network): they become read-only and their runs, events, decision traces and comparisons stay available. There is
    deliberately no way to permanently delete a network that has history."""
    n = get_or_404(db, Network, nid)
    if db.scalar(select(func.count()).select_from(Job).where(Job.status.in_(jobs.ACTIVE), Job.scenario_id.in_(
            select(Scenario.id).where(Scenario.network_id == nid)))):
        raise HTTPException(409, {"errors": ["this network has simulation jobs that are still queued or running; cancel them or wait for them to finish"]})
    if db.scalar(select(func.count()).select_from(Batch).where(Batch.network_id == nid, Batch.status.in_(montecarlo.ACTIVE))):
        raise HTTPException(409, {"errors": ["this network has Monte-Carlo batches that are still queued or running; cancel them or wait for them to finish"]})
    has_batches = db.scalar(select(func.count()).select_from(Batch).where(Batch.network_id == nid)) or 0
    if usage_counts(db, [nid])[1].get(nid, 0) > 0 or has_batches:          # runs and batch results are history: archive, never delete
        if n.archived_at is None:
            n.archived_at = datetime.now(timezone.utc).replace(tzinfo=None)      # naive UTC, like every other timestamp
            db.commit()
        return JSONResponse(jsonable_encoder(net_out(n, db)), status_code=200)
    sids = select(Scenario.id).where(Scenario.network_id == nid)
    db.execute(delete(Job).where(Job.scenario_id.in_(sids)))               # failed/cancelled jobs (none active, none completed: that would be a run)
    for sc in db.scalars(select(Scenario).where(Scenario.network_id == nid)).all():     # scenarios without runs hold no history
        db.delete(sc)
    db.delete(n)
    db.commit()
    return Response(status_code=204)


@app.post("/api/scenarios", status_code=201)
def create_scenario(body: ScenarioIn, db: Session = Depends(get_db)):
    net = get_or_404(db, Network, body.network_id)
    require_active(net)
    require_ready(net)                                 # drafts / incomplete networks can be saved but never simulated
    errs = validate_disruptions([NodeSpec.from_dict(n) for n in net.nodes],
                                [Disruption.from_dict(d.model_dump()) for d in body.disruptions])
    errs += validate_policy(body.policy, {n['key'] for n in net.nodes})
    errs += limits.disruption_errors(body.disruptions, {n["key"]: n["type"] for n in net.nodes}, body.horizon)
    work = limits.job_work_error(len(net.lanes), body.horizon)          # larger than a synchronous run is fine: it runs as a background job
    if work:
        errs.append(work)
    if errs:
        raise HTTPException(422, {"errors": errs})
    # A new scenario that does not name an engine uses the agent engine, and says so explicitly in its stored policy.
    policy = {"engine": DEFAULT_ENGINE, **body.policy}
    s = Scenario(network_id=body.network_id, name=body.name, horizon=body.horizon, seed=body.seed,
                 disruptions=[d.model_dump() for d in body.disruptions], policy=policy)
    db.add(s)
    db.commit()
    return scen_out(s, db)


@app.get("/api/scenarios")
def list_scenarios(network_id: int | None = None, limit: int = Query(limits.MAX_PAGE, ge=1, le=limits.MAX_PAGE),
                   offset: int = Query(0, ge=0, le=limits.MAX_ID), db: Session = Depends(get_db)):
    q = select(Scenario).order_by(Scenario.id.desc())
    if network_id is not None:
        q = q.where(Scenario.network_id == network_id)
    if network_id is not None and not limits.in_id_range(network_id):
        return []
    return [scen_out(s, db) for s in db.scalars(q.limit(limit).offset(offset))]


@app.get("/api/scenarios/{sid}")
def get_scenario(sid: int, db: Session = Depends(get_db)):
    return scen_out(get_or_404(db, Scenario, sid), db)


@app.post("/api/scenarios/{sid}/run", status_code=201)
def run_scenario(sid: int, db: Session = Depends(get_db)):
    s = get_or_404(db, Scenario, sid)
    net = get_or_404(db, Network, s.network_id)
    require_active(net)
    require_ready(net)
    work = limits.work_error(len(net.lanes), s.horizon)           # the network may have been edited since the scenario was created
    if work:
        raise HTTPException(422, {"errors": [work]})
    engine_cls = AgentSimulation if engine_of(s.policy) == "agent" else Simulation
    try:
        sim = engine_cls([NodeSpec.from_dict(n) for n in net.nodes], [LaneSpec.from_dict(l) for l in net.lanes],
                         s.horizon, s.seed, [Disruption.from_dict(d) for d in s.disruptions], s.policy)
    except ValueError as e:
        raise HTTPException(422, {"errors": str(e).split("; ")})
    t0 = time.perf_counter()
    res = sim.run()
    ms = round((time.perf_counter() - t0) * 1000, 1)
    run = Run(scenario_id=sid, status="completed", metrics=res["metrics"], timeseries=res["timeseries"],
              duration_ms=ms, network_snapshot=build_snapshot(net, s))        # written once; nothing ever updates it
    db.add(run)
    db.flush()
    db.execute(EventRow.__table__.insert(), [{**e, "run_id": run.id} for e in res["events"]])
    if res.get("decisions"):
        db.execute(DecisionRow.__table__.insert(), [{**d, "run_id": run.id} for d in res["decisions"]])
    db.commit()
    out = run_out(run)
    if engine_of(s.policy) == "legacy":                   # PC-36: say what the legacy engine cannot do on this network
        out["warnings"] = legacy_engine_warnings([NodeSpec.from_dict(n) for n in net.nodes], [LaneSpec.from_dict(l) for l in net.lanes])
    return out


# ---- background jobs (PC-07) ----------------------------------------------------------------------------------------------
def _iso(t: datetime | None) -> str | None:
    """Naive UTC ISO string, identical whether the row was just written (timezone-aware default) or read back from SQLite."""
    return t.replace(tzinfo=None).isoformat() if t else None


def job_out(j: Job, with_snapshot: bool = False) -> dict:
    sc = (j.snapshot or {}).get("scenario") or {}
    out = {"id": j.id, "scenario_id": j.scenario_id, "scenario_name": sc.get("name"), "network_id": (j.snapshot or {}).get("network_id"),
           "network_name": (j.snapshot or {}).get("name"), "network_hash": (j.snapshot or {}).get("hash"), "engine": j.engine,
           "status": j.status, "horizon": sc.get("horizon"), "seed": sc.get("seed"), "work": j.work,
           "progress": {"day": j.progress_day, "total": j.progress_total,
                        "fraction": (1.0 if j.status == jobs.COMPLETED else (j.progress_day / j.progress_total if j.progress_total else 0.0))},
           "created_at": _iso(j.created_at), "started_at": _iso(j.started_at), "finished_at": _iso(j.finished_at), "cancel_requested": bool(j.cancel_requested),
           "attempts": j.attempts, "error": j.error, "run_id": j.run_id, "retry_of": j.retry_of}
    if with_snapshot:
        out["network"] = j.snapshot
    return out


@app.post("/api/scenarios/{sid}/jobs")
def submit_job(sid: int, response: Response, idempotency_key: str | None = Header(None, max_length=120), db: Session = Depends(get_db)):
    """Queue a background run of a scenario. The network and scenario are frozen NOW; later edits do not affect the job.
    201 = new job; 200 = an equivalent job (same Idempotency-Key, or the same frozen configuration still queued/running) is returned."""
    s = get_or_404(db, Scenario, sid)
    if idempotency_key:
        prior = db.scalar(select(Job).where(Job.idempotency_key == idempotency_key))
        if prior is not None:
            if prior.scenario_id != sid:
                raise HTTPException(409, {"errors": ["this Idempotency-Key was already used for a different scenario"]})
            response.status_code = 200
            return job_out(prior)
    net = get_or_404(db, Network, s.network_id)
    require_active(net)
    require_ready(net)
    work = limits.job_work_error(len(net.lanes), s.horizon)
    if work:
        raise HTTPException(422, {"errors": [work]})
    snap = build_snapshot(net, s)
    try:
        jobs.build_engine(snap)                        # refuse a configuration the engine rejects now, not after waiting in the queue
    except ValueError as e:
        raise HTTPException(422, {"errors": str(e).split("; ")})
    dup = jobs.find_duplicate(db, sid, snap["hash"], snap["scenario"])
    if dup is not None:
        response.status_code = 200
        return {**job_out(dup), "deduplicated": True}
    if jobs.active_count(db) >= limits.MAX_ACTIVE_JOBS:
        raise HTTPException(429, {"errors": [f"too many jobs are waiting or running ({limits.MAX_ACTIVE_JOBS}); wait for some to finish or cancel some"]})
    try:
        job = jobs.create_job(db, sid, snap, key=idempotency_key or None)
    except IntegrityError:                             # two submissions with the same key raced
        db.rollback()
        prior = db.scalar(select(Job).where(Job.idempotency_key == idempotency_key))
        if prior is None:
            raise
        response.status_code = 200
        return job_out(prior)
    response.status_code = 201
    return job_out(job)


@app.get("/api/jobs")
def list_jobs(status: Literal["queued", "running", "completed", "failed", "cancelled", "active", "all"] = "all",
              scenario_id: int | None = None, network_id: int | None = None,
              limit: int = Query(limits.MAX_PAGE, ge=1, le=limits.MAX_PAGE),
              offset: int = Query(0, ge=0, le=limits.MAX_ID), db: Session = Depends(get_db)):
    q = select(Job).order_by(Job.id.desc())
    if status == "active":
        q = q.where(Job.status.in_(jobs.ACTIVE))
    elif status != "all":
        q = q.where(Job.status == status)
    if scenario_id is not None:
        if not limits.in_id_range(scenario_id):
            return []
        q = q.where(Job.scenario_id == scenario_id)
    if network_id is not None:
        if not limits.in_id_range(network_id):
            return []
        q = q.where(Job.network_id == network_id)
    return [job_out(j) for j in db.scalars(q.limit(limit).offset(offset))]


@app.get("/api/jobs/{jid}")
def get_job(jid: int, db: Session = Depends(get_db)):
    return job_out(get_or_404(db, Job, jid))


@app.get("/api/jobs/{jid}/run")
def get_job_run(jid: int, db: Session = Depends(get_db)):
    """The run a completed job produced (same body as GET /api/runs/{id})."""
    j = get_or_404(db, Job, jid)
    if j.status != jobs.COMPLETED or j.run_id is None:
        raise HTTPException(409, {"errors": [f"job {jid} has no result: it is {j.status}"]})
    return run_out(get_or_404(db, Run, j.run_id))


@app.post("/api/jobs/{jid}/cancel")
def cancel_job(jid: int, db: Session = Depends(get_db)):
    """Queued: cancelled at once. Running: cancellation is requested and takes effect within about a second. Finished: 409."""
    j = get_or_404(db, Job, jid)
    if j.status in jobs.TERMINAL:
        raise HTTPException(409, {"errors": [f"job {jid} is already {j.status}"]})
    return job_out(jobs.cancel(db, jid))


@app.post("/api/jobs/{jid}/retry", status_code=201)
def retry_job(jid: int, db: Session = Depends(get_db)):
    """A new job from the stored snapshot of a failed or cancelled one (not the current network)."""
    j = get_or_404(db, Job, jid)
    if j.status not in (jobs.FAILED, jobs.CANCELLED):
        raise HTTPException(409, {"errors": [f"only a failed or cancelled job can be retried; job {jid} is {j.status}"]})
    if db.get(Scenario, j.scenario_id) is None:
        raise HTTPException(409, {"errors": ["the scenario of this job no longer exists, so its result could not be filed; submit a new scenario"]})
    if jobs.active_count(db) >= limits.MAX_ACTIVE_JOBS:
        raise HTTPException(429, {"errors": [f"too many jobs are waiting or running ({limits.MAX_ACTIVE_JOBS})"]})
    return job_out(jobs.create_job(db, j.scenario_id, j.snapshot, retry_of=j.id))


# ---- Monte-Carlo batches and paired-baseline experiments (PC-08) -------------------------------------------------------------
def batch_out(b: Batch, db: Session, with_results: bool = False) -> dict:
    c = montecarlo.counts(db, b.id)
    snap = b.snapshot or {}
    out = {"id": b.id, "scenario_id": b.scenario_id, "scenario_name": (snap.get("scenario") or {}).get("name"), "network_id": b.network_id,
           "network_name": snap.get("name"), "network_hash": snap.get("hash"), "name": b.name, "mode": b.mode, "status": b.status,
           "n_trials": b.n_trials, "seed_strategy": b.seed_strategy, "base_seed": b.base_seed, "confidence": b.confidence, "work": b.work,
           "arms": b.arms, "engines": {k: montecarlo.arm_engine(v) for k, v in b.arms.items() if v},
           "warnings": montecarlo.design_warnings(b.mode, b.arms),
           "progress": {**c, "total": b.n_trials, "finished": c["completed"] + c["failed"] + c["cancelled"],
                        "fraction": (c["completed"] + c["failed"] + c["cancelled"]) / b.n_trials if b.n_trials else 0.0},
           "created_at": _iso(b.created_at), "started_at": _iso(b.started_at), "finished_at": _iso(b.finished_at),
           "cancel_requested": bool(b.cancel_requested), "error": b.error}
    if with_results:
        trials = db.scalars(select(BatchTrial).where(BatchTrial.batch_id == b.id).order_by(BatchTrial.idx)).all()
        out["results"] = montecarlo.aggregate(b, list(trials))
    return out


def trial_out(t: BatchTrial) -> dict:
    return {"idx": t.idx, "seed": t.seed, "status": t.status, "attempts": t.attempts, "started_at": _iso(t.started_at), "finished_at": _iso(t.finished_at),
            "duration_ms": t.duration_ms, "error": t.error, "result": t.result}


@app.post("/api/scenarios/{sid}/batches")
def submit_batch(sid: int, body: BatchIn, response: Response, idempotency_key: str | None = Header(None, max_length=120),
                 db: Session = Depends(get_db)):
    """Queue a Monte-Carlo batch (`mode: monte_carlo`) or a paired-baseline experiment (`mode: paired`) of a scenario.
    The scenario's own seed is NOT used: trial seeds come from `seed_strategy` (sequential from `base_seed`, default the scenario's seed, or explicit)."""
    s = get_or_404(db, Scenario, sid)
    if idempotency_key:
        prior = db.scalar(select(Batch).where(Batch.idempotency_key == idempotency_key))
        if prior is not None:
            if prior.scenario_id != sid:
                raise HTTPException(409, {"errors": ["this Idempotency-Key was already used for a different scenario"]})
            response.status_code = 200
            return batch_out(prior, db)
    net = get_or_404(db, Network, s.network_id)
    require_active(net)
    require_ready(net)
    errs: list[str] = []
    if body.mode == "monte_carlo" and body.baseline is not None:
        errs.append("a baseline arm only makes sense for mode 'paired'")
    cfg = {"horizon": s.horizon, "disruptions": s.disruptions, "policy": s.policy}
    specs = [NodeSpec.from_dict(n) for n in net.nodes]
    types = {n["key"]: n["type"] for n in net.nodes}
    t_in, b_in = body.treatment, body.baseline
    arms: dict[str, dict | None] = {"treatment": montecarlo.arm_config(cfg, None if t_in is None or t_in.disruptions is None else
                                                                        [d.model_dump() for d in t_in.disruptions], t_in.policy if t_in else {}),
                                    "baseline": None}
    if body.mode == "paired":
        arms["baseline"] = montecarlo.arm_config(cfg, [] if b_in is None or b_in.disruptions is None else [d.model_dump() for d in b_in.disruptions],
                                                 b_in.policy if b_in else {})
        if arms["baseline"] == arms["treatment"]:
            errs.append("the baseline and the treatment are identical: every difference would be exactly zero. Give the treatment a disruption "
                        "or a policy that the baseline does not have")
    for name, a in arms.items():
        if a is None:
            continue
        ds = [Disruption.from_dict(d) for d in a["disruptions"]]
        errs += [f"{name}: {e}" for e in validate_disruptions(specs, ds) + validate_policy(a["policy"])]
        if name == "treatment" or a["disruptions"] != arms["treatment"]["disruptions"]:
            class _D:                                  # limits.disruption_errors reads attributes
                def __init__(self, d): self.__dict__.update(d)
            errs += [f"{name}: {e}" for e in limits.disruption_errors([_D(d) for d in a["disruptions"]], types, a["horizon"])]
    base_seed = body.base_seed if body.base_seed is not None else s.seed
    seeds, seed_errs = montecarlo.derive_seeds(body.seed_strategy, body.trials, base_seed, body.seeds)
    errs += seed_errs
    n_arms = sum(1 for a in arms.values() if a)
    work = body.trials * n_arms * len(net.lanes) * s.horizon
    if work > limits.MAX_BATCH_LANE_DAYS:
        errs.append(f"this experiment is too large: {body.trials} trials x {n_arms} arm(s) x {len(net.lanes)} lanes x {s.horizon} days = {work:,} "
                    f"lane-days (limit {limits.MAX_BATCH_LANE_DAYS:,}). Use fewer trials, a shorter horizon or a smaller network")
    if errs:
        raise HTTPException(422, {"errors": errs})
    snap = build_snapshot(net, s)
    for name, a in arms.items():                       # the engine must accept every arm now, not after waiting in the queue
        if a is not None:
            try:
                jobs.build_engine({"nodes": snap["nodes"], "lanes": snap["lanes"], "scenario": {**a, "seed": seeds[0]}})
            except ValueError as e:
                raise HTTPException(422, {"errors": [f"{name}: {m}" for m in str(e).split("; ")]})
    active = db.scalar(select(func.count()).select_from(Batch).where(Batch.status.in_(montecarlo.ACTIVE))) or 0
    if active >= limits.MAX_ACTIVE_BATCHES:
        raise HTTPException(429, {"errors": [f"too many Monte-Carlo batches are waiting or running ({limits.MAX_ACTIVE_BATCHES})"]})
    try:
        b = montecarlo.create_batch(db, scenario_id=sid, snapshot=snap, arms=arms, mode=body.mode, name=body.name or s.name, seeds=seeds,
                                    strategy=body.seed_strategy, base_seed=base_seed if body.seed_strategy == "sequential" else None,
                                    confidence=body.confidence, key=idempotency_key or None)
    except IntegrityError:
        db.rollback()
        prior = db.scalar(select(Batch).where(Batch.idempotency_key == idempotency_key))
        if prior is None:
            raise
        response.status_code = 200
        return batch_out(prior, db)
    response.status_code = 201
    return batch_out(b, db)


@app.get("/api/batches")
def list_batches(status: Literal["queued", "running", "completed", "failed", "cancelled", "active", "all"] = "all",
                 scenario_id: int | None = None, network_id: int | None = None,
                 limit: int = Query(limits.MAX_PAGE, ge=1, le=limits.MAX_PAGE), offset: int = Query(0, ge=0, le=limits.MAX_ID),
                 db: Session = Depends(get_db)):
    q = select(Batch).order_by(Batch.id.desc())
    if status == "active":
        q = q.where(Batch.status.in_(montecarlo.ACTIVE))
    elif status != "all":
        q = q.where(Batch.status == status)
    for col, v in ((Batch.scenario_id, scenario_id), (Batch.network_id, network_id)):
        if v is not None:
            if not limits.in_id_range(v):
                return []
            q = q.where(col == v)
    return [batch_out(b, db) for b in db.scalars(q.limit(limit).offset(offset))]


@app.get("/api/batches/{bid}")
def get_batch(bid: int, db: Session = Depends(get_db)):
    return batch_out(get_or_404(db, Batch, bid), db, with_results=True)


@app.get("/api/batches/{bid}/trials")
def batch_trials(bid: int, status: Literal["queued", "running", "completed", "failed", "cancelled"] | None = None,
                 limit: int = Query(limits.MAX_PAGE, ge=1, le=limits.MAX_PAGE), offset: int = Query(0, ge=0, le=limits.MAX_ID),
                 db: Session = Depends(get_db)):
    get_or_404(db, Batch, bid)
    q = select(BatchTrial).where(BatchTrial.batch_id == bid).order_by(BatchTrial.idx)
    if status:
        q = q.where(BatchTrial.status == status)
    return [trial_out(t) for t in db.scalars(q.limit(limit).offset(offset))]


def _trial_or_404(db: Session, bid: int, idx: int) -> BatchTrial:
    get_or_404(db, Batch, bid)
    t = db.scalar(select(BatchTrial).where(BatchTrial.batch_id == bid, BatchTrial.idx == idx))
    if t is None:
        raise HTTPException(404, f"Trial {idx} of batch {bid} not found")
    return t


@app.get("/api/batches/{bid}/trials/{idx}")
def batch_trial(bid: int, idx: int, db: Session = Depends(get_db)):
    return trial_out(_trial_or_404(db, bid, idx))


@app.post("/api/batches/{bid}/cancel")
def cancel_batch(bid: int, db: Session = Depends(get_db)):
    """Queued trials are cancelled now, running trials stop within about a second, completed trials and their statistics are kept."""
    b = get_or_404(db, Batch, bid)
    if b.status in montecarlo.TERMINAL:
        raise HTTPException(409, {"errors": [f"batch {bid} is already {b.status}"]})
    return batch_out(montecarlo.cancel_batch(db, bid), db)


@app.post("/api/batches/{bid}/retry-failed")
def retry_failed_trials(bid: int, db: Session = Depends(get_db)):
    """Re-queue the failed trials (same seeds, same frozen configuration). Completed trials are never re-run."""
    b = get_or_404(db, Batch, bid)
    if b.cancel_requested:
        raise HTTPException(409, {"errors": ["this batch was cancelled; submit a new batch instead"]})
    if not montecarlo.retry_failed(db, bid):
        raise HTTPException(409, {"errors": [f"batch {bid} has no failed trials"]})
    db.expire_all()
    return batch_out(db.get(Batch, bid), db)


@app.post("/api/batches/{bid}/trials/{idx}/jobs", status_code=201)
def trial_as_job(bid: int, idx: int, arm: Literal["treatment", "baseline"] = "treatment", db: Session = Depends(get_db)):
    """Re-run one arm of one trial as an ordinary background job (full time series, events, decision trace): the reproduction of that trial."""
    b = get_or_404(db, Batch, bid)
    t = _trial_or_404(db, bid, idx)
    cfg = b.arms.get(arm)
    if cfg is None:
        raise HTTPException(409, {"errors": [f"batch {bid} has no {arm} arm"]})
    if jobs.active_count(db) >= limits.MAX_ACTIVE_JOBS:
        raise HTTPException(429, {"errors": [f"too many jobs are waiting or running ({limits.MAX_ACTIVE_JOBS})"]})
    snap = {**b.snapshot, "captured_at": datetime.now(timezone.utc).isoformat(),
            "scenario": {**b.snapshot["scenario"], **cfg, "seed": t.seed, "name": f"{b.name or b.snapshot['scenario']['name']} · batch {b.id} · trial {idx} · {arm}"}}
    return job_out(jobs.create_job(db, b.scenario_id, snap))


@app.get("/api/runs")
def list_runs(scenario_id: int | None = None, network_id: int | None = None, limit: int = Query(limits.MAX_PAGE, ge=1, le=limits.MAX_PAGE),
              offset: int = Query(0, ge=0, le=limits.MAX_ID), db: Session = Depends(get_db)):
    """All runs, newest first; `network_id` shows one network's history (works for archived networks too)."""
    q = select(Run).order_by(Run.id.desc())
    if scenario_id is not None:
        q = q.where(Run.scenario_id == scenario_id)
    if network_id is not None:
        q = q.where(Run.scenario_id.in_(select(Scenario.id).where(Scenario.network_id == network_id)))
    if any(i is not None and not limits.in_id_range(i) for i in (scenario_id, network_id)):
        return []
    return [run_out(r, with_ts=False) for r in db.scalars(q.limit(limit).offset(offset))]


@app.get("/api/runs/{rid}")
def get_run(rid: int, db: Session = Depends(get_db)):
    return run_out(get_or_404(db, Run, rid))


@app.get("/api/runs/{rid}/events")
def run_events(rid: int, type: str | None = None, node: str | None = None, day_from: int | None = Query(None, ge=0, le=limits.MAX_ID),
               day_to: int | None = Query(None, ge=0, le=limits.MAX_ID), limit: int = Query(500, ge=1, le=5000),
               offset: int = Query(0, ge=0, le=limits.MAX_ID),
               db: Session = Depends(get_db)):
    get_or_404(db, Run, rid)
    q = select(EventRow).where(EventRow.run_id == rid)
    if type:
        q = q.where(EventRow.type == type)
    if node:
        q = q.where((EventRow.node == node) | (EventRow.target == node))
    if day_from is not None:
        q = q.where(EventRow.day >= day_from)
    if day_to is not None:
        q = q.where(EventRow.day <= day_to)
    rows = db.scalars(q.order_by(EventRow.day, EventRow.id).offset(offset).limit(limit))
    return [{"day": e.day, "type": e.type, "node": e.node, "target": e.target, "qty": e.qty, "reason": e.reason}
            for e in rows]


@app.get("/api/runs/{rid}/decisions")
def run_decisions(rid: int, agent: str | None = None, kind: str | None = None, day_from: int | None = Query(None, ge=0, le=limits.MAX_ID),
                  day_to: int | None = Query(None, ge=0, le=limits.MAX_ID), limit: int = Query(200, ge=1, le=2000),
                  offset: int = Query(0, ge=0, le=limits.MAX_ID),
                  db: Session = Depends(get_db)):
    """An agent's own decision trace (agent engine runs). `total` ignores limit/offset."""
    get_or_404(db, Run, rid)
    q = select(DecisionRow).where(DecisionRow.run_id == rid)
    if agent:
        q = q.where(DecisionRow.agent == agent)
    if kind:
        q = q.where(DecisionRow.kind == kind)
    if day_from is not None:
        q = q.where(DecisionRow.day >= day_from)
    if day_to is not None:
        q = q.where(DecisionRow.day <= day_to)
    total = db.scalar(select(func.count()).select_from(q.subquery()))
    kinds = dict(db.execute(select(DecisionRow.kind, func.count()).where(DecisionRow.run_id == rid, *(
        [DecisionRow.agent == agent] if agent else [])).group_by(DecisionRow.kind)).all())
    rows = db.scalars(q.order_by(DecisionRow.day, DecisionRow.id).offset(offset).limit(limit))
    return {"total": total, "kinds": kinds,
            "items": [{"day": d.day, "agent": d.agent, "kind": d.kind, "reason": d.reason, "detail": d.detail} for d in rows]}


def _flat(m):
    return {"fill_rate": m["fill_rate"], "lost_sales": m["lost_sales"], "stockout_days": m["stockout_days"],
            "avg_inventory": m["avg_inventory"], "total_cost": m["costs"]["total"],
            "operating_cost": m["costs"]["operating"],
            # None (not 0) when the engine cannot price sales: a missing figure must never look like "zero profit"
            "gross_profit": m.get("gross_profit"), "operating_profit": m.get("operating_profit"),
            "resilience": m["resilience"]["score"]}


def scenario_info(r: Run, sc: Scenario | None) -> dict:
    """A run's scenario configuration, taken from its immutable snapshot (falling back to the scenario row only for runs
    that have no snapshot), so comparisons never depend on the network or scenario still being in its original state."""
    info = (r.network_snapshot or {}).get("scenario")
    if info:
        return {"network_id": r.network_snapshot.get("network_id"), **info}
    if sc is None:
        raise HTTPException(422, {"errors": [f"run {r.id} has no scenario information and cannot be compared"]})
    return {"network_id": sc.network_id, "name": sc.name, "horizon": sc.horizon, "seed": sc.seed,
            "disruptions": sc.disruptions, "policy": sc.policy}


@app.post("/api/compare")
def compare(body: CompareIn, db: Session = Depends(get_db)):
    runs = [get_or_404(db, Run, i) for i in body.run_ids]
    info = {r.id: scenario_info(r, db.get(Scenario, r.scenario_id)) for r in runs}
    if len({i["network_id"] for i in info.values()}) > 1:
        raise HTTPException(422, {"errors": ["runs belong to different networks and cannot be compared"]})
    if len({i["horizon"] for i in info.values()}) > 1:
        raise HTTPException(422, {"errors": ["runs have different horizons and cannot be compared"]})
    snaps = [r.network_snapshot for r in runs]
    if len({snapshot_hash(sn) for sn in snaps if sn}) > 1:
        raise HTTPException(422, {"errors": ["runs were executed on different network topologies or parameters "
                                             "and cannot be compared"]})
    warnings = []
    if any(sn is None for sn in snaps):
        warnings.append("some runs have no stored network snapshot, so their topology could not be verified")
    if len({(r.metrics or {}).get("metrics_version", 1) for r in runs}) > 1:
        warnings.append("runs were computed with different metric definitions (profit, resilience and bullwhip changed on "
                        "2026-11-16, and resilience recovery changed again in metrics version 3 / PC-42, see docs/METRICS_METHODOLOGY.md): "
                        "those figures are not comparable across these runs")
    for r in runs:                                                      # PC-06: BOM runs stored before the production rule was fixed
        boms = [n.get("bom_ratio", 1) for n in ((r.network_snapshot or {}).get("nodes") or []) if n.get("type") == "manufacturer"]
        if any(b != 1 for b in boms) and "raw_consumed" not in ((r.metrics or {}).get("conservation") or {}):
            warnings.append(f"run {r.id} has a manufacturer with bom_ratio != 1 and was computed before 2026-11-16, when raw-material "
                            "consumption was rounded per batch (see docs/METRICS_METHODOLOGY.md §8): its production and profit are not "
                            "comparable with newer runs")
    if any((r.metrics or {}).get("gross_profit") is None for r in runs):
        warnings.append("profit is not available for some runs (the legacy engine can price sales only when a retailer has a "
                        "unit_price): shown as blank, not as zero")
    if len({i["seed"] for i in info.values()}) > 1:
        warnings.append("runs use different seeds: differences include random demand/lateness noise, not just the scenario")
    b = _flat(runs[0].metrics)
    out = []
    for r in runs:
        sc = info[r.id]
        f = _flat(r.metrics)
        out.append({"run_id": r.id, "scenario": sc["name"], "metrics": f,
                    "disruptions": sc["disruptions"], "policy": sc["policy"], "seed": sc["seed"],
                    "network_hash": snapshot_hash(r.network_snapshot),
                    "delta_vs_first": {k: (round(f[k] - b[k], 4) if f[k] is not None and b[k] is not None else None) for k in f},
                    "timeseries": [{"day": t["day"], "fill_rate": t["fill_rate"], "inventory": t["inventory"]}
                                   for t in r.timeseries]})
    return {"rows": out, "warnings": warnings}
