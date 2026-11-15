"""Metrics shared by both engines. Definitions: docs/METRICS_METHODOLOGY.md.

Two pure functions, no engine access (so they can be tested with hand-made series):
  * compute_resilience  - service degradation and recovery around disruption episodes
  * compute_bullwhip    - order-variability amplification measured on undisturbed days only
"""
from __future__ import annotations

import math
from typing import Any, Iterable, Sequence

METRICS_VERSION = 3          # 1 = before 2026-11-16 (no `metrics_version` key); 2 = PC-01..03; 3 = PC-42 (resilience recovery waits for stock to be rebuilt)
WARMUP_DAYS = 10             # initial-condition transient: excluded from reference service and from bullwhip

# ---- resilience parameters (conventions, not physical constants; see METRICS_METHODOLOGY.md §3) ----
REF_MIN_DAYS = 7             # pre-disruption days needed to measure a reference service level
RECOVERY_DELTA = 0.05        # a day is "degraded" when fill < reference - delta
RECOVERY_DAYS_REQUIRED = 5   # consecutive non-degraded days that count as recovered
ABSORBED_SCORE = 0.99        # >= this retained service and no degraded 3-day stretch => "absorbed"
TROUGH_WINDOW = 3            # days in the rolling window used for the trough
DEPLETION_FRACTION = 0.5     # v3: a day is "depleted" when system stock < this share of the pre-disruption average (downstream shortage can still arrive)
DELAYED_TOLERANCE = 0.5      # units of service shortfall after the disruption ended below which no delayed impact is reported


# =====================================================================================================
# Resilience
# =====================================================================================================
def disruption_episodes(disruptions: Iterable[Any], H: int) -> list[dict[str, Any]]:
    """Merge the disruptions' active windows into episodes (overlapping or touching windows form one episode).
    Windows are clipped to the horizon; `censored` is True when the episode's last window reaches the horizon."""
    wins = sorted(((d.start, d.start + d.duration, d) for d in disruptions if d.start < H), key=lambda w: (w[0], w[1]))
    out: list[dict[str, Any]] = []
    for s, e, d in wins:
        if out and s <= out[-1]["end_raw"]:
            ep = out[-1]
            ep["end_raw"] = max(ep["end_raw"], e)
            ep["disruptions"].append(d)
        else:
            out.append({"start": s, "end_raw": e, "disruptions": [d]})
    for ep in out:
        ep["end"] = min(H, ep["end_raw"])
        ep["censored"] = ep["end_raw"] >= H
    return out


def _fill(ts: Sequence[dict[str, Any]], a: int, b: int) -> float | None:
    dem = sum(ts[d]["demand"] for d in range(a, b))
    return sum(ts[d]["served"] for d in range(a, b)) / dem if dem else None


def compute_resilience(ts: list[dict[str, Any]], H: int, disruptions: list) -> dict[str, Any]:
    """Service degradation and recovery around each disruption episode.

    Notation: demand d_t and served s_t per day (retailers). An *episode* is a maximal union of disruption windows.
      reference service  f_ref = sum(s)/sum(d) over days [WARMUP, first start) when that has >= 7 days, else 1.0 (assumed)
      degraded day       d_t > 0 and s_t/d_t < f_ref - 0.05
      recovery           first day r >= end of the episode that starts 5 consecutive non-degraded days
                         (before the next episode starts); recovery time = r - end
      evaluation window  [start, r) when recovered, otherwise [start, next episode start or horizon)
      shortfall          sum over the window of max(0, f_ref*d_t - s_t)      (lost demand relative to normal service)
      loss ratio  L      shortfall / (f_ref * sum(d_t over the DISRUPTION windows themselves))   (pooled over episodes)
      index  S           1 - L, clipped to [0, 1]: "service retained, counting the aftermath against the disruption's own
                         window". Anything that adds shortfall (deeper damage, slower recovery) lowers S, nothing else can;
                         S saturates at 0 once the loss exceeds the disruption window's whole normal service (L is unclipped).
    Outcome: no_disruption | absorbed | recovered | not_recovered.  `score` is S for disrupted runs; for runs without
    any disruption it is the overall fill rate (kept for compatibility) and `index` is None / `applicable` False.
    """
    eps = disruption_episodes(disruptions, H)
    total_d = sum(t["demand"] for t in ts)
    overall = (sum(t["served"] for t in ts) / total_d) if total_d else 1.0
    base = {"version": 3, "parameters": {"warmup_days": WARMUP_DAYS, "reference_min_days": REF_MIN_DAYS,
                                         "recovery_delta": RECOVERY_DELTA, "recovery_days_required": RECOVERY_DAYS_REQUIRED,
                                         "absorbed_score": ABSORBED_SCORE, "depletion_fraction": DEPLETION_FRACTION}}
    if not eps:
        return {**base, "outcome": "no_disruption", "applicable": False, "index": None, "score": round(overall, 4),
                "impact_window_fill_rate": round(overall, 4), "recovery_days": 0, "recovered": True,
                "impact_window": [0, H], "reference": None, "episodes": [], "delayed_impact": False,
                "totals": {"shortfall_units": 0.0, "lost_units": 0, "reference_units": 0.0},
                "notes": ["no disruption occurred: the score is the overall fill rate and says nothing about resilience"]}

    first = eps[0]["start"]
    pre = _fill(ts, WARMUP_DAYS, first) if first - WARMUP_DAYS >= REF_MIN_DAYS else None
    ref, basis = (pre, "pre_disruption") if pre is not None else (1.0, "assumed_full_service")
    theta = max(0.0, ref - RECOVERY_DELTA)
    # v3: reference system stock (mean on-hand over the same undisturbed days). Without it (series lacking `inventory`, or too few days) the
    # recovery rule is service-only, exactly as in v2.
    inv_ref = None
    if first - WARMUP_DAYS >= REF_MIN_DAYS and all("inventory" in ts[d] for d in range(len(ts))):
        inv_ref = sum(ts[d]["inventory"] for d in range(WARMUP_DAYS, first)) / (first - WARMUP_DAYS)
        if inv_ref <= 0:
            inv_ref = None

    def degraded(d: int) -> bool:
        return ts[d]["demand"] > 0 and ts[d]["served"] / ts[d]["demand"] < theta

    def depleted(d: int) -> bool:
        return inv_ref is not None and ts[d]["inventory"] < DEPLETION_FRACTION * inv_ref

    def settled(d: int) -> bool:
        """Service is normal AND the system's stock has been rebuilt: a quiet spell while stock is still run down is not a recovery."""
        return not degraded(d) and not depleted(d)

    out_eps, tot_short, tot_ref, tot_dis_ref, tot_lost = [], 0.0, 0.0, 0.0, 0
    win_served = win_demand = 0
    all_recovered, all_absorbed, rec_days_list, last_eval_end = True, True, [], first
    for i, ep in enumerate(eps):
        s, e = ep["start"], ep["end"]
        nxt = eps[i + 1]["start"] if i + 1 < len(eps) else H
        rec = quiet = None
        censored = ep["censored"] or (nxt == H and H - e < RECOVERY_DAYS_REQUIRED)    # too few days left to observe a recovery
        if not censored:
            for d in range(e, nxt - RECOVERY_DAYS_REQUIRED + 1):
                if quiet is None and not any(degraded(x) for x in range(d, d + RECOVERY_DAYS_REQUIRED)):
                    quiet = d                                                          # v2's recovery day (service only), kept for comparison
                if rec is None and all(settled(x) for x in range(d, d + RECOVERY_DAYS_REQUIRED)):
                    rec = d
                    break
        recovered = rec is not None
        ev_end = rec if recovered else nxt
        dem = sum(ts[d]["demand"] for d in range(s, ev_end))
        srv = sum(ts[d]["served"] for d in range(s, ev_end))
        short = sum(max(0.0, ref * ts[d]["demand"] - ts[d]["served"]) for d in range(s, ev_end))
        ref_units = ref * dem
        dis_ref = ref * sum(ts[d]["demand"] for d in range(s, e))        # normal service of the disruption window itself
        trough = None
        for a in range(s, max(s + 1, ev_end - TROUGH_WINDOW + 1)):
            f = _fill(ts, a, min(ev_end, a + TROUGH_WINDOW))
            if f is not None and (trough is None or f < trough):
                trough = f
        post_short = sum(max(0.0, ref * ts[d]["demand"] - ts[d]["served"]) for d in range(e, ev_end))     # shortfall AFTER the disruption ended
        inv_min = None if inv_ref is None else min(ts[d]["inventory"] for d in range(s, ev_end)) / inv_ref
        ep_index = (1 - short / dis_ref if dis_ref > 0 else (1.0 if short <= 0 else 0.0))
        ep_absorbed = recovered and ep_index >= ABSORBED_SCORE and (trough is None or trough >= theta)
        out_eps.append({
            "start": s, "end": e, "evaluation_end": ev_end, "recovered": recovered, "recovery_days": (rec - e) if recovered else None,
            "interrupted": (not recovered) and (not censored) and nxt < H, "censored": censored,
            "types": sorted({d.type for d in ep["disruptions"]}), "disruptions": len(ep["disruptions"]),
            "during_fill": None if _fill(ts, s, e) is None else round(_fill(ts, s, e), 4),
            "trough_fill": None if trough is None else round(trough, 4),
            "reference_units": round(ref_units, 2), "disruption_reference_units": round(dis_ref, 2),
            "shortfall_units": round(short, 2), "loss_ratio": None if dis_ref <= 0 else round(short / dis_ref, 4),
            "index": round(max(0.0, min(1.0, ep_index)), 4),
            "lost_units": dem - srv, "absorbed": ep_absorbed,
            "disruption_end": e, "impact_end": rec, "horizon_ended_before_recovery": (not recovered) and nxt == H,
            "service_quiet_day": quiet, "post_disruption_shortfall_units": round(post_short, 2), "delayed_impact": post_short > DELAYED_TOLERANCE,
            "min_inventory_ratio": None if inv_min is None else round(inv_min, 4), "inventory_depleted": None if inv_min is None else inv_min < DEPLETION_FRACTION})
        tot_short += short
        tot_ref += ref_units
        tot_dis_ref += dis_ref
        tot_lost += dem - srv
        win_served += srv
        win_demand += dem
        all_recovered &= recovered
        all_absorbed &= ep_absorbed
        if recovered:
            rec_days_list.append(rec - e)
        last_eval_end = ev_end
    loss_ratio = tot_short / tot_dis_ref if tot_dis_ref > 0 else None
    index = max(0.0, min(1.0, 1 - loss_ratio)) if loss_ratio is not None else (1.0 if tot_short <= 0 else 0.0)
    outcome = "not_recovered" if not all_recovered else ("absorbed" if all_absorbed else "recovered")
    notes = ["index = 1 - (service lost from the first disruption until the impact ended) / (normal service of the disruption windows), "
             "clipped to [0, 1]; loss_ratio is the unclipped value",
             "v3: the impact ends only when service is normal AND system stock is back above "
             f"{int(DEPLETION_FRACTION * 100)} % of its pre-disruption level for {RECOVERY_DAYS_REQUIRED} days; a quiet spell with stock still depleted is not a recovery"]
    if inv_ref is None:
        notes.append("no pre-disruption stock reference (series without inventory, or fewer than 7 undisturbed days): recovery judged on service only, as in v2")
    if basis != "pre_disruption":
        notes.append("fewer than 7 undisturbed days after warm-up: reference service assumed to be 100 %, so impact may be overstated")
    if any(e["censored"] for e in out_eps):
        notes.append("a disruption is still active at the end of the horizon: recovery is not observable")
    if any(e["interrupted"] for e in out_eps):
        notes.append("a later disruption began before the earlier episode recovered")
    return {**base, "outcome": outcome, "applicable": True, "index": round(index, 4), "score": round(index, 4),
            "impact_window_fill_rate": round(win_served / win_demand, 4) if win_demand else 1.0,
            "recovery_days": max(rec_days_list) if all_recovered else None, "recovered": all_recovered,
            "impact_window": [first, last_eval_end],
            "reference": {"fill_rate": round(ref, 4), "basis": basis, "degraded_below": round(theta, 4),
                          "inventory": None if inv_ref is None else round(inv_ref, 2), "depleted_below": None if inv_ref is None else round(DEPLETION_FRACTION * inv_ref, 2)},
            "delayed_impact": any(e["delayed_impact"] for e in out_eps),
            "episodes": out_eps,
            "loss_ratio": None if loss_ratio is None else round(loss_ratio, 4),
            "totals": {"shortfall_units": round(tot_short, 2), "lost_units": tot_lost, "reference_units": round(tot_ref, 2),
                       "post_disruption_shortfall_units": round(sum(e["post_disruption_shortfall_units"] for e in out_eps), 2),
                       "disruption_reference_units": round(tot_dis_ref, 2)},
            "notes": notes}


# =====================================================================================================
# Bullwhip
# =====================================================================================================
SETTLE_DAYS = 7              # days after a disruption window that are still excluded (pipeline settling)
MIN_BULLWHIP_DAYS = 20       # undisturbed days needed for a meaningful variability estimate
_EPS = 1e-9


def _detrended(days: Sequence[int], values: Sequence[float]) -> list[float]:
    """Residuals of an ordinary least-squares line value ~ a + b*day (removes a steady trend, keeps fluctuations)."""
    n = len(days)
    mx, my = sum(days) / n, sum(values) / n
    sxx = sum((x - mx) ** 2 for x in days)
    b = sum((x - mx) * (y - my) for x, y in zip(days, values)) / sxx if sxx > 0 else 0.0
    return [y - (my + b * (x - mx)) for x, y in zip(days, values)]


def _var(xs: Sequence[float]) -> float:
    m = sum(xs) / len(xs)
    return sum((x - m) ** 2 for x in xs) / len(xs)


def compute_bullwhip(demand: Sequence[float], orders_by_tier: dict[str, Sequence[float]], disruptions: Iterable[Any], H: int,
                     warmup: int = WARMUP_DAYS, settle: int = SETTLE_DAYS, min_days: int = MIN_BULLWHIP_DAYS) -> dict[str, Any]:
    """Amplification of fluctuations from consumer demand to each tier's orders, on undisturbed days.

      days used     all days >= warmup that are not inside a disruption window or its `settle`-day aftermath
      residuals     each daily series is detrended by an ordinary least-squares line over the used days
      ratio[tier]   sd(residuals of tier orders) / sd(residuals of consumer demand)
      variance_ratio  = ratio ** 2   (the textbook Var(O)/Var(D) form)
    1 = orders fluctuate as much as demand; > 1 amplified; < 1 smoothed. None when it cannot be defined: too few
    undisturbed days, or demand with (numerically) zero variance. Says nothing about disturbed periods.
    """
    blocked = set()
    for d in disruptions:
        blocked.update(range(max(0, d.start), min(H, d.start + d.duration + settle)))
    days = [t for t in range(warmup, H) if t not in blocked]
    used, excluded = len(days), (H - warmup) - len(days)
    out: dict[str, Any] = {"version": 2, "demand_cv": None, "ratio": {t: None for t in orders_by_tier},
                           "variance_ratio": {t: None for t in orders_by_tier},
                           "basis": {"days_used": used, "days_excluded_for_disruption": excluded, "warmup_days": warmup,
                                     "settle_days": settle, "demand_mean": None, "demand_sd": None},
                           "comparable": False, "notes": []}
    if used < min_days:
        out["notes"].append(f"only {used} undisturbed days after warm-up (< {min_days}): bullwhip not estimated")
        return out
    dem = [float(demand[t]) for t in days]
    mean_d = sum(dem) / used
    res_d = _detrended(days, dem)
    sd_d = math.sqrt(_var(res_d))
    out["basis"]["demand_mean"] = round(mean_d, 3)
    out["basis"]["demand_sd"] = round(sd_d, 3)
    out["demand_cv"] = round(math.sqrt(_var(dem)) / mean_d, 3) if mean_d > 0 else None
    if sd_d < _EPS:
        out["notes"].append("demand has no fluctuation on the undisturbed days: the ratio is undefined (any order variability is infinite amplification)")
        out["order_sd"] = {t: round(math.sqrt(_var(_detrended(days, [float(o[x]) for x in days]))), 3) for t, o in orders_by_tier.items()}
        return out
    for tier, o in orders_by_tier.items():
        sd_o = math.sqrt(_var(_detrended(days, [float(o[x]) for x in days])))
        out["ratio"][tier] = round(sd_o / sd_d, 2)
        out["variance_ratio"][tier] = round((sd_o / sd_d) ** 2, 2)
    out["comparable"] = True
    out["notes"].append("measured on undisturbed days only; trends removed; says nothing about behaviour during disruptions")
    return out
