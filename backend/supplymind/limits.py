"""PC-05: bounds on everything a client can send, in one place (published at GET /api/limits).

Why: before 2026-11-16 a `seed` above 2**63, an infinite or NaN number, or an id above 2**63 produced HTTP 500; magnitudes, counts and
text lengths were unbounded (a 2,000-disruption scenario, a 1 MB description and a 500-node network were all accepted); one large
run blocked the server for 26-32 s. The engines are untouched: every bound is enforced in the API layer.

A run's *work budget* (lanes x horizon) is capped twice: a synchronous run (POST /api/scenarios/{id}/run, blocks the request) at
SUPPLYMIND_MAX_LANE_DAYS, and any run at all (a scenario cannot be created above it) at SUPPLYMIND_MAX_JOB_LANE_DAYS, which only
background jobs (PC-07) may exceed the synchronous budget up to. Active (queued + running) jobs are capped at MAX_ACTIVE_JOBS.
"""
from __future__ import annotations

import os
from typing import Any

MAX_ID = 2**63 - 1                    # SQLite INTEGER primary keys: anything larger cannot exist
SEED_MIN, SEED_MAX = -(2**31), 2**31 - 1
MAX_HORIZON = 1000
MAX_NODES, MAX_LANES = 300, 1500
MAX_DISRUPTIONS = 50
MAX_NAME, MAX_DESCRIPTION = 200, 5000
MAX_BODY_BYTES = 2_000_000
MAX_COMPARE_RUNS = 20
MAX_PAGE = 1000                       # list endpoints: default and maximum page size
MAX_DISRUPTION_DAYS = 1000            # start, duration, ramp
MAX_SPIKE_MULTIPLIER = 20.0           # demand_spike magnitude
MAX_TRANSPORT_DELAY_DAYS = 365        # transport_delay magnitude
# node and lane fields
MAX_UNITS = 10_000_000                # capacity, stock, reorder/order-up-to, storage, lane capacity
MAX_DEMAND = 100_000                  # demand_mean (units/day)
MAX_MONEY = 1_000_000                 # unit costs, prices, holding cost, stockout penalty
MAX_BOM = 100
MAX_LEAD_TIME = 365                   # lane lead time (days)
MAX_LANE_DAYS = int(os.environ.get("SUPPLYMIND_MAX_LANE_DAYS", "100000"))              # synchronous run
MAX_JOB_LANE_DAYS = int(os.environ.get("SUPPLYMIND_MAX_JOB_LANE_DAYS", "1000000"))     # background job (= largest run at all)
MAX_ACTIVE_JOBS = int(os.environ.get("SUPPLYMIND_MAX_ACTIVE_JOBS", "50"))              # queued + running
MAX_TRIALS = 500                                                                       # trials per Monte-Carlo batch
MAX_BATCH_LANE_DAYS = int(os.environ.get("SUPPLYMIND_MAX_BATCH_LANE_DAYS", "10000000"))  # trials x arms x lanes x horizon
MAX_ACTIVE_BATCHES = int(os.environ.get("SUPPLYMIND_MAX_ACTIVE_BATCHES", "5"))          # queued + running


def in_id_range(i: int) -> bool:
    return 1 <= i <= MAX_ID


def work_error(n_lanes: int, horizon: int) -> str | None:
    """None when a SYNCHRONOUS run is allowed; otherwise a message (HTTP 422) that points at background jobs."""
    work = n_lanes * horizon
    if work > MAX_LANE_DAYS:
        return (f"this run is too large for a synchronous request: {n_lanes} lanes x {horizon} days = {work:,} lane-days "
                f"(limit {MAX_LANE_DAYS:,}). Submit it as a background job instead (POST /api/scenarios/{{id}}/jobs)")
    return None


def job_work_error(n_lanes: int, horizon: int) -> str | None:
    """None when the run is allowed at all (as a background job)."""
    work = n_lanes * horizon
    if work > MAX_JOB_LANE_DAYS:
        return (f"this run is too large even for a background job: {n_lanes} lanes x {horizon} days = {work:,} lane-days "
                f"(limit {MAX_JOB_LANE_DAYS:,}). Shorten the horizon or reduce the network")
    return None


def disruption_errors(disruptions: list[Any], node_types: dict[str, str], horizon: int) -> list[str]:
    """Disruptions that cannot have an effect, or whose size is not credible. `disruptions` are DisruptionIn-like objects."""
    errs = []
    for i, d in enumerate(disruptions):
        tag = f"disruption #{i + 1} ({d.type})"
        if d.start >= horizon:
            errs.append(f"{tag}: starts on day {d.start}, after the end of the {horizon}-day horizon, so it can never affect the run")
        if d.type == "demand_spike" and d.magnitude > MAX_SPIKE_MULTIPLIER:
            errs.append(f"{tag}: demand multiplier {d.magnitude:g} is above the allowed maximum of {MAX_SPIKE_MULTIPLIER:g}")
        if d.type == "transport_delay" and d.magnitude > MAX_TRANSPORT_DELAY_DAYS:
            errs.append(f"{tag}: extra delay of {d.magnitude:g} days is above the allowed maximum of {MAX_TRANSPORT_DELAY_DAYS}")
        if d.type == "capacity_loss" and d.target is not None and node_types.get(d.target) == "retailer":
            errs.append(f"{tag}: target '{d.target}' is a retailer; retailers have no capacity, so this would have no effect "
                        "(target a supplier, manufacturer, warehouse or distributor, or leave the target empty)")
    return errs


def as_dict() -> dict[str, Any]:
    return {"max_nodes": MAX_NODES, "max_lanes": MAX_LANES, "max_disruptions": MAX_DISRUPTIONS, "max_horizon_days": MAX_HORIZON,
            "seed_range": [SEED_MIN, SEED_MAX], "max_name_length": MAX_NAME, "max_description_length": MAX_DESCRIPTION,
            "max_request_body_bytes": MAX_BODY_BYTES, "max_compare_runs": MAX_COMPARE_RUNS, "max_page_size": MAX_PAGE,
            "max_disruption_days": MAX_DISRUPTION_DAYS, "max_demand_spike_multiplier": MAX_SPIKE_MULTIPLIER,
            "max_transport_delay_days": MAX_TRANSPORT_DELAY_DAYS, "max_units": MAX_UNITS, "max_demand_per_day": MAX_DEMAND,
            "max_money_value": MAX_MONEY, "max_bom_ratio": MAX_BOM, "max_lane_lead_time_days": MAX_LEAD_TIME,
            "max_lane_days_per_run": MAX_LANE_DAYS, "max_lane_days_per_job": MAX_JOB_LANE_DAYS,
            "max_active_jobs": MAX_ACTIVE_JOBS, "max_trials_per_batch": MAX_TRIALS, "max_lane_days_per_batch": MAX_BATCH_LANE_DAYS,
            "max_active_batches": MAX_ACTIVE_BATCHES}
