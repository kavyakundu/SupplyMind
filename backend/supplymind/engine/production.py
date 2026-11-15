"""Manufacturing arithmetic shared by both engines (PC-06). Semantics are documented in docs/METRICS_METHODOLOGY.md §6.

`bom_ratio` of a manufacturer = raw-material units consumed per finished unit (one aggregate input; not a multi-component BOM).
Raw material is counted in whole units, so a ratio such as 1.5 or 0.4 cannot consume a whole number of raw units for every single
finished unit. Instead of rounding each production batch (which, for example at bom 0.5 and one finished unit per day, consumed
NO raw material at all, and at bom 1.5 and seven units per day consumed 0.5 too little every day), consumption is exact on a
CUMULATIVE basis:

        raw consumed in total = ceil(bom x finished produced in total)       (always)

so the material actually consumed never differs from bom x produced by one raw unit or more. The fraction of a raw unit that has
been consumed ahead of need (always < 1) is a "production credit" that later units use first; it is the only inexactness.
"""
from __future__ import annotations

from fractions import Fraction
from math import ceil, floor


def as_ratio(bom: float) -> Fraction:
    """The ratio as the user typed it (1.1 means 11/10, not its binary approximation), so ceilings are exact."""
    return Fraction(repr(float(bom)))


def plan_production(raw: int, produced: int, consumed: int, bom: float, capacity: int) -> tuple[int, int]:
    """(finished units to make today, raw units to consume today).

    raw       raw material on hand            produced  finished units made so far     consumed  raw units consumed so far
    capacity  finished units the plant can make today
    Invariant maintained by every call:  consumed == ceil(bom x produced)  and  0 <= units consumed today <= raw.
    """
    b = as_ratio(bom)
    q_max = floor((consumed + raw) / b) - produced           # largest q with ceil(b (produced+q)) <= consumed + raw
    q = max(0, min(int(capacity), q_max))
    need = ceil(b * (produced + q)) - consumed
    return q, need
