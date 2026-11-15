"""Pure numeric helpers (no world access)."""
from __future__ import annotations

import math
from statistics import NormalDist


def poisson_ppf(lam: float, u: float) -> int:
    """Exact Poisson quantile by inversion of a single uniform draw.

    Using one uniform per (node, day) keeps demand realisations coupled across
    scenarios (common random numbers): a spike changes lam, not the underlying draw.
    """
    if lam <= 0:
        return 0
    if lam > 500:
        return max(0, round(NormalDist(lam, math.sqrt(lam)).inv_cdf(min(max(u, 1e-12), 1 - 1e-12))))
    p = math.exp(-lam)
    c, k = p, 0
    limit = int(lam + 20 * math.sqrt(lam) + 50)
    while c < u and k < limit:
        k += 1
        p *= lam / k
        c += p
    return k
