"""Decision-policy model of the agent engine (PC-10): role objectives, per-agent configuration and supplier allocation.

Pure functions and data: no access to the world, to other agents or to ground truth. Everything a function here receives about a supplier is
what the *buyer* knows: catalogue data (price, lane cost, advertised reliability, lead time) and its own scorecard built from messages.
Methodology and the status of every parameter (convention / hypothesis / evidence): docs/AGENT_POLICY_METHODOLOGY.md.

Versions. `shared` = the decision rule every agent used before PC-10 (policy version 1.0.0, kept bit-for-bit as the default). `role` = role-specific
objectives and diversification (policy version 2.0.0). A stored scenario without `decision_policy` is a `shared` scenario forever.
"""
from __future__ import annotations

import zlib
from dataclasses import dataclass
from typing import Any

DECISION_POLICY_VERSIONS = {"shared": "1.0.0", "role": "2.0.0"}

# Criteria of the supplier score (all dimensionless, larger is better, except `risk` which is subtracted):
#   rel   believed on-time reliability of the supplier (own scorecard; or the advertised figure when learning = advertised)
#   lead  fastest believed lead time among the candidates / this supplier's lead time
#   cost  cheapest landed unit cost (price + lane cost) among the candidates / this supplier's landed cost
#   fill  believed share of an order that the supplier accepts
#   risk  supply-risk estimate: 1 - rel, plus 0.08 per recent consecutive failure (max 3) plus 0.3 x the share of late orders
SHARED_WEIGHTS = {"rel": 0.4, "lead": 0.2, "cost": 0.2, "fill": 0.2, "risk": 0.0}      # the pre-PC-10 constants
PROFILES: dict[str, dict[str, float]] = {
    "shared": SHARED_WEIGHTS,
    "cost": {"rel": 0.15, "lead": 0.10, "cost": 0.60, "fill": 0.15, "risk": 0.0},
    "reliability": {"rel": 0.60, "lead": 0.10, "cost": 0.10, "fill": 0.20, "risk": 0.0},
    "risk_aware": {"rel": 0.30, "lead": 0.15, "cost": 0.20, "fill": 0.15, "risk": 0.20},
}

# Role objectives: what each agent type is trying to do locally, which criteria it weighs for its own suppliers, and its default sourcing rule.
# The weights are CONVENTIONS chosen from the role's job description before any experiment; they are not calibrated or tuned (see the methodology).
ROLES: dict[str, dict[str, Any]] = {
    "retailer": {
        "objective": "service fulfilment first (never turn a customer away), then landed cost; holds little stock so lead time matters",
        "priorities": ["service fulfilment", "lead time", "supplier reliability", "purchase cost", "holding cost"],
        "weights": {"rel": 0.30, "lead": 0.30, "cost": 0.10, "fill": 0.20, "risk": 0.10},
        "sourcing": "primary_backup", "constraints": ["storage capacity", "known supplier capacity (from partial acceptances only)"]},
    "distributor": {
        "objective": "keep stores supplied reliably at a moderate cost; balance service against holding cost",
        "priorities": ["delivery reliability", "service fulfilment", "purchase cost", "lead time", "holding cost"],
        "weights": {"rel": 0.30, "lead": 0.20, "cost": 0.20, "fill": 0.20, "risk": 0.10},
        "sourcing": "primary_backup", "constraints": ["storage capacity", "known supplier capacity"]},
    "warehouse": {
        "objective": "cost-efficient bulk replenishment; spread volume over its sources so that one failure does not empty the hub",
        "priorities": ["purchase cost", "supplier reliability", "supply risk", "holding cost"],
        "weights": {"rel": 0.25, "lead": 0.15, "cost": 0.35, "fill": 0.15, "risk": 0.10},
        "sourcing": "diversified", "constraints": ["storage capacity", "max share per supplier", "known supplier capacity"]},
    "manufacturer": {
        "objective": "production continuity (capacity utilisation): raw material must arrive; accepts a cost premium for dependable, diversified supply",
        "priorities": ["supply risk", "supplier reliability", "capacity utilisation", "lead-time risk", "purchase cost"],
        "weights": {"rel": 0.35, "lead": 0.15, "cost": 0.15, "fill": 0.15, "risk": 0.20},
        "sourcing": "diversified", "params": {"max_cost_premium": 0.5},      # production continuity: accepts up to +50 % landed cost for a second source
        "constraints": ["storage capacity", "max share per supplier", "known supplier capacity"]},
    "supplier": {
        "objective": "delivery reliability and capacity utilisation: promise only what it can ship, pad promises with its own delivery record",
        "priorities": ["delivery reliability", "capacity utilisation"],
        "weights": None, "sourcing": None, "constraints": ["own capacity", "own backlog horizon"]},
}

SOURCING_MODES = ("single", "primary_backup", "diversified")
# Keys an individual agent may override (everything else is scenario-wide: it describes the world's information flow, not one agent's choices).
OVERRIDABLE = ("selection_profile", "sourcing", "max_share", "max_suppliers", "max_cost_premium", "min_reliability", "spread",
               "smoothing_days", "forecast_window", "learning", "weights")
SELECTION_PROFILES = (None, "shared", "role", "cost", "reliability", "risk_aware")
WEIGHT_KEYS = ("rel", "lead", "cost", "fill", "risk")

POLICY_EXTRA_DEFAULTS: dict[str, Any] = {
    "decision_policy": "shared",      # shared (pre-PC-10, policy 1.0.0) | role (role objectives, policy 2.0.0)
    "selection_profile": None,        # None = per decision_policy (shared -> shared, role -> the agent's role weights) | shared | role | cost | reliability | risk_aware
    "sourcing": None,                 # None = per decision_policy (shared -> primary_backup, role -> the role's default) | single | primary_backup | diversified
    "max_share": 0.7,                 # diversified: largest share of one order that goes to one supplier
    "max_suppliers": 3,               # diversified: most suppliers used for one order
    "max_cost_premium": 0.25,         # diversified: a supplier is used only if its landed unit cost <= best x (1 + premium)
    "min_reliability": 0.5,           # diversified: suppliers believed less reliable than this are not used while a better one exists
    "spread": 0.25,                   # diversified: a supplier scoring more than this below the best is not used
    "weights": None,                  # optional explicit criterion weights {rel, lead, cost, fill, risk} (override of the profile)
    "role_overrides": {},             # {"retailer": {...}}: overrides for every agent of a type
    "agent_overrides": {},            # {"R1": {...}}: overrides for one agent (wins over role_overrides)
}
EXTRA_ENUMS = {"decision_policy": ("shared", "role"), "selection_profile": SELECTION_PROFILES, "sourcing": (None,) + SOURCING_MODES}
EXTRA_BOUNDS = {"max_share": (0.34, 1.0), "max_suppliers": (1, 10), "max_cost_premium": (0.0, 5.0), "min_reliability": (0.0, 1.0), "spread": (0.01, 1.0)}


def weights_errors(w: Any, where: str) -> list[str]:
    if w is None:
        return []
    if not isinstance(w, dict) or not set(w) <= set(WEIGHT_KEYS) or not w:
        return [f"{where}.weights must be an object with keys from {list(WEIGHT_KEYS)}"]
    errs = [f"{where}.weights.{k} must be a number between 0 and 1" for k, v in w.items() if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v <= 1]
    if not errs and sum(w.values()) <= 0:
        errs.append(f"{where}.weights must not all be zero")
    return errs


def effective_policy(base: dict[str, Any], node_key: str, node_type: str) -> dict[str, Any]:
    """The policy one agent actually uses: scenario-wide base < role defaults (decision_policy = role) < role_overrides[type] < agent_overrides[key].
    Returns a NEW dict (agents never share mutable policy state) with the resolved `selection_profile`, `sourcing` and `weights`."""
    p = dict(base)
    role = ROLES.get(node_type) or {}
    layers: list[dict[str, Any]] = []
    if base.get("decision_policy") == "role" and role.get("weights"):
        layers.append({"selection_profile": "role", "sourcing": role["sourcing"], **role.get("params", {})})
    layers.append({k: v for k, v in (base.get("role_overrides") or {}).get(node_type, {}).items()})
    layers.append({k: v for k, v in (base.get("agent_overrides") or {}).get(node_key, {}).items()})
    chosen: dict[str, Any] = {}
    for layer in layers:
        for k, v in layer.items():
            if k in OVERRIDABLE:
                chosen[k] = v
    for k in ("selection_profile", "sourcing"):                    # an explicit scenario-wide value applies below the role/agent layers
        if k not in chosen and base.get(k) is not None:
            chosen[k] = base[k]
    p.update({k: v for k, v in chosen.items() if k not in ("selection_profile", "sourcing", "weights")})   # (the role's own params sit below explicit overrides)
    prof = chosen.get("selection_profile") or "shared"
    if chosen.get("weights") or base.get("weights"):
        w = dict(chosen.get("weights") or base.get("weights"))
        prof = "custom"
    elif prof == "role":
        w = dict(role["weights"]) if role.get("weights") else dict(SHARED_WEIGHTS)
    else:
        w = dict(PROFILES[prof])
    total = sum(w.get(k, 0.0) for k in WEIGHT_KEYS) or 1.0
    p["weights"] = {k: w.get(k, 0.0) / total for k in WEIGHT_KEYS} if prof == "custom" else {k: w.get(k, 0.0) for k in WEIGHT_KEYS}
    p["selection_profile"] = prof
    p["sourcing"] = chosen.get("sourcing") or "primary_backup"
    uses_v2 = base.get("decision_policy") == "role" or prof != "shared" or p["sourcing"] != "primary_backup"
    p["decision_policy_version"] = DECISION_POLICY_VERSIONS["role" if uses_v2 else "shared"]
    return p


def objective_card(node_key: str, node_type: str, p: dict[str, Any]) -> dict[str, Any]:
    """Human- and machine-readable statement of what this agent optimises, stored in the run (summary) and echoed in the decision trace."""
    role = ROLES.get(node_type, {})
    return {"agent": node_key, "type": node_type, "objective": role.get("objective"), "priorities": role.get("priorities"),
            "selection_profile": p.get("selection_profile"), "weights": p.get("weights"), "sourcing": p.get("sourcing"),
            "max_share": p["max_share"] if p.get("sourcing") == "diversified" else None,
            "max_suppliers": p["max_suppliers"] if p.get("sourcing") == "diversified" else None,
            "max_cost_premium": p["max_cost_premium"] if p.get("sourcing") == "diversified" else None,
            "min_reliability": p["min_reliability"] if p.get("sourcing") == "diversified" else None,
            "constraints": role.get("constraints"), "policy_version": p.get("decision_policy_version")}


def tie_order(buyer: str, partner: str) -> int:
    """Deterministic tie-break that does not depend on how supplier keys sort (equal scores must not always favour 'S1')."""
    return zlib.crc32(f"{buyer}>{partner}".encode())


@dataclass
class Row:
    """One candidate supplier as the buyer sees it."""
    partner: str
    score: float
    rel: float
    fill: float
    lead: float
    landed: float                  # price + lane cost per unit (catalogue data)
    hint: float | None             # largest quantity the buyer has seen the supplier accept (from an order acknowledgement), else None
    risk: float
    parts: dict[str, float]


def allocate(qty: int, rows: list[Row], mode: str, p: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """Split one purchase of `qty` units over the ranked candidates (best first).

    Returns (lines, rejected) where lines = [{supplier, qty, share, ...}] summing to <= qty (never more) and rejected maps supplier -> why it got nothing.
    Rules (deterministic, no optimisation):
      single          best supplier only (at most its known capacity); the rest of the need is not ordered elsewhere.
      diversified     eligible = best + others that (a) believed reliability >= min_reliability, (b) score within `spread` of the best, (c) landed cost <=
                      best x (1 + max_cost_premium), (d) among the `max_suppliers` best. Shares are proportional to (score - (best - spread)), no supplier
                      above `max_share` (excess is redistributed), none above its KNOWN capacity hint; leftovers go to suppliers whose capacity is unknown.
    Integer quantities by largest remainder; a line below 1 unit is dropped and its units go to the best supplier.
    """
    rejected: dict[str, str] = {}
    best = rows[0]
    if qty < 1:
        return [], {r.partner: "nothing to order" for r in rows}
    if mode != "diversified":
        for r in rows[1:]:
            rejected[r.partner] = "single-source policy" if mode == "single" else "backup only"
        q = qty if not best.hint else min(qty, int(best.hint))
        return ([{"supplier": best.partner, "qty": q, "share": round(q / qty, 3)}] if q >= 1 else []), rejected
    floor = best.score - p["spread"]
    eligible = [best]
    for r in rows[1:]:
        if len(eligible) >= p["max_suppliers"]:
            rejected[r.partner] = f"beyond max_suppliers={p['max_suppliers']}"
        elif r.rel < p["min_reliability"]:
            rejected[r.partner] = f"believed reliability {r.rel:.2f} < min_reliability {p['min_reliability']:.2f}"
        elif r.score < floor:
            rejected[r.partner] = f"score {r.score:.2f} more than spread {p['spread']:.2f} below the best ({best.score:.2f})"
        elif best.landed > 0 and r.landed > best.landed * (1.0 + p["max_cost_premium"]):
            rejected[r.partner] = f"landed cost {r.landed:.2f} exceeds best {best.landed:.2f} by more than {p['max_cost_premium']:.0%}"
        else:
            eligible.append(r)
    util = {r.partner: max(r.score - floor, 1e-9) for r in eligible}
    cap = {r.partner: (float(qty) if not r.hint else min(float(qty), float(r.hint))) for r in eligible}
    share: dict[str, float] = {}
    active = list(eligible)
    left = float(qty)
    while active:                                                   # water-filling: cap by max_share and by known capacity, redistribute the rest
        tot = sum(util[r.partner] for r in active)
        capped = []
        for r in active:
            want = left * util[r.partner] / tot
            limit = min(p["max_share"] * qty, cap[r.partner]) if len(eligible) > 1 else cap[r.partner]
            if want > limit + 1e-9:
                capped.append((r, limit))
        if not capped:
            for r in active:
                share[r.partner] = left * util[r.partner] / tot
            left = 0.0
            break
        for r, limit in capped:
            share[r.partner] = limit
            left -= limit
            active.remove(r)
    # max_share limits concentration; it must not make the buyer UNDER-order when the others cannot take the rest (found on development seeds: a 70 % cap with a
    # small second supplier left 5 % of every order unplaced and drained the buffers). Units that would otherwise be unplaced go to suppliers that still have
    # known headroom, exceeding max_share, and the line says so. Known-capacity limits are never exceeded.
    relaxed: set[str] = set()
    unplaced = qty - sum(share.values())
    if unplaced > 1e-9:
        for r in sorted(eligible, key=lambda r: (-util[r.partner], tie_order("", r.partner))):
            room = cap[r.partner] - share.get(r.partner, 0.0)
            if room > 1e-9 and unplaced > 1e-9:
                add = min(room, unplaced)
                share[r.partner] = share.get(r.partner, 0.0) + add
                unplaced -= add
                relaxed.add(r.partner)
    # Overflow: preferences (cost premium, score spread, number of suppliers) must not leave a real need unmet. Units still unplaced go, in rank order, to the
    # candidates that were set aside by those PREFERENCES (not by the reliability floor), up to their known capacity, and the line says so.
    overflow: set[str] = set()
    if unplaced > 1e-9:
        for r in rows:
            if r.partner in share or unplaced <= 1e-9 or r.rel < p["min_reliability"]:
                continue
            take = min(float(r.hint) if r.hint else float(qty), unplaced)
            if take > 1e-9:
                share[r.partner] = take
                unplaced -= take
                overflow.add(r.partner)
                rejected.pop(r.partner, None)
                util[r.partner], cap[r.partner] = 1e-9, take
                eligible.append(r)
    allocated = sum(share.values())                                 # may still be < qty when every supplier's KNOWN capacity is exhausted: the rest is not ordered
    base = {k: int(v) for k, v in share.items()}
    order = sorted(share, key=lambda k: (-(share[k] - base[k]), -util[k], tie_order("", k)))
    short = int(round(min(qty, allocated))) - sum(base.values())
    for k in order[:max(0, short)]:
        if base[k] + 1 <= cap[k] + 1e-9:
            base[k] += 1
    by_partner = {r.partner: r for r in eligible}
    lines = []
    for r in eligible:
        q = base.get(r.partner, 0)
        if q >= 1:
            lines.append({"supplier": r.partner, "qty": q, **({"max_share_relaxed": True} if r.partner in relaxed and q > p["max_share"] * qty + 1 else {}),
                          **({"overflow": True} if r.partner in overflow else {})})
        elif r.partner != best.partner:
            rejected[r.partner] = "share rounded to less than one unit"
    if not lines:
        return [], rejected
    total = sum(l["qty"] for l in lines)
    for l in lines:
        l["share"] = round(l["qty"] / total, 3)
    lines.sort(key=lambda l: (-l["qty"], tie_order("", l["supplier"])))
    return lines, rejected
