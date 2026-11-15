"""Recovery stock-threshold calibration instrument (PC-57). Pure functions, no engine access, no randomness, no side effects.

This is an ANALYSIS instrument, not a recovery definition: PC-42 (`engine.metrics.compute_resilience`, metrics v3) and PC-52 (`engine.recovery`) remain the only production rules and are not
changed. This module re-evaluates, from the stored DAILY series of a run, what the recovery of every disruption episode would be if a day counted as "depleted" below another fraction
of the pre-disruption stock baseline (or below a common reference). It is deliberately a separate implementation of the PC-42 rule so that at fraction 0.5 the two can be compared on
every run (a cross-check, tests/test_recovery_calibration.py and the study). Definitions and the pre-specified analysis: docs/METRICS_METHODOLOGY.md section 15.

Series: a mapping with equal-length sequences `inventory` (system on-hand stock), `demand` and `served` (retailers' totals). Disruption windows: (start, duration) pairs. Day d of
an episode `[start, end)`; the evaluation is exactly PC-42's:
  * service baseline  = sum(served) / sum(demand) over days [WARMUP_DAYS, first_start), needing first_start - WARMUP_DAYS >= REF_MIN_DAYS days; degraded day: demand > 0 and
    served / demand < baseline - RECOVERY_DELTA
  * stock baseline    = mean(inventory) over the same days (None when the days or the series are missing, or the mean is not positive); depleted day: inventory < fraction * baseline
  * service-only day  = first d >= end with RECOVERY_DAYS_REQUIRED consecutive non-degraded days; stock-only day = the same with non-depleted days; combined day = the same with days
    that are neither (both conditions on all of the days); all searched for d <= next_start - RECOVERY_DAYS_REQUIRED (next_start = the horizon for the last episode) and not searched
    at all for a censored episode (the disruption reaches the horizon, or fewer than RECOVERY_DAYS_REQUIRED days remain after the last episode)
Missing data never become numbers: a missing or non-positive stock baseline makes the trial `unmeasurable`.
"""
from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

WARMUP_DAYS = 10
REF_MIN_DAYS = 7
RECOVERY_DELTA = 0.05
RECOVERY_DAYS_REQUIRED = 5
PRIMARY_FRACTIONS = {"T25": 0.25, "T50": 0.5, "T75": 0.75, "T100": 1.0}
GRID_DAYS = (0, 5, 10, 20, 30)           # same recovery-incidence grid as PC-52
MIN_FOR_PERCENTILES = 10


# ---- episodes --------------------------------------------------------------------------------------------------------------------------
def episodes(windows: Sequence[tuple[int, int]], horizon: int) -> list[dict[str, Any]]:
    """Union of overlapping or touching windows, clipped to the horizon (windows starting at or after the horizon are dropped)."""
    wins = sorted(((s, s + d) for s, d in windows if s < horizon))
    out: list[dict[str, Any]] = []
    for s, e in wins:
        if out and s <= out[-1]["end_raw"]:
            out[-1]["end_raw"] = max(out[-1]["end_raw"], e)
        else:
            out.append({"start": s, "end_raw": e})
    for ep in out:
        ep["end"] = min(horizon, ep["end_raw"])
        ep["censored"] = ep["end_raw"] >= horizon
    return out


# ---- baselines -------------------------------------------------------------------------------------------------------------------------
def baselines(series: Mapping[str, Sequence[float]], first_start: int) -> dict[str, Any]:
    """Pre-disruption baselines over [WARMUP_DAYS, first_start). `service` / `stock` are None when they cannot be measured; `reason` names the first missing one (service first, as PC-52)."""
    n_days = first_start - WARMUP_DAYS
    out: dict[str, Any] = {"service": None, "stock": None, "reason": None, "days": n_days}
    if n_days < REF_MIN_DAYS:
        out["reason"] = "no_pre_disruption_service_baseline"
        return out
    dem = sum(series["demand"][d] for d in range(WARMUP_DAYS, first_start))
    srv = sum(series["served"][d] for d in range(WARMUP_DAYS, first_start))
    if dem == 0:
        out["reason"] = "no_pre_disruption_service_baseline"
        return out
    out["service"] = srv / dem
    inv = series.get("inventory")
    if inv is None or len(inv) < first_start or any(inv[d] is None for d in range(len(inv))):
        out["reason"] = "no_pre_disruption_stock_baseline"
        return out
    mean = sum(inv[d] for d in range(WARMUP_DAYS, first_start)) / n_days
    if mean <= 0:
        out["reason"] = "no_pre_disruption_stock_baseline"
        return out
    out["stock"] = mean
    return out


# ---- one run ---------------------------------------------------------------------------------------------------------------------------
def _first_run(flags: Sequence[bool], lo: int, hi: int) -> int | None:
    """First d in [lo, hi] such that flags[d .. d + RECOVERY_DAYS_REQUIRED - 1] are all True."""
    for d in range(lo, hi + 1):
        if all(flags[x] for x in range(d, d + RECOVERY_DAYS_REQUIRED)):
            return d
    return None


def evaluate(series: Mapping[str, Sequence[float]], horizon: int, windows: Sequence[tuple[int, int]], fraction: float, stock_reference: float | None = None) -> dict[str, Any]:
    """Recovery of every episode of ONE run when a day is depleted below `fraction * stock baseline`. `stock_reference` replaces the run's own stock baseline by a common one (the CR
    diagnostic); None keeps the own baseline. The series is only read."""
    eps = episodes(windows, horizon)
    if not eps:
        return {"applicable": False, "outcome": "not_applicable", "reason": None, "episodes": [], "service_reference": None, "stock_reference": None}
    base = baselines(series, eps[0]["start"])
    sref = base["stock"] if stock_reference is None else stock_reference
    inv = series.get("inventory")
    no_stock_series = inv is None or len(inv) < horizon or any(x is None for x in inv)          # the depleted-day test needs every day (also with a supplied common reference)
    if base["reason"] == "no_pre_disruption_service_baseline" or sref is None or sref <= 0 or no_stock_series:
        reason = base["reason"] or "no_pre_disruption_stock_baseline"
        out = [{"index": i, "start": ep["start"], "end": ep["end"], "outcome": "unmeasurable", "reason": reason, "service_day": None, "stock_day": None, "combined_day": None,
                "recovery_days": None, "censoring": None, "binding_condition": None, "observation_days": None} for i, ep in enumerate(eps)]
        return {"applicable": True, "outcome": "unmeasurable", "reason": reason, "episodes": out, "service_reference": base["service"], "stock_reference": sref}
    theta = max(0.0, base["service"] - RECOVERY_DELTA)
    degraded = [series["demand"][d] > 0 and series["served"][d] / series["demand"][d] < theta for d in range(horizon)]
    depleted = [series["inventory"][d] < fraction * sref for d in range(horizon)]
    out = []
    for i, ep in enumerate(eps):
        s, e = ep["start"], ep["end"]
        nxt = eps[i + 1]["start"] if i + 1 < len(eps) else horizon
        censored = ep["censored"] or (nxt == horizon and horizon - e < RECOVERY_DAYS_REQUIRED)
        sd = kd = cd = None
        if not censored:
            hi = nxt - RECOVERY_DAYS_REQUIRED
            sd = _first_run([not x for x in degraded], e, hi)
            kd = _first_run([not x for x in depleted], e, hi)
            cd = _first_run([(not a) and (not b) for a, b in zip(degraded, depleted)], e, hi)
        rec = {"index": i, "start": s, "end": e, "outcome": "recovered" if cd is not None else "not_recovered", "reason": None,
               "service_day": None if sd is None else sd - e, "stock_day": None if kd is None else kd - e, "combined_day": None if cd is None else cd - e,
               "recovery_days": None if cd is None else cd - e, "observation_days": max(0, nxt - e)}
        if cd is not None:
            rec["censoring"] = None
            rec["binding_condition"] = "stock" if (sd is not None and sd < cd) else "service"
        else:
            if ep["censored"] and e >= horizon:
                rec["censoring"] = "disruption_active_at_horizon"
            elif nxt < horizon:
                rec["censoring"] = "next_episode_began"
            elif horizon - e < RECOVERY_DAYS_REQUIRED:
                rec["censoring"] = "horizon_too_close"
            else:
                rec["censoring"] = "horizon"
            rec["binding_condition"] = "stock" if sd is not None else "service"
        out.append(rec)
    outs = {x["outcome"] for x in out}
    return {"applicable": True, "outcome": "not_recovered" if "not_recovered" in outs else "recovered", "reason": None, "episodes": out,
            "service_reference": base["service"], "stock_reference": sref}


# ---- descriptive state at the end of an episode ----------------------------------------------------------------------------------------
def stock_state(series: Mapping[str, Sequence[float]], horizon: int, windows: Sequence[tuple[int, int]], fraction: float) -> list[dict[str, Any]]:
    """Per episode: stock on the day the episode ends as a share of the baseline, and the units still to rebuild to reach `fraction * baseline` (0 when already above). None when unmeasurable."""
    eps = episodes(windows, horizon)
    if not eps:
        return []
    base = baselines(series, eps[0]["start"])
    sref = base["stock"]
    out = []
    for ep in eps:
        e = ep["end"]
        if sref is None or e >= horizon:
            out.append({"end": e, "stock_share_at_end": None, "units_to_rebuild": None})
            continue
        inv = series["inventory"][e]
        out.append({"end": e, "stock_share_at_end": inv / sref, "units_to_rebuild": max(0.0, fraction * sref - inv)})
    return out


# ---- many runs (one cell) --------------------------------------------------------------------------------------------------------------
def wilson(k: int, n: int, z: float = 1.959963984540054) -> tuple[float, float] | None:
    """Wilson score interval of a proportion k / n (None when n = 0)."""
    if n <= 0:
        return None
    p = k / n
    den = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / den
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return max(0.0, centre - half), min(1.0, centre + half)


def _percentile(xs: Sequence[float], p: float) -> float:
    h = (len(xs) - 1) * p / 100.0
    lo = math.floor(h)
    hi = min(lo + 1, len(xs) - 1)
    return xs[lo] + (h - lo) * (xs[hi] - xs[lo])


def cell_summary(evals: Sequence[Mapping[str, Any] | None], episode_index: int = 0) -> dict[str, Any]:
    """One arm, one episode index (episodes are never merged): eligible / recovered / right-censored / unmeasurable trials, both recovery proportions with Wilson intervals, recovered-only
    durations with n, the incidence curve, and service-only / stock-only / combined recovery proportions with the binding-condition share. Unrecovered trials stay in both denominators;
    unmeasurable ones are in neither the recovered nor the not-recovered count."""
    rows = []
    for r in evals:
        if isinstance(r, Mapping) and r.get("applicable"):
            rows.extend(e for e in r["episodes"] if e["index"] == episode_index)
    n = len(rows)
    rec = [e for e in rows if e["outcome"] == "recovered"]
    nrec = [e for e in rows if e["outcome"] == "not_recovered"]
    unm = [e for e in rows if e["outcome"] == "unmeasurable"]
    meas = len(rec) + len(nrec)
    days = sorted(e["recovery_days"] for e in rec)
    seen = [e["observation_days"] for e in rows if e.get("observation_days") is not None]       # an unmeasurable trial carries no window; the schedule is the same for every trial of a cell
    window = seen[0] if seen else None
    measurable_rows = rec + nrec
    grid = {}
    for k in GRID_DAYS:
        if window is None or k <= window - RECOVERY_DAYS_REQUIRED:
            hit = sum(1 for d in days if d <= k)
            grid[str(k)] = {"recovered_within": hit, "of_measurable": meas, "share": round(hit / meas, 4) if meas else None}
    svc = sum(1 for e in measurable_rows if e["service_day"] is not None)
    stk = sum(1 for e in measurable_rows if e["stock_day"] is not None)
    bind_rec = sum(1 for e in rec if e["binding_condition"] == "stock")
    bind_all = sum(1 for e in measurable_rows if e["binding_condition"] == "stock")
    out = {"eligible_trials": n, "recovered": len(rec), "not_recovered": len(nrec), "unmeasurable": len(unm), "measurable_trials": meas,
           "recovery_rate_of_measurable": round(len(rec) / meas, 4) if meas else None, "recovery_rate_of_all_eligible": round(len(rec) / n, 4) if n else None,
           "wilson_95_of_measurable": None if not meas else [round(x, 4) for x in wilson(len(rec), meas)],
           "recovered_days": {"scope": "recovered trials only", "n": len(days), "mean": round(sum(days) / len(days), 4) if days else None,
                              "median": round(_percentile(days, 50), 4) if days else None,
                              "p25": round(_percentile(days, 25), 4) if len(days) >= MIN_FOR_PERCENTILES else None, "p75": round(_percentile(days, 75), 4) if len(days) >= MIN_FOR_PERCENTILES else None},
           "recovery_by_day": grid, "observation_days": window,
           "service_only_recovered": svc, "stock_only_recovered": stk, "combined_recovered": len(rec),
           "service_only_share": round(svc / meas, 4) if meas else None, "stock_only_share": round(stk / meas, 4) if meas else None, "combined_share": round(len(rec) / meas, 4) if meas else None,
           "stock_binding_trials": bind_all, "stock_binding_share_of_measurable": round(bind_all / meas, 4) if meas else None, "stock_binding_among_recovered": bind_rec}
    return out


def to_report(ev: Mapping[str, Any]) -> dict[str, Any]:
    """The PC-52 `recovery.report` shape of one evaluation (so PC-52's own aggregate / compare can be applied to a candidate threshold)."""
    if not ev.get("applicable"):
        return {"version": 1, "recovery_days_required": RECOVERY_DAYS_REQUIRED, "applicable": False, "outcome": "not_applicable", "reason": None, "episodes": []}
    eps = [{"index": e["index"], "start": e["start"], "end": e["end"], "outcome": e["outcome"], "recovery_days": e["recovery_days"],
            "days_to_confirm": None if e["recovery_days"] is None else e["recovery_days"] + RECOVERY_DAYS_REQUIRED - 1, "censoring": e["censoring"], "reason": e["reason"],
            "binding_condition": e["binding_condition"], "observation_days": e["observation_days"]} for e in ev["episodes"]]
    return {"version": 1, "recovery_days_required": RECOVERY_DAYS_REQUIRED, "applicable": True, "outcome": ev["outcome"], "reason": ev["reason"], "episodes": eps}
