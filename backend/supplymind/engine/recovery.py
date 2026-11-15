"""Recovery-time reporting (PC-52). Pure functions, no engine access, no randomness.

PC-52 does NOT measure recovery itself. Recovery is decided by PC-42 (`engine.metrics.compute_resilience`, metrics v3): for each disruption EPISODE (the union of overlapping or
touching disruption windows; an episode is active on days [start, end)) the first day r >= end that begins `RECOVERY_DAYS_REQUIRED` (5) consecutive "settled" days, searched only
until the next episode starts, where a day is settled when service is not degraded (fill >= pre-disruption fill - 0.05) AND system stock is at least 50 % of its pre-disruption mean.
This module classifies what PC-42 stored for every episode and aggregates the outcomes without ever dropping an unrecovered trial. Definitions, denominators and limitations:
docs/METRICS_METHODOLOGY.md section 12.

Conventions
  recovery_days  = r - end.  0 means the first eligible day (the day the disruption ended) already starts a settled 5-day stretch. The rule is sustained, so recovery is only
                   CONFIRMED four days later (`days_to_confirm` = recovery_days + 4); a brief improvement shorter than 5 days is never a recovery.
  outcome        recovered | not_recovered (right-censored: no settled stretch was observed before the observation ended; reason in `censoring`) | unmeasurable (reason in `reason`)
                 | not_applicable (the run has no disruption).
"""
from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

from .metrics import RECOVERY_DAYS_REQUIRED

VERSION = 1
MIN_VERSION = 3                    # resilience / recovery rule with the stock condition (PC-42)
GRID_DAYS = (0, 5, 10, 20, 30)     # recovery-incidence curve: share recovered within k days of the disruption's end
MIN_FOR_PERCENTILES = 10           # percentiles of recovery time only from this many recovered trials
MIN_FOR_INFERENCE = 10             # exact McNemar test / paired duration difference only from this many discordant / both-recovered pairs
MATERIAL_RATE_GAP = 0.10           # reporting guard: recovery proportions differing by this much (absolute) make recovered-only durations non-comparable


def _percentile(sorted_xs: Sequence[float], p: float) -> float:
    h = (len(sorted_xs) - 1) * p / 100.0
    lo = math.floor(h)
    hi = min(lo + 1, len(sorted_xs) - 1)
    return sorted_xs[lo] + (h - lo) * (sorted_xs[hi] - sorted_xs[lo])


def _r(x: float | None, nd: int = 4) -> float | None:
    return None if x is None else round(x, nd)


# ---- one run -------------------------------------------------------------------------------------------------------------------------
def _unmeasurable_reason(res: Mapping[str, Any]) -> str | None:
    if (res.get("version") or 0) < MIN_VERSION:
        return f"recorded_under_resilience_version_{res.get('version')}"
    ref = res.get("reference") or {}
    if ref.get("basis") != "pre_disruption":
        return "no_pre_disruption_service_baseline"                 # PC-42 assumes full service here; that is not a measured baseline
    if ref.get("inventory") is None:
        return "no_pre_disruption_stock_baseline"                   # PC-42 then judges service only; the stock condition cannot be evaluated
    return None


def report(resilience: Mapping[str, Any] | None, horizon: int | None = None) -> dict[str, Any]:
    """Classify the recovery of every disruption episode of ONE run from its stored PC-42 resilience block (`metrics["resilience"]`). Missing or non-disrupted data never raises
    and never produces a duration. `horizon` (the run's horizon) makes the censoring reason and the observation window exact; without it they are reported as None / generic."""
    base = {"version": VERSION, "recovery_days_required": RECOVERY_DAYS_REQUIRED}
    if not isinstance(resilience, Mapping) or not resilience:
        return {**base, "applicable": None, "outcome": "unmeasurable", "reason": "no_resilience_data", "episodes": []}
    if resilience.get("applicable") is False or resilience.get("outcome") == "no_disruption":
        return {**base, "applicable": False, "outcome": "not_applicable", "reason": None, "episodes": []}
    eps_in = resilience.get("episodes") or []
    if not eps_in:
        return {**base, "applicable": None, "outcome": "unmeasurable", "reason": "no_episode_data", "episodes": []}
    bad = _unmeasurable_reason(resilience)
    out = []
    for i, ep in enumerate(eps_in):
        s, e = ep.get("start"), ep.get("end")
        nxt = eps_in[i + 1].get("start") if i + 1 < len(eps_in) else horizon
        rec = {"index": i, "start": s, "end": e, "disruption_types": ep.get("types"), "outcome": None, "recovery_days": None, "days_to_confirm": None,
               "censoring": None, "reason": None, "binding_condition": None,
               "observation_days": None if (nxt is None or e is None) else max(0, nxt - e)}          # days from the end until the next episode / the horizon
        quiet = ep.get("service_quiet_day")
        if bad is not None:
            rec.update(outcome="unmeasurable", reason=bad)
        elif ep.get("recovered") and ep.get("recovery_days") is not None:
            d = int(ep["recovery_days"])
            rec.update(outcome="recovered", recovery_days=d, days_to_confirm=d + RECOVERY_DAYS_REQUIRED - 1,
                       binding_condition="stock" if (quiet is not None and e is not None and quiet - e < d) else "service")        # stock delayed the recovery if service was settled earlier
        else:
            if ep.get("interrupted"):
                cens = "next_episode_began"
            elif horizon is not None and e is not None and e >= horizon:
                cens = "disruption_active_at_horizon"
            elif horizon is not None and e is not None and horizon - e < RECOVERY_DAYS_REQUIRED:
                cens = "horizon_too_close"
            elif ep.get("horizon_ended_before_recovery") or ep.get("censored"):
                cens = "horizon" if horizon is not None or ep.get("horizon_ended_before_recovery") else "horizon_or_disruption_active"
            else:
                cens = "unclassified"
            rec.update(outcome="not_recovered", censoring=cens, binding_condition="stock" if quiet is not None else "service")
        out.append(rec)
    outs = {x["outcome"] for x in out}
    outcome = "unmeasurable" if "unmeasurable" in outs else ("not_recovered" if "not_recovered" in outs else "recovered")
    return {**base, "applicable": True, "outcome": outcome, "reason": bad, "episodes": out,
            "reference": {"service_baseline": (resilience.get("reference") or {}).get("basis"), "stock_baseline": (resilience.get("reference") or {}).get("inventory") is not None}}


# ---- many runs (one arm) -------------------------------------------------------------------------------------------------------------
def duration_stats(days: Sequence[int]) -> dict[str, Any]:
    """Statistics of recovery time among the RECOVERED trials only (conditional on recovery; they describe nothing about the others). All None when nobody recovered."""
    n = len(days)
    out = {"scope": "recovered trials only", "n": n, "mean": None, "median": None, "min": None, "max": None, "p25": None, "p75": None, "p90": None,
           "percentiles_note": None}
    if n == 0:
        return out
    s = sorted(days)
    out.update(mean=_r(sum(s) / n), median=_r(_percentile(s, 50)), min=s[0], max=s[-1])
    if n >= MIN_FOR_PERCENTILES:
        out.update(p25=_r(_percentile(s, 25)), p75=_r(_percentile(s, 75)), p90=_r(_percentile(s, 90)))
    else:
        out["percentiles_note"] = f"fewer than {MIN_FOR_PERCENTILES} recovered trials: percentiles not reported"
    return out


def aggregate(reports: Sequence[Mapping[str, Any] | None]) -> dict[str, Any]:
    """One arm. `reports`: the per-trial `report()` dicts (None = a trial summary stored before PC-52: it is counted as `trials_without_recovery_record`, never as recovered).
    Per episode index (episodes are never merged): eligible = trials that have this disrupted episode; recovered + not_recovered = measurable; unmeasurable reported separately.
    Rates: recovery_rate_of_measurable = recovered / (recovered + not_recovered); recovery_rate_of_all_eligible = recovered / eligible. Unrecovered trials are in both denominators."""
    n = len(reports)
    have = [r for r in reports if isinstance(r, Mapping) and r.get("episodes") is not None]
    out: dict[str, Any] = {"version": VERSION, "trials": n, "trials_without_recovery_record": n - len(have),
                           "trials_not_applicable": sum(1 for r in have if r.get("applicable") is False)}
    disrupted = [r for r in have if r.get("applicable") is True]
    out["trials_disrupted"] = len(disrupted)
    out["trials_unmeasurable_without_data"] = sum(1 for r in have if r.get("applicable") is None)       # no resilience / episode data at all: disruption status unknown, never recovered
    run = {"recovered": 0, "not_recovered": 0, "unmeasurable": 0}
    for r in disrupted:
        run[r["outcome"]] = run.get(r["outcome"], 0) + 1
    out["trial_outcomes"] = {**run, "rule": "a trial is 'recovered' only if every one of its episodes recovered; 'unmeasurable' if any episode is; else 'not_recovered'"}
    idx = sorted({e["index"] for r in disrupted for e in r["episodes"]})
    eps = []
    for i in idx:
        rows = [(r, e) for r in disrupted for e in r["episodes"] if e["index"] == i]
        rec = [e["recovery_days"] for _, e in rows if e["outcome"] == "recovered"]
        nrec = [e for _, e in rows if e["outcome"] == "not_recovered"]
        unm = [e for _, e in rows if e["outcome"] == "unmeasurable"]
        meas = len(rec) + len(nrec)
        cens: dict[str, int] = {}
        for e in nrec:
            cens[e["censoring"]] = cens.get(e["censoring"], 0) + 1
        why: dict[str, int] = {}
        for e in unm:
            why[e["reason"]] = why.get(e["reason"], 0) + 1
        obs = [e["observation_days"] for _, e in rows if e["observation_days"] is not None]
        sched = {(e["start"], e["end"]) for _, e in rows}
        win = obs[0] if obs else None
        grid = {}
        for k in GRID_DAYS:
            if win is None or k <= win - RECOVERY_DAYS_REQUIRED:                     # a recovery starting on day k can only be observed if k + 5 days fit in the window
                grid[str(k)] = {"recovered_within": sum(1 for d in rec if d <= k), "of_measurable": meas, "share": _r(sum(1 for d in rec if d <= k) / meas) if meas else None}
        bind = {"service": sum(1 for _, e in rows if e["outcome"] == "recovered" and e["binding_condition"] == "service"),
                "stock": sum(1 for _, e in rows if e["outcome"] == "recovered" and e["binding_condition"] == "stock")}
        bind_nr = {"service": sum(1 for e in nrec if e["binding_condition"] == "service"), "stock": sum(1 for e in nrec if e["binding_condition"] == "stock")}
        eps.append({"index": i, "start": rows[0][1]["start"], "end": rows[0][1]["end"], "schedule_consistent": len(sched) == 1, "observation_days": win,
                    "eligible_trials": len(rows), "recovered": len(rec), "not_recovered": len(nrec), "not_recovered_censoring": cens, "unmeasurable": len(unm), "unmeasurable_reasons": why,
                    "measurable_trials": meas,
                    "recovery_rate_of_measurable": _r(len(rec) / meas) if meas else None, "recovery_rate_of_all_eligible": _r(len(rec) / len(rows)) if rows else None,
                    "recovered_days": duration_stats(rec), "recovery_by_day": grid,
                    "recovered_binding_condition": bind, "not_recovered_binding_condition": bind_nr,
                    "note": "recovered_days describe the recovered trials ONLY; read them together with recovery_rate_of_measurable and the not_recovered count"})
    out["episodes"] = eps
    return out


# ---- two arms, same seeds ----------------------------------------------------------------------------------------------------------------
def _exact_mcnemar_p(b: int, c: int) -> float:
    """Two-sided exact binomial p-value of b vs c discordant pairs under H0: both outcomes equally likely (p = 0.5)."""
    n, k = b + c, min(b, c)
    if n == 0:
        return 1.0
    tail = sum(math.comb(n, i) for i in range(0, k + 1)) / 2.0 ** n
    return min(1.0, 2.0 * tail)


def compare(a: Sequence[Mapping[str, Any] | None], b: Sequence[Mapping[str, Any] | None]) -> list[dict[str, Any]]:
    """Paired comparison of two arms of the SAME engine run on the SAME seeds (`a[i]` and `b[i]` are trial i). Per episode index: the contingency of recovery outcomes, every
    count, the recovered-only means of both arms (labelled), a guard that says whether durations may be compared at all, and an exact McNemar test / paired duration difference
    only when enough pairs exist. Not for cross-engine pairs (those are not matched)."""
    if len(a) != len(b):
        raise ValueError("paired comparison needs the same number of trials in both arms")
    out = []
    idx = sorted({e["index"] for r in list(a) + list(b) if isinstance(r, Mapping) for e in r.get("episodes", [])})
    agg_a, agg_b = aggregate(a)["episodes"], aggregate(b)["episodes"]
    for i in idx:
        both = only_a = only_b = neither = other = 0
        da, db_, diffs = [], [], []
        for ra, rb in zip(a, b):
            ea = next((e for e in (ra or {}).get("episodes", []) if e["index"] == i), None)
            eb = next((e for e in (rb or {}).get("episodes", []) if e["index"] == i), None)
            if ea is None or eb is None or "unmeasurable" in (ea["outcome"], eb["outcome"]):
                other += 1
                continue
            ra_ok, rb_ok = ea["outcome"] == "recovered", eb["outcome"] == "recovered"
            if ra_ok and rb_ok:
                both += 1
                diffs.append(eb["recovery_days"] - ea["recovery_days"])
            elif ra_ok:
                only_a += 1
            elif rb_ok:
                only_b += 1
            else:
                neither += 1
        sa = next((x for x in agg_a if x["index"] == i), None)
        sb = next((x for x in agg_b if x["index"] == i), None)
        ra_rate, rb_rate = (sa or {}).get("recovery_rate_of_measurable"), (sb or {}).get("recovery_rate_of_measurable")
        # the guard compares EXACT proportions (counts), not the rounded rates: 18/30 vs 15/30 is exactly 0.10, which is "material" (a float subtraction would give 0.0999...)
        exact = None if not sa or not sb or not sa["measurable_trials"] or not sb["measurable_trials"] else abs(sa["recovered"] / sa["measurable_trials"] - sb["recovered"] / sb["measurable_trials"])
        gap = None if exact is None else round(exact, 12)
        disc = only_a + only_b
        material = gap is not None and gap >= MATERIAL_RATE_GAP
        valid = gap is not None and not material and both >= MIN_FOR_INFERENCE
        why = None if valid else ("recovery proportions differ materially" if material else
                                  ("fewer than %d trials recovered in both arms" % MIN_FOR_INFERENCE if gap is not None else "recovery rate unavailable"))
        d = sorted(diffs)
        out.append({"index": i, "pairs": len(a), "pairs_with_an_unmeasurable_or_missing_episode": other,
                    "both_recovered": both, "only_first_recovered": only_a, "only_second_recovered": only_b, "neither_recovered": neither,
                    "recovery_rate_first": ra_rate, "recovery_rate_second": rb_rate, "rate_gap_abs": _r(gap),
                    "recovered_only_mean_first": (sa or {}).get("recovered_days", {}).get("mean"), "recovered_only_n_first": (sa or {}).get("recovered", 0),
                    "recovered_only_mean_second": (sb or {}).get("recovered_days", {}).get("mean"), "recovered_only_n_second": (sb or {}).get("recovered", 0),
                    "duration_comparison_valid": valid, "duration_comparison_note": why,
                    "exact_mcnemar_p": _r(_exact_mcnemar_p(only_a, only_b), 6) if disc >= MIN_FOR_INFERENCE else None,
                    "inference_note": None if disc >= MIN_FOR_INFERENCE else f"fewer than {MIN_FOR_INFERENCE} discordant pairs: no test reported",
                    "paired_days_difference_second_minus_first": ({"n": len(d), "scope": "pairs in which BOTH arms recovered (conditional on recovery)", "mean": _r(sum(d) / len(d)), "median": _r(_percentile(d, 50))}
                                                                  if len(d) >= MIN_FOR_INFERENCE else None)})
    return out
