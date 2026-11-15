"""PC-12 Stage A evaluation of supplier learning: paired non-inferiority of `observed` against an advertised comparator, and the decomposition of the difference.
Pure functions (stdlib + `mcstats`); no simulation, no randomness. The frozen plan, margins, families and acceptance rule: docs/METRICS_METHODOLOGY.md section 17.

Definitions (all paired by seed, same policy, same engine). For one comparison with observed values O_i and comparator values C_i over n seeds, d_i = O_i - C_i,
mean d, standard deviation s (n - 1), SE = s / sqrt(n), margin delta:
  non-inferiority  H0: mu <= -delta  versus  H1: mu > -delta;  t = (d + delta) / SE with n - 1 degrees of freedom, one-sided p = 1 - F_t(t)
  zero variance    (s = 0, all differences equal): accepted iff d >= -delta exactly (p = 0 accepted, 1 not); `mcstats.paired_t_test` is not used for it
  margins          delta_service = 0.01 (fill rate as a fraction); delta_profit = 0.01 x |mean of the COMPARATOR arm's operating profit over the same seeds|
  family decision  Holm-adjusted p < ALPHA (one-sided 0.025 = the two-sided 0.05 convention), Holm within the declared family only
Non-inferiority is never superiority: every result carries the two-sided 95 % t-interval and a label that says which of the two was shown.
"""
from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

from . import mcstats

DELTA_SERVICE = 0.01
PROFIT_MARGIN_SHARE = 0.01
ALPHA = 0.025
CONFIDENCE = 0.95
LABELS = ("non-inferior and superior", "non-inferior, superiority not shown", "non-inferiority not shown")


def profit_margin(comparator_profits: Sequence[float]) -> float:
    """delta_profit = 0.01 x |mean operating profit of the comparator arm| (over the same seeds); never taken from the observed arm."""
    if not comparator_profits:
        raise ValueError("a profit margin needs the comparator arm's profits")
    return PROFIT_MARGIN_SHARE * abs(sum(comparator_profits) / len(comparator_profits))


def paired_differences(observed: Sequence[float], comparator: Sequence[float]) -> list[float]:
    """d_i = O_i - C_i. The two arms must have the same number of seeds (they are paired by position = by seed)."""
    if len(observed) != len(comparator):
        raise ValueError("paired comparison needs the same number of trials in both arms")
    return [o - c for o, c in zip(observed, comparator)]


def ni_test(observed: Sequence[float], comparator: Sequence[float], delta: float) -> dict[str, Any]:
    """Paired non-inferiority test of O against C with margin `delta` (see the module docstring). Returns the statistics, the unadjusted one-sided p and the two-sided 95 % interval."""
    d = paired_differences(observed, comparator)
    n = len(d)
    if n < 2:
        raise ValueError("a non-inferiority test needs at least two pairs")
    mean = sum(d) / n
    sd = math.sqrt(sum((x - mean) ** 2 for x in d) / (n - 1))
    ci = mcstats.mean_interval(d, CONFIDENCE)
    base = {"n": n, "mean_difference": mean, "sd": sd, "delta": delta, "df": n - 1, "ci95_low": ci["low"], "ci95_high": ci["high"]}
    if sd == 0.0:                                                          # no spread: exact rule, never a t statistic
        return {**base, "se": 0.0, "t": None, "p": 0.0 if mean >= -delta else 1.0, "superiority_p": 0.0 if mean > 0 else 1.0, "degenerate": True}
    se = sd / math.sqrt(n)
    t = (mean + delta) / se
    return {**base, "se": se, "t": t, "p": 1.0 - mcstats.t_cdf(t, n - 1), "superiority_p": 1.0 - mcstats.t_cdf(mean / se, n - 1), "degenerate": False}


def decide_family(tests: Sequence[dict[str, Any]], alpha: float = ALPHA) -> list[dict[str, Any]]:
    """Holm adjustment WITHIN one declared family and the acceptance decision of each test; also the label (non-inferior and superior / non-inferior only / not shown)."""
    adj = mcstats.holm_adjust([t["p"] for t in tests])
    out = []
    for t, h in zip(tests, adj):
        accepted = h < alpha
        label = LABELS[2] if not accepted else (LABELS[0] if (t["ci95_low"] is not None and t["ci95_low"] > 0) else LABELS[1])
        out.append({**t, "holm_p": h, "accepted": accepted, "label": label})
    return out


def decompose(arms: Mapping[str, Sequence[float]]) -> dict[str, list[float]]:
    """Per-seed decomposition of T = O - A1 for ONE policy and ONE outcome from the arms O, A1, O_none, O_score, O_sizing:
         R = O_none - A1            learned reliability / acceptance used in ranking (learned lead used nowhere)
         S = O_score - O_none       learned lead used in ranking
         Z = O_sizing - O_none      learned lead used in order sizing
         I = O - O_score - O_sizing + O_none   residual: interaction plus the learned lead's use in delivery promises (PC-12 plan correction 17.7)
       T = R + S + Z + I holds per seed (checked by `identity_error`)."""
    need = ("O", "A1", "O_none", "O_score", "O_sizing")
    missing = [k for k in need if k not in arms]
    if missing:
        raise ValueError(f"missing arms: {missing}")
    n = len(arms["O"])
    if any(len(arms[k]) != n for k in need):
        raise ValueError("all arms need the same number of seeds")
    o, a1, no, sc, sz = (arms[k] for k in need)
    return {"T": [o[i] - a1[i] for i in range(n)], "R": [no[i] - a1[i] for i in range(n)], "S": [sc[i] - no[i] for i in range(n)],
            "Z": [sz[i] - no[i] for i in range(n)], "I": [o[i] - sc[i] - sz[i] + no[i] for i in range(n)]}


def identity_error(parts: Mapping[str, Sequence[float]]) -> float:
    """Largest |T - (R + S + Z + I)| over the seeds."""
    return max(abs(parts["T"][i] - (parts["R"][i] + parts["S"][i] + parts["Z"][i] + parts["I"][i])) for i in range(len(parts["T"])))


def component_summary(values: Sequence[float]) -> dict[str, Any]:
    """Mean, standard deviation and two-sided 95 % t-interval of one decomposition component (descriptive; no test)."""
    n = len(values)
    mean = sum(values) / n
    sd = math.sqrt(sum((x - mean) ** 2 for x in values) / (n - 1)) if n > 1 else None
    ci = mcstats.mean_interval(values, CONFIDENCE)
    return {"n": n, "mean": mean, "sd": sd, "ci95_low": ci["low"], "ci95_high": ci["high"]}
