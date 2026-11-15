"""Monte-Carlo batches and paired-baseline experiments (PC-08), executed by the same worker threads as ordinary jobs (supplymind/jobs.py).

A *batch* freezes a network + scenario and an experiment design; its *trials* are rows (one per seed) that workers claim atomically.
A trial runs one engine run per *arm*: `treatment` always, plus `baseline` for paired experiments, both with the trial's seed.
Both engines draw randomness statelessly, keyed by (seed, node, purpose, day[, buyer]) (see docs/METRICS_METHODOLOGY.md §9), so two arms with the
same seed see the same underlying uniform draws for demand and supplier hiccups whatever else differs ("common random numbers").

Scheduling: ordinary jobs always have priority (`Workers` tries a job first); at most `trial_slots()` trials run at once, so with the default
two workers one worker is always free for ordinary jobs. Lifecycle of a trial: queued -> running -> completed | failed | cancelled.
A batch is derived from its trials (`refresh_batch`): queued, running, completed (all trials completed), failed (finished, some failed;
partial results are still reported and flagged), cancelled.
"""
from __future__ import annotations

import logging
import os
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, sessionmaker

from . import jobs, mcstats
from .engine import recovery
from .engine.metrics import ABSORBED_SCORE
from .orm import Batch, BatchTrial

log = logging.getLogger("supplymind.montecarlo")

QUEUED, RUNNING, COMPLETED, FAILED, CANCELLED = jobs.QUEUED, jobs.RUNNING, jobs.COMPLETED, jobs.FAILED, jobs.CANCELLED
ACTIVE = (QUEUED, RUNNING)
TERMINAL = (COMPLETED, FAILED, CANCELLED)

# metric key -> (label, higher_is_better). None = neither direction is "better" (reported, but no win/loss count).
METRICS: dict[str, tuple[str, bool | None]] = {
    "fill_rate": ("Fill rate", True),
    "service_days": ("Service level (share of days without a stockout)", True),
    "lost_sales": ("Lost sales (units)", False),
    "revenue": ("Revenue", True),
    "gross_profit": ("Gross profit", True),
    "operating_profit": ("Operating profit", True),
    "avg_inventory": ("Average inventory (units)", None),
    "purchase_cost": ("Purchasing cost (supplier price paid)", None),
    "transport_cost": ("Transport cost", None),
    "supplier_hhi": ("Supplier concentration (Herfindahl index of ordered units, buyers with a choice; 1 = one supplier)", None),
    "max_supplier_share": ("Largest supplier share of ordered units (PC-49 denominator: units ordered from all suppliers)", None),
    "supplier_switches": ("Primary-source switches (decision stability: fewer = steadier)", None),
    "conc_hhi_requested": ("PC-51 supplier-tier HHI of REQUESTED units (buyer-weighted; ledger `ordered`, re-orders included)", None),
    "conc_hhi_accepted": ("PC-51 supplier-tier HHI of ACCEPTED units (buyer-weighted; rejected/ignored units excluded)", None),
    "conc_hhi_received": ("PC-51 supplier-tier HHI of RECEIVED units (buyer-weighted)", None),
    "conc_shift_hhi": ("PC-51 accepted minus requested HHI (> 0: rejection concentrated dependence)", None),
    "conc_top1_accepted": ("PC-51 largest supplier's share of accepted units (buyer-weighted)", None),
    "conc_top2_accepted": ("PC-51 two largest suppliers' share of accepted units (buyer-weighted)", None),
    "conc_active_accepted": ("PC-51 suppliers actually contributing accepted units (buyer-weighted mean)", None),
    "conc_hhi_intended": ("PC-55 supplier-tier HHI of ORIGINAL INTENT (fresh requirements by first-attempt supplier, counted once; buyer-weighted)", None),
    "conc_shift_intended_to_accepted": ("PC-55 accepted minus intended HHI (> 0: the accepted allocation is more concentrated than the original intent)", None),
    "reorder_share": ("PC-55 share of ordered units that re-cover quantity known to be unmet (retries + reallocations) in the supplier tier", None),
    "rejection_rate": ("PC-51 rejected units / units that reached a supplier (supplier tier, buyers with a choice)", None),
    "unserved_rate": ("PC-51 (rejected + ignored) units / units that reached a supplier", None),
    "unmet_units": ("Units suppliers could not accept (unmet orders)", None),
    "min_inventory": ("Lowest system inventory (units, any day)", None),
    "detection_lag": ("Supplier-failure detection lag (days; agent engine)", None),
}
DERIVED = {"service_retained": ("Service retained (treatment fill rate / baseline fill rate)", True)}
ABSORBED_CHECK_UNITS = 1            # noise allowance (units) on top of what the label itself tolerates: "absorbed" permits losing up to (1 - 0.99) of the disruption window's normal service
_claim_lock = threading.Lock()


def trial_slots() -> int:
    try:
        return max(1, int(os.environ.get("SUPPLYMIND_MC_SLOTS", "")))
    except ValueError:
        return max(1, jobs.worker_count() - 1)


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


# ---- design ---------------------------------------------------------------------------------------------------------------------
def derive_seeds(strategy: str, trials: int, base_seed: int, explicit: list[int] | None) -> tuple[list[int], list[str]]:
    """Seeds of the trials, and errors. `sequential`: base, base+1, ...; `explicit`: the given list (unique)."""
    from . import limits
    if strategy == "explicit":
        if not explicit or len(explicit) != trials:
            return [], [f"seed_strategy 'explicit' needs exactly {trials} seeds (one per trial)"]
        if len(set(explicit)) != len(explicit):
            return [], ["explicit seeds must be distinct: a repeated seed would repeat the same random conditions"]
        bad = [s for s in explicit if not limits.SEED_MIN <= s <= limits.SEED_MAX]
        return ([], [f"seeds must be between {limits.SEED_MIN} and {limits.SEED_MAX}"]) if bad else (list(explicit), [])
    seeds = [base_seed + i for i in range(trials)]
    if seeds[-1] > limits.SEED_MAX:
        return [], [f"base_seed {base_seed} + {trials} trials exceeds the largest seed {limits.SEED_MAX}"]
    return seeds, []


def arm_config(scenario_cfg: dict, disruptions: list[dict] | None, policy_overrides: dict) -> dict:
    return {"horizon": scenario_cfg["horizon"],
            "disruptions": [dict(d) for d in (scenario_cfg["disruptions"] if disruptions is None else disruptions)],
            "policy": {**(scenario_cfg.get("policy") or {}), **policy_overrides}}


def arm_engine(cfg: dict) -> str:
    return jobs.engine_name(cfg.get("policy"))


def design_warnings(mode: str, arms: dict) -> list[str]:
    """Statements the user must see next to the numbers."""
    w = []
    t, b = arms["treatment"], arms.get("baseline")
    if mode == "monte_carlo":
        w.append("Monte-Carlo summary of ONE configuration: it shows the spread over random conditions, not whether it is better than anything.")
    if b is not None:
        if arm_engine(b) != arm_engine(t):
            w.append("The two arms use DIFFERENT ENGINES (legacy: central rules, single sourcing, capacity-blind; agent: independent agents with "
                     "delayed messages). Differences come from their different operating assumptions, not only from 'intelligence'. Their demand "
                     "streams are also NOT matched (the engines key their random draws differently), so pairs are not common-random-number pairs.")
        if b["disruptions"] and not t["disruptions"]:
            w.append("The baseline has disruptions and the treatment has none: differences are the effect of REMOVING the disruption.")
        if any(d["type"] == "demand_spike" for d in t["disruptions"] + b["disruptions"]):
            w.append("A demand spike changes the Poisson mean, not the underlying uniform draw: demand is coupled between the arms but not identical.")
    return w


# ---- summarising one engine run ------------------------------------------------------------------------------------------------
def summarize(metrics: dict, horizon: int, timeseries: list[dict] | None = None) -> dict[str, Any]:
    """The scalar KPIs kept per trial and arm (full event logs are deliberately not stored; any trial can be re-run as a normal job)."""
    res = metrics.get("resilience") or {}
    stock = metrics.get("stockout_days")
    out: dict[str, Any] = {k: metrics.get(k) for k in ("fill_rate", "lost_sales", "revenue", "gross_profit", "operating_profit", "avg_inventory",
                                                       "total_demand", "total_served")}
    inv = [r.get("inventory") for r in (timeseries or []) if mcstats.is_finite(r.get("inventory"))]
    costs = metrics.get("costs") or {}
    out["purchase_cost"], out["transport_cost"] = costs.get("purchase"), costs.get("transport")
    src = metrics.get("sourcing") or {}
    out["supplier_hhi"], out["supplier_switches"] = src.get("hhi"), src.get("switches")
    sup = {k: v for k, v in (metrics.get("supplier_reliability") or {}).items() if isinstance(v, dict)}      # PC-43: what each supplier shipped / refused
    out["supplier_units"] = {k: v.get("units", 0) for k, v in sorted(sup.items())}
    fl = (src.get("flows") or {}).get("by_supplier") or {}                     # PC-49 (absent in runs stored before it)
    out["supplier_ordered"] = {k: v["ordered"] for k, v in sorted(fl.items())} if fl else None
    out["supplier_received"] = {k: v["received"] for k, v in sorted(fl.items())} if fl else None
    out["supplier_rejected"] = {k: v["rejected"] for k, v in sorted(fl.items())} if fl else None
    out["max_supplier_share"] = max((v["ordered_share"] for v in fl.values() if v.get("ordered_share") is not None), default=None) if fl else None
    out["flows_reconciled"] = (src.get("flows") or {}).get("reconciled")
    sysb = (((src.get("concentration") or {}).get("tiers") or {}).get("supplier") or {}).get("system")          # PC-51 (absent in runs stored before it)
    bw = lambda basis, f: ((sysb or {}).get(basis) or {}).get("buyer_weighted", {}).get(f) if sysb else None
    out["conc_hhi_requested"], out["conc_hhi_accepted"], out["conc_hhi_received"] = bw("requested", "hhi"), bw("accepted", "hhi"), bw("received", "hhi")
    out["conc_shift_hhi"] = ((sysb or {}).get("shift") or {}).get("buyer_weighted_hhi") if sysb else None
    out["conc_top1_accepted"], out["conc_top2_accepted"], out["conc_active_accepted"] = bw("accepted", "top1"), bw("accepted", "top2"), bw("accepted", "active")
    out["conc_hhi_intended"] = bw("intended", "hhi")                                                      # PC-55 (None for runs stored before it)
    out["conc_shift_intended_to_accepted"] = ((sysb or {}).get("shift_intended_to_accepted") or {}).get("buyer_weighted_hhi") if sysb else None
    out["reorder_share"] = ((sysb or {}).get("intent") or {}).get("reorder_share") if sysb else None
    out["rejection_rate"] = ((sysb or {}).get("exposure") or {}).get("rejection_rate") if sysb else None
    out["unserved_rate"] = ((sysb or {}).get("exposure") or {}).get("unserved_rate") if sysb else None
    out["unmet_units"] = sum(v.get("units_rejected", 0) for v in sup.values()) if sup else None
    out["min_inventory"] = min(inv) if inv else None                                  # the depletion low point (needs the time series)
    info = metrics.get("information") or {}
    out["detection_lag"] = info.get("avg_detection_lag") if mcstats.is_finite(info.get("avg_detection_lag")) else None
    out["service_days"] = (1.0 - stock / horizon) if isinstance(stock, (int, float)) and horizon else None
    out["resilience_outcome"] = res.get("outcome")
    out["resilience_applicable"] = res.get("applicable")
    out["recovered"] = res.get("recovered")
    out["recovery_days"] = res.get("recovery_days")
    eps = res.get("episodes") or []
    out["resilience_index"] = res.get("index")
    out["window_units"] = (res.get("totals") or {}).get("disruption_reference_units")
    out["delayed_impact"] = res.get("delayed_impact")                                  # v3: service was lost AFTER the disruption ended
    out["impact_end"] = max((e["impact_end"] for e in eps if e.get("impact_end") is not None), default=None)
    out["horizon_ended_before_recovery"] = any(e.get("horizon_ended_before_recovery") for e in eps) if eps else None
    out["recovery"] = metrics.get("recovery") or (recovery.report(res, horizon) if res else None)      # PC-52 (derived from the stored PC-42 block for runs stored before it; None without resilience data)
    for k, v in list(out.items()):                     # a non-finite number is stored as missing, never as a value
        if isinstance(v, float) and not mcstats.is_finite(v):
            out[k] = None
    return out


# ---- creation, state --------------------------------------------------------------------------------------------------------
def create_batch(db: Session, *, scenario_id: int, snapshot: dict, arms: dict, mode: str, name: str, seeds: list[int], strategy: str,
                 base_seed: int | None, confidence: float, key: str | None) -> Batch:
    work = sum(len(snapshot["lanes"]) * a["horizon"] for a in arms.values() if a) * len(seeds)
    b = Batch(scenario_id=scenario_id, network_id=snapshot.get("network_id"), name=name, mode=mode, status=QUEUED, snapshot=snapshot,
              arms=arms, n_trials=len(seeds), seed_strategy=strategy, base_seed=base_seed, confidence=confidence, work=work, idempotency_key=key)
    db.add(b)
    db.flush()
    db.add_all([BatchTrial(batch_id=b.id, idx=i, seed=s) for i, s in enumerate(seeds)])
    db.commit()
    return b


def counts(db: Session, batch_id: int) -> dict[str, int]:
    rows = db.execute(select(BatchTrial.status, func.count()).where(BatchTrial.batch_id == batch_id).group_by(BatchTrial.status)).all()
    c = {s: 0 for s in (QUEUED, RUNNING, COMPLETED, FAILED, CANCELLED)}
    c.update({s: n for s, n in rows})
    return c


def refresh_batch(db: Session, batch_id: int) -> None:
    """Derive the batch's status from its trials (idempotent; call after any trial change)."""
    b = db.get(Batch, batch_id)
    if b is None:
        return
    c = counts(db, batch_id)
    total = sum(c.values())
    now = _now()
    if c[RUNNING]:
        status = RUNNING
    elif c[QUEUED]:
        status = RUNNING if (c[COMPLETED] or c[FAILED] or c[CANCELLED]) else QUEUED
    elif c[CANCELLED] and b.cancel_requested:
        status = CANCELLED
    elif c[FAILED]:
        status = FAILED
    elif c[COMPLETED] == total:
        status = COMPLETED
    else:
        status = CANCELLED
    values: dict[str, Any] = {"status": status}
    if status in (RUNNING, COMPLETED, FAILED, CANCELLED) and b.started_at is None:
        values["started_at"] = now
    if status in TERMINAL:
        values["finished_at"] = b.finished_at or now
    else:
        values["finished_at"] = None
    if status == FAILED:
        values["error"] = {"code": "trials_failed", "message": f"{c[FAILED]} of {total} trials failed; the results below use the {c[COMPLETED]} "
                                                                 "completed trials. Retry the failed trials to complete the batch."}
    elif status in (COMPLETED, QUEUED, RUNNING):
        values["error"] = None
    db.execute(update(Batch).where(Batch.id == batch_id).values(**values))
    db.commit()


def cancel_batch(db: Session, batch_id: int) -> Batch | None:
    """Queued trials are cancelled now; running trials stop at their next progress check. Completed trials are kept."""
    now = _now()
    db.execute(update(Batch).where(Batch.id == batch_id, Batch.status.in_(ACTIVE)).values(cancel_requested=True))
    db.execute(update(BatchTrial).where(BatchTrial.batch_id == batch_id, BatchTrial.status == QUEUED)
               .values(status=CANCELLED, finished_at=now, error={"code": "cancelled", "message": "cancelled before it started"}))
    db.commit()
    refresh_batch(db, batch_id)
    db.expire_all()
    return db.get(Batch, batch_id)


def retry_failed(db: Session, batch_id: int) -> int:
    """Put failed trials back in the queue (their stored seed and configuration are unchanged). Completed trials are never re-run."""
    n = db.execute(update(BatchTrial).where(BatchTrial.batch_id == batch_id, BatchTrial.status == FAILED)
                   .values(status=QUEUED, error=None, finished_at=None, worker_id=None)).rowcount
    db.commit()
    if n:
        refresh_batch(db, batch_id)
    return n


# ---- execution ------------------------------------------------------------------------------------------------------------------
def claim_trial(SessionF: sessionmaker, worker_id: str) -> int | None:
    """Atomically move the oldest queued trial (of a batch that is not being cancelled) to running, if a trial slot is free."""
    with _claim_lock, SessionF() as db:
        if (db.scalar(select(func.count()).select_from(BatchTrial).where(BatchTrial.status == RUNNING)) or 0) >= trial_slots():
            return None
        ids = db.scalars(select(BatchTrial.id).join(Batch, Batch.id == BatchTrial.batch_id)
                         .where(BatchTrial.status == QUEUED, Batch.cancel_requested == False)          # noqa: E712
                         .order_by(BatchTrial.batch_id, BatchTrial.idx).limit(5)).all()
        for tid in ids:
            now = _now()
            n = db.execute(update(BatchTrial).where(BatchTrial.id == tid, BatchTrial.status == QUEUED)
                           .values(status=RUNNING, worker_id=worker_id, started_at=now, heartbeat_at=now, attempts=BatchTrial.attempts + 1)).rowcount
            db.commit()
            if n == 1:
                bid = db.scalar(select(BatchTrial.batch_id).where(BatchTrial.id == tid))
                refresh_batch(db, bid)
                return tid
    return None


def _finish(SessionF: sessionmaker, trial_id: int, worker_id: str, batch_id: int, status: str, *, error: dict | None = None,
            result: dict | None = None, ms: float | None = None) -> bool:
    """Guarded final write: only the worker that still owns a running trial can finish it."""
    with SessionF() as db:
        n = db.execute(update(BatchTrial).where(BatchTrial.id == trial_id, BatchTrial.status == RUNNING, BatchTrial.worker_id == worker_id)
                       .values(status=status, finished_at=_now(), error=error, result=result, duration_ms=ms)).rowcount
        db.commit()
        if n == 1:
            refresh_batch(db, batch_id)
        return n == 1


def execute_trial(SessionF: sessionmaker, trial_id: int, worker_id: str, stop: threading.Event | None = None) -> str:
    with SessionF() as db:
        t = db.get(BatchTrial, trial_id)
        if t is None or t.status != RUNNING or t.worker_id != worker_id:
            return "skipped"
        b = db.get(Batch, t.batch_id)
        bid, seed, arms, snap = b.id, t.seed, b.arms, b.snapshot
    last = [time.monotonic()]

    def progress(done: int, total: int) -> None:
        if stop is not None and stop.is_set():
            raise jobs.JobAborted(FAILED, "interrupted", "the server was shut down while this trial was running")
        if time.monotonic() - last[0] < jobs.HEARTBEAT_SECONDS:
            return
        last[0] = time.monotonic()
        with SessionF() as db:
            n = db.execute(update(BatchTrial).where(BatchTrial.id == trial_id, BatchTrial.status == RUNNING, BatchTrial.worker_id == worker_id)
                           .values(heartbeat_at=_now())).rowcount
            db.commit()
            if n != 1:
                raise jobs.JobAborted("lost", "lost", "this trial is no longer owned by this worker")
            if db.scalar(select(Batch.cancel_requested).where(Batch.id == bid)):
                raise jobs.JobAborted(CANCELLED, "cancelled", "cancelled by the user while running")

    result: dict[str, Any] = {}
    t0 = time.perf_counter()
    try:
        for arm in ("treatment", "baseline"):
            cfg = arms.get(arm)
            if cfg is None:
                result[arm] = None
                continue
            sim = jobs.build_engine({"nodes": snap["nodes"], "lanes": snap["lanes"], "scenario": {**cfg, "seed": seed}})
            res = sim.run(progress)
            result[arm] = summarize(res["metrics"], cfg["horizon"], res["timeseries"])
        ms = round((time.perf_counter() - t0) * 1000, 1)
    except jobs.JobAborted as a:
        if a.status != "lost":
            _finish(SessionF, trial_id, worker_id, bid, a.status, error={"code": a.code, "message": a.message})
        return a.status
    except ValueError as e:
        _finish(SessionF, trial_id, worker_id, bid, FAILED, error={"code": "invalid_configuration", "message": str(e)})
        return FAILED
    except Exception:
        error_id = uuid.uuid4().hex[:12]
        log.exception("trial %s failed unexpectedly (error %s)", trial_id, error_id)
        _finish(SessionF, trial_id, worker_id, bid, FAILED,
                error={"code": "internal_error", "message": "the simulation stopped unexpectedly; the trial can be retried", "error_id": error_id})
        return FAILED
    with SessionF() as db:                                      # a cancel that arrived after the last day still wins
        if db.scalar(select(Batch.cancel_requested).where(Batch.id == bid)):
            _finish(SessionF, trial_id, worker_id, bid, CANCELLED, error={"code": "cancelled", "message": "cancelled by the user while running"})
            return CANCELLED
    return COMPLETED if _finish(SessionF, trial_id, worker_id, bid, COMPLETED, result=result, ms=ms) else "lost"


def run_one_trial(SessionF: sessionmaker, worker_id: str = "inline", stop: threading.Event | None = None) -> str | None:
    tid = claim_trial(SessionF, worker_id)
    return None if tid is None else execute_trial(SessionF, tid, worker_id, stop)


def run_all_trials(SessionF: sessionmaker, worker_id: str = "inline") -> int:
    n = 0
    while run_one_trial(SessionF, worker_id) is not None:
        n += 1
    return n


# ---- recovery ---------------------------------------------------------------------------------------------------------------
def _fail_running(SessionF: sessionmaker, where: Any, code: str, message: str) -> int:
    with SessionF() as db:
        ids = db.execute(select(BatchTrial.id, BatchTrial.batch_id).where(BatchTrial.status == RUNNING, where)).all()
        if not ids:
            return 0
        db.execute(update(BatchTrial).where(BatchTrial.id.in_([i for i, _ in ids]), BatchTrial.status == RUNNING)
                   .values(status=FAILED, finished_at=_now(), error={"code": code, "message": message}))
        db.commit()
        for bid in {b for _, b in ids}:
            refresh_batch(db, bid)
        return len(ids)


def fail_interrupted(SessionF: sessionmaker) -> int:
    """At start-up: trials still `running` belong to a dead process. They are failed (retryable), never completed."""
    return _fail_running(SessionF, BatchTrial.id > 0, "interrupted", "the server stopped while this trial was running; retry the failed trials")


def sweep_stale(SessionF: sessionmaker, stale_after: float | None = None) -> int:
    cutoff = _now() - timedelta(seconds=jobs.STALE_SECONDS if stale_after is None else stale_after)
    return _fail_running(SessionF, BatchTrial.heartbeat_at < cutoff, "stalled", "the worker stopped responding; retry the failed trials")


# ---- results ------------------------------------------------------------------------------------------------------------------
def aggregate(batch: Batch, trials: list[BatchTrial]) -> dict[str, Any]:
    """Statistics over the COMPLETED trials (computed on demand from the stored per-trial summaries, never stored, so they cannot go stale)."""
    done = [t for t in trials if t.status == COMPLETED and t.result]
    paired = batch.mode == "paired"
    c = batch.confidence
    treat = [t.result["treatment"] for t in done]
    base = [t.result.get("baseline") for t in done] if paired else []
    out: dict[str, Any] = {"mode": batch.mode, "confidence": c, "trials_completed": len(done), "trials_total": batch.n_trials,
                           "trials_failed": sum(1 for t in trials if t.status == FAILED), "trials_cancelled": sum(1 for t in trials if t.status == CANCELLED),
                           "partial": len(done) < batch.n_trials, "metrics": {}, "warnings": design_warnings(batch.mode, batch.arms)}
    out["warnings"] += mcstats.sample_warnings(len(done), paired)
    if out["partial"] and done:
        out["warnings"].append(f"PARTIAL RESULT: {len(done)} of {batch.n_trials} trials completed; statistics describe only those.")
    for key, (label, better) in METRICS.items():
        row: dict[str, Any] = {"label": label, "higher_is_better": better, "treatment": mcstats.describe([x.get(key) for x in treat], c)}
        if paired:
            row["baseline"] = mcstats.describe([x.get(key) if x else None for x in base], c)
            row["paired"] = mcstats.describe_paired([((b or {}).get(key), x.get(key)) for b, x in zip(base, treat)], better, c)
        out["metrics"][key] = row
    if paired:
        label, better = DERIVED["service_retained"]
        pairs = [((b or {}).get("fill_rate"), x.get("fill_rate")) for b, x in zip(base, treat)]
        ratios = [(1.0, t / b) for b, t in pairs if mcstats.is_finite(b) and mcstats.is_finite(t) and b > 0]
        out["metrics"]["service_retained"] = {"label": label, "higher_is_better": better, "treatment": mcstats.describe([r for _, r in ratios], c),
                                              "paired": mcstats.describe_paired(ratios, better, c)}
        dem = [(b or {}).get("total_demand") for b in base], [x.get("total_demand") for x in treat]
        diffs = [abs(t - b) for b, t in zip(*dem) if mcstats.is_finite(b) and mcstats.is_finite(t)]
        spike = any(d["type"] == "demand_spike" for a in batch.arms.values() if a for d in a["disruptions"])
        out["pairing_check"] = {"pairs": len(diffs), "identical_total_demand": sum(1 for d in diffs if d == 0),
                                "max_abs_demand_difference": max(diffs) if diffs else None, "demand_spike_present": spike,
                                "engines_differ": arm_engine(batch.arms["baseline"]) != arm_engine(batch.arms["treatment"])}
        pc = out["pairing_check"]
        if pc["pairs"] and pc["identical_total_demand"] < pc["pairs"] and not spike:
            out["warnings"].append(f"Demand matching: only {pc['identical_total_demand']} of {pc['pairs']} pairs have identical total demand although "
                                   "no demand spike is involved; the pairing assumption is not fully met (e.g. different engines).")
    outcomes: dict[str, int] = {}
    for x in treat:
        o = x.get("resilience_outcome") or "not_applicable"
        outcomes[o] = outcomes.get(o, 0) + 1
    rec = [x["recovery_days"] for x in treat if x.get("recovered") and mcstats.is_finite(x.get("recovery_days"))]
    consistency = None
    if paired:                                                                           # PC-42: does the single-run label agree with the matched baseline?
        lost = [((x.get("lost_sales") or 0) - ((b or {}).get("lost_sales") or 0)) for b, x in zip(base, treat) if b is not None]
        pairs = [(b, x) for b, x in zip(base, treat) if b is not None]
        tol = lambda x: (1 - ABSORBED_SCORE) * (x.get("window_units") or 0) + ABSORBED_CHECK_UNITS          # what the "absorbed" label itself tolerates
        absorbed_but_lost = sum(1 for (b, x), d in zip(pairs, lost) if x.get("resilience_outcome") == "absorbed" and d > tol(x))
        consistency = {"pairs": len(lost), "absorbed_despite_paired_loss": absorbed_but_lost,
                       "absorbed_trials": sum(1 for _, x in pairs if x.get("resilience_outcome") == "absorbed"),
                       "rule": "an 'absorbed' trial whose extra lost sales versus its matched baseline exceed (1 - 0.99) x the disruption window's normal service + 1 unit"}
    out["resilience"] = {"recovery": recovery.aggregate([x.get("recovery") for x in treat]),
                         "treatment_outcomes": outcomes, "delayed_impact_trials": sum(1 for x in treat if x.get("delayed_impact")),
                         "horizon_ended_before_recovery_trials": sum(1 for x in treat if x.get("horizon_ended_before_recovery")),
                         "paired_consistency": consistency, "recovery_days": mcstats.describe(rec, c),
                         "note": "Recovery time is a property of the treatment run (the baseline has no disruption to recover from); "
                                 "'recovered' counts only trials whose service returned to the reference level inside the horizon. `recovery_days` here is RECOVERED-ONLY "
                                 "(and includes trials without any disruption as 0 days, for compatibility): use `recovery` (PC-52) for rates, censoring and per-episode results."}
    return out
