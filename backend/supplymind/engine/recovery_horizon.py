"""Observation-horizon analysis of PC-42 / PC-52 recovery (PC-58). Pure functions, no engine access, no randomness, no side effects.

PC-58 changes ONLY how long a trial is observed. Recovery is still decided by PC-42 v3 (`engine.metrics.compute_resilience`) and classified by PC-52 (`engine.recovery.report`);
this module adds no recovery rule and no threshold. An observation cutoff c is obtained by giving those two production functions the FIRST c days of one stored daily series and
the horizon c: an episode that ended on day e is then judged over start days e <= d <= c - 5, so a recovery is observable at cutoff c exactly when e + recovery_days + 5 <= c
(its fifth settled day, e + recovery_days + 4, lies inside the first c days). A trial that has not recovered by a cutoff stays right-censored at that cutoff and may recover at a longer one.
Definitions, the pre-specified analysis and the limitations: docs/METRICS_METHODOLOGY.md section 16.
"""
from __future__ import annotations

from typing import Any, Mapping, Sequence

from . import recovery as PC52
from . import recovery_calibration as CAL
from .metrics import RECOVERY_DAYS_REQUIRED, compute_resilience
from .models import Disruption

CUTOFFS = (120, 150, 180, 240)
LATE_SPAN = 30                       # days before the final cutoff used to describe trials that are still unrecovered


COLUMNS = ("inventory", "demand", "served")


def prefix(series: Mapping[str, Sequence[Any]], c: int) -> dict[str, tuple]:
    """The first c days of the series' columns (`inventory` when present, `demand`, `served`; any other field of a stored trial, such as its seed, is ignored), as tuples. The source is only
    read; a missing `demand` / `served` column or a column shorter than c is refused (nothing is ever padded or invented)."""
    for k in ("demand", "served"):
        if k not in series:
            raise ValueError(f"the series has no '{k}' column")
    cols = [k for k in COLUMNS if k in series]
    for k in cols:
        if len(series[k]) < c:
            raise ValueError(f"series '{k}' has {len(series[k])} days, fewer than the cutoff {c}")
    return {k: tuple(series[k][:c]) for k in cols}


def report_at(series: Mapping[str, Sequence[Any]], disruptions: Sequence[Any], c: int) -> dict[str, Any]:
    """The PC-52 report of one run observed for its first c days: PC-42's `compute_resilience` on the prefix with horizon c, then PC-52's `report`. A missing stock column (or a missing value
    in it) makes the entries carry no `inventory`, exactly the situation PC-42 / PC-52 already classify (unmeasurable: no stock baseline)."""
    p = prefix(series, c)
    has_stock = "inventory" in p and all(x is not None for x in p["inventory"])
    ts = [{"day": d, "demand": p["demand"][d], "served": p["served"][d], **({"inventory": p["inventory"][d]} if has_stock else {})} for d in range(c)]
    disr = [d if isinstance(d, Disruption) else Disruption.from_dict(d) for d in disruptions]
    return PC52.report(compute_resilience(ts, c, disr), c)


def reports_by_cutoff(series: Mapping[str, Sequence[Any]], disruptions: Sequence[Any], cutoffs: Sequence[int] = CUTOFFS) -> dict[int, dict[str, Any]]:
    """PC-52 report of the same stored trajectory at every cutoff."""
    return {c: report_at(series, disruptions, c) for c in cutoffs}


def observable_at(end: int, recovery_days: int) -> int:
    """The first cutoff at which a recovery that began `recovery_days` after the episode end `end` can be seen: its settled stretch must lie wholly inside the observed days."""
    return end + recovery_days + RECOVERY_DAYS_REQUIRED


def interval_index(first_cutoff: int, cutoffs: Sequence[int] = CUTOFFS) -> int:
    """Index k of the first cutoff c_k with first_cutoff <= c_k (the recovery is first observed within the first k + 1 cutoffs); None when it lies beyond the last cutoff."""
    for k, c in enumerate(cutoffs):
        if first_cutoff <= c:
            return k
    return None


def _episode(report: Mapping[str, Any], index: int) -> Mapping[str, Any] | None:
    eps = report.get("episodes") or []
    return next((e for e in eps if e["index"] == index), None)


def check_consistency(per_cutoff: Mapping[int, Mapping[str, Any]], cutoffs: Sequence[int] = CUTOFFS, episode_index: int = 0) -> list[str]:
    """Violations of the monotone-cutoff invariants for ONE trial (empty list = consistent): a recovery at a shorter cutoff stays a recovery at every longer one with the same
    `recovery_days`; an unmeasurable trial is unmeasurable at every cutoff; a recovery's first observable cutoff equals end + recovery_days + 5 (rounded up to a cutoff)."""
    problems: list[str] = []
    eps = [_episode(per_cutoff[c], episode_index) for c in cutoffs]
    if any(e is None for e in eps):
        return ["episode missing at some cutoff"] if any(e is not None for e in eps) else []
    outs = [e["outcome"] for e in eps]
    if ("unmeasurable" in outs) and any(o != "unmeasurable" for o in outs):
        problems.append("measurability changes with the cutoff")
    first = None
    for k, e in enumerate(eps):
        if e["outcome"] == "recovered":
            if first is None:
                first = k
                want = interval_index(observable_at(e["end"], e["recovery_days"]), cutoffs)
                if want != k:
                    problems.append(f"first recovered at cutoff {cutoffs[k]} but end + days + {RECOVERY_DAYS_REQUIRED} says index {want}")
            elif e["recovery_days"] != eps[first]["recovery_days"]:
                problems.append("recovery_days changes with the cutoff")
        elif first is not None and e["outcome"] != "recovered":
            problems.append(f"recovered at {cutoffs[first]} but {e['outcome']} at {cutoffs[k]}")
    return problems


def interval_counts(trials: Sequence[Mapping[int, Mapping[str, Any]]], cutoffs: Sequence[int] = CUTOFFS, episode_index: int = 0) -> dict[str, Any]:
    """Where in the observation each trial of ONE cell first counts as recovered: within the first cutoff, in (c_1, c_2], ... or still unrecovered at the last cutoff (right-censored).
    Unmeasurable trials are counted separately and never as unrecovered. `trials[i][c]` is trial i's PC-52 report at cutoff c. Counts add up to the number of trials."""
    labels = [f"within_{cutoffs[0]}"] + [f"{a}_to_{b}" for a, b in zip(cutoffs, cutoffs[1:])]
    out = {"labels": labels, "recovered_by_interval": [0] * len(cutoffs), "still_unrecovered_at_last_cutoff": 0, "unmeasurable": 0, "no_episode": 0, "trials": len(trials)}
    for t in trials:
        eps = [_episode(t[c], episode_index) for c in cutoffs]
        if any(e is None for e in eps):
            out["no_episode"] += 1
            continue
        if any(e["outcome"] == "unmeasurable" for e in eps):
            out["unmeasurable"] += 1
            continue
        hits = [k for k, e in enumerate(eps) if e["outcome"] == "recovered"]
        if hits:
            out["recovered_by_interval"][min(hits)] += 1
        else:
            out["still_unrecovered_at_last_cutoff"] += 1
    out["recovered_total"] = sum(out["recovered_by_interval"])
    out["measurable"] = out["recovered_total"] + out["still_unrecovered_at_last_cutoff"]
    return out


def late_state(series: Mapping[str, Sequence[Any]], windows: Sequence[tuple[int, int]], final: int, span: int = LATE_SPAN) -> dict[str, Any] | None:
    """Description of the last `span` days before `final` (only for trials still unrecovered there): is PC-42's service condition unmet on any of those days, and the mean stock over
    them as a share of the pre-disruption stock baseline. None when the baselines are unmeasurable. Descriptive only."""
    eps = CAL.episodes(windows, final)
    if not eps:
        return None
    base = CAL.baselines(series, eps[0]["start"])
    if base["service"] is None or base["stock"] is None:
        return None
    theta = max(0.0, base["service"] - CAL.RECOVERY_DELTA)
    days = range(final - span, final)
    unmet = any(series["demand"][d] > 0 and series["served"][d] / series["demand"][d] < theta for d in days)
    ratio = sum(series["inventory"][d] for d in days) / span / base["stock"]
    cat = "service_unmet" if unmet else ("service_met_stock_below_half" if ratio < 0.5 else "service_met_stock_at_or_above_half")
    return {"service_condition_unmet": unmet, "stock_ratio": ratio, "category": cat}
