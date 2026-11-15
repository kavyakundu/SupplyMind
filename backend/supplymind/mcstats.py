"""Statistics for Monte-Carlo batches (PC-08). Pure functions, standard library only; formulas are documented in
docs/METRICS_METHODOLOGY.md §9 and checked against hand-calculated examples in tests/test_mcstats.py.

Everything here describes a SAMPLE of simulated trials. A confidence interval is a statement about the sampling variability of the mean
under the assumption that the trials are independent draws, and (for the t-interval) that the mean is approximately normal; it is
neither a proof that one strategy is better nor a statement about the real world.
"""
from __future__ import annotations

import math
from functools import lru_cache
from typing import Any, Iterable, Sequence

FEW_TRIALS = 10         # below this, intervals and percentiles are flagged as unreliable
MODEST_TRIALS = 30


def is_finite(x: Any) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def finite_values(xs: Iterable[Any]) -> tuple[list[float], int]:
    """(finite numbers, how many entries were missing or non-finite)."""
    out, bad = [], 0
    for x in xs:
        if is_finite(x):
            out.append(float(x))
        else:
            bad += 1
    return out, bad


def percentile(sorted_xs: Sequence[float], p: float) -> float:
    """Linear interpolation between order statistics (Hyndman-Fan type 7, the default of R and NumPy):
    h = (n-1) p/100, value = x[floor h] + (h - floor h)(x[floor h + 1] - x[floor h])."""
    n = len(sorted_xs)
    h = (n - 1) * p / 100.0
    lo = math.floor(h)
    hi = min(lo + 1, n - 1)
    return sorted_xs[lo] + (h - lo) * (sorted_xs[hi] - sorted_xs[lo])


def _betacf(a: float, b: float, x: float) -> float:
    """Continued fraction for the incomplete beta function (modified Lentz)."""
    tiny = 1e-300
    qab, qap, qam = a + b, a + 1.0, a - 1.0
    c, d = 1.0, 1.0 - qab * x / qap
    d = 1.0 / (d if abs(d) > tiny else tiny)
    h = d
    for m in range(1, 400):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d; d = 1.0 / (d if abs(d) > tiny else tiny)
        c = 1.0 + aa / c; c = c if abs(c) > tiny else tiny
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d; d = 1.0 / (d if abs(d) > tiny else tiny)
        c = 1.0 + aa / c; c = c if abs(c) > tiny else tiny
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < 1e-14:
            break
    return h


def _betainc(a: float, b: float, x: float) -> float:
    """Regularised incomplete beta function I_x(a, b)."""
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    ln_front = math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log(1.0 - x)
    if x < (a + 1.0) / (a + b + 2.0):
        return math.exp(ln_front) * _betacf(a, b, x) / a
    return 1.0 - math.exp(ln_front) * _betacf(b, a, 1.0 - x) / b


def t_cdf(t: float, df: float) -> float:
    """Student-t distribution function: P(T <= t) = 1 - I_x(df/2, 1/2) / 2 for t > 0, x = df / (df + t^2)."""
    x = df / (df + t * t)
    tail = 0.5 * _betainc(df / 2.0, 0.5, x)
    return 1.0 - tail if t > 0 else tail


@lru_cache(maxsize=4096)
def t_quantile(p: float, df: int) -> float:
    """Inverse of `t_cdf` by bisection (accuracy ~1e-12). `p` in (0.5, 1)."""
    if not 0.5 < p < 1.0 or df < 1:
        raise ValueError("t_quantile needs 0.5 < p < 1 and df >= 1")
    lo, hi = 0.0, 1.0
    while t_cdf(hi, df) < p:
        hi *= 2.0
        if hi > 1e12:
            break
    for _ in range(80):                       # 80 halvings: below double-precision resolution
        mid = (lo + hi) / 2.0
        if t_cdf(mid, df) < p:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2.0


def mean_interval(xs: Sequence[float], confidence: float) -> dict[str, Any]:
    """Student-t interval for the mean: mean ± t_{1-(1-c)/2, n-1} · s / sqrt(n)."""
    n = len(xs)
    base = {"level": confidence, "method": "student_t", "low": None, "high": None, "status": "ok"}
    if n < 2:
        return {**base, "status": "insufficient_samples"}
    m = sum(xs) / n
    s = math.sqrt(sum((x - m) ** 2 for x in xs) / (n - 1))
    if s == 0.0:
        return {**base, "low": m, "high": m, "status": "degenerate"}      # every value identical: no sampling variability observed
    half = t_quantile(1.0 - (1.0 - confidence) / 2.0, n - 1) * s / math.sqrt(n)
    return {**base, "low": m - half, "high": m + half, "status": "ok" if n >= FEW_TRIALS else "few_samples"}


def describe(values: Iterable[Any], confidence: float = 0.95) -> dict[str, Any]:
    """Summary of one metric over the trials: n, mean, median, sample standard deviation (n-1), min, max, P5/P25/P75/P95, interval of the mean."""
    xs, excluded = finite_values(values)
    n = len(xs)
    out: dict[str, Any] = {"n": n, "excluded": excluded, "mean": None, "median": None, "sd": None, "min": None, "max": None,
                           "p5": None, "p25": None, "p75": None, "p95": None, "ci": mean_interval([], confidence)}
    if n == 0:
        return out
    s = sorted(xs)
    m = sum(xs) / n
    out.update(mean=m, median=percentile(s, 50), min=s[0], max=s[-1], p5=percentile(s, 5), p25=percentile(s, 25),
               p75=percentile(s, 75), p95=percentile(s, 95),
               sd=math.sqrt(sum((x - m) ** 2 for x in xs) / (n - 1)) if n > 1 else None, ci=mean_interval(xs, confidence))
    return out


def describe_paired(pairs: Iterable[tuple[Any, Any]], higher_is_better: bool | None, confidence: float = 0.95) -> dict[str, Any]:
    """Paired comparison of (baseline, treatment) per trial. Differences are treatment − baseline, so a positive difference means the
    treatment value is larger. A pair with a missing or non-finite member is excluded as a pair (never replaced by 0).
    `fraction_better` counts pairs where the treatment is strictly better in the metric's good direction (`None` direction: not reported);
    ties are reported separately and are NOT counted as better."""
    base, treat, excluded = [], [], 0
    for b, t in pairs:
        if is_finite(b) and is_finite(t):
            base.append(float(b)); treat.append(float(t))
        else:
            excluded += 1
    diffs = [t - b for b, t in zip(base, treat)]
    d = describe(diffs, confidence)
    n = len(diffs)
    wins = sum(1 for x in diffs if (x > 0 if higher_is_better else x < 0)) if higher_is_better is not None else None
    losses = sum(1 for x in diffs if (x < 0 if higher_is_better else x > 0)) if higher_is_better is not None else None
    ties = sum(1 for x in diffs if x == 0)
    return {"n": n, "excluded_pairs": excluded, "mean_baseline": sum(base) / n if n else None, "mean_treatment": sum(treat) / n if n else None,
            "diff": {k: d[k] for k in ("mean", "median", "sd", "min", "max", "p5", "p25", "p75", "p95", "ci")},
            "higher_is_better": higher_is_better, "better": wins, "worse": losses, "ties": ties,
            "fraction_better": (wins / n) if (n and wins is not None) else None}


def sample_warnings(n: int, paired: bool) -> list[str]:
    w = []
    if n == 0:
        w.append("no completed trials yet: nothing to summarise")
    elif n < 2:
        w.append("a single trial: no spread, standard deviation or interval can be estimated")
    elif n < FEW_TRIALS:
        w.append(f"only {n} trials: intervals and percentiles are very unreliable (fewer than {FEW_TRIALS})")
    elif n < MODEST_TRIALS:
        w.append(f"{n} trials: the t-interval assumes the mean is roughly normal, which is doubtful with fewer than {MODEST_TRIALS} trials")
    return w


# ---- multiple comparisons (PC-48) -------------------------------------------------------------------------------------------------
def paired_t_test(pairs: Iterable[tuple[Any, Any]]) -> dict[str, Any]:
    """Two-sided paired t-test of H0: mean(treatment - baseline) = 0. t = mean / (s / sqrt(n)), df = n - 1, p = 2 (1 - F_t(|t|)).
    Pairs with a missing/non-finite member are dropped. n < 2 gives p = None; all differences identical and non-zero gives p = 0.0 (no spread to explain it);
    all differences zero gives p = 1.0."""
    d = [float(t) - float(b) for b, t in pairs if is_finite(b) and is_finite(t)]
    n = len(d)
    if n < 2:
        return {"n": n, "mean": (d[0] if d else None), "t": None, "df": None, "p": None}
    m = sum(d) / n
    sd = math.sqrt(sum((x - m) ** 2 for x in d) / (n - 1))
    if sd == 0.0:
        return {"n": n, "mean": m, "t": None, "df": n - 1, "p": 1.0 if m == 0.0 else 0.0}
    t = m / (sd / math.sqrt(n))
    return {"n": n, "mean": m, "t": t, "df": n - 1, "p": min(1.0, 2.0 * (1.0 - t_cdf(abs(t), n - 1)))}


def holm_adjust(pvalues: Sequence[float | None]) -> list[float | None]:
    """Holm-Bonferroni step-down adjusted p-values (controls the family-wise error rate at any alpha; no independence assumption).
    Sort ascending p(1) <= ... <= p(m); adjusted p(i) = max_{j<=i} min(1, (m - j + 1) p(j)). None (untestable) entries are left out of m and returned as None."""
    idx = [i for i, p in enumerate(pvalues) if p is not None]
    order = sorted(idx, key=lambda i: pvalues[i])
    m = len(order)
    out: list[float | None] = [None] * len(pvalues)
    run = 0.0
    for rank, i in enumerate(order):
        run = max(run, min(1.0, (m - rank) * float(pvalues[i])))
        out[i] = run
    return out
