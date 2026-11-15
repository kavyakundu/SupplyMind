"""Multi-supplier benchmark, version 1.1 (PC-48). Pure data and arithmetic: no engine imports, no randomness.

A harsher successor of `supplymind.benchmark_ms` (v1.0.0, untouched, with its results) addressing its documented limitations: aggregate supplier capacity is
cut from 3.7x to 2.0x demand so that capacity binds (no supplier can carry the chain), the default rule's concentration on one supplier becomes a problem, the
cheapest supplier is also the least reliable AND advertises a better reliability than it delivers (a documented trust gap), a control network with ample
capacity makes diversification pure cost, and a knife-edge failure leaves less capacity than demand. Everything else (topology, sister plants, stock rule,
retailers, policies) is the v1.0.0 design.

Versioned (`MS_VERSION`, `definition_hash()`): any change requires a new version and fresh validation seeds; superseded versions and results are kept.
NOT calibrated to any real supply chain.

Suppliers (landed cost = price + lane):
  S1 "Value"    10.0+0.5  rel 0.94 (advertised 0.94)  lead 4  cap 110 (0.55 D)  balanced middle
  S2 "Steady"   11.8+0.5  rel 0.99 (advertised 0.99)  lead 6  cap 100 (0.50 D)  most reliable, slow
  S3 "Express"  11.5+0.9  rel 0.96 (advertised 0.96)  lead 2  cap  60 (0.30 D)  fastest, small, dear
  S4 "Bulk"      9.4+0.4  rel 0.88 (ADVERTISED 0.97)  lead 7  cap 130 (0.65 D)  cheapest and largest, least reliable, over-claims by 9 points
"""
from __future__ import annotations

import hashlib
import json
import math
from typing import Any

from .benchmark import stock_levels

MS_VERSION = "1.1.0"
MS_ID = "multi_supplier_benchmark_v1_1"
HORIZON = 120
START = 30
DEVELOPMENT_SEEDS = [5000 + i for i in range(30)]
VALIDATION_SEEDS = [6000 + i for i in range(30)]          # fresh: disjoint from PC-09 (1000-1029), PC-10 development (2000-2029) and PC-43 (3000-3029, 4000-4029)

DEMAND = {"R1": 45, "R2": 40, "R3": 35, "R4": 30, "R5": 30, "R6": 20}
TOTAL = sum(DEMAND.values())
SUPPLIERS = {
    "S1": dict(name="Value Supplier", price=10.0, reliability=0.94, advertised=0.94, lead=4, lane=0.5, capacity=110),
    "S2": dict(name="Steady Supplier", price=11.8, reliability=0.99, advertised=0.99, lead=6, lane=0.5, capacity=100),
    "S3": dict(name="Express Supplier", price=11.5, reliability=0.96, advertised=0.96, lead=2, lane=0.9, capacity=60),
    "S4": dict(name="Bulk Supplier", price=9.4, reliability=0.88, advertised=0.97, lead=7, lane=0.4, capacity=130),
}
FACTORIES = {"M1": dict(name="Plant North", capacity=220, to_w=2, cost=0.4, extra_in=0), "M2": dict(name="Plant Central", capacity=220, to_w=3, cost=0.5, extra_in=1)}
WAREHOUSES = ["W1", "W2"]
DISTRIBUTORS = ["D1", "D2"]
RETAILER_HOME = {"R1": "D1", "R2": "D1", "R3": "D1", "R4": "D2", "R5": "D2", "R6": "D2"}
PRICE, PENALTY = 30.0, 10.0
AMPLE_FACTOR = 2.2                                              # control network: every supplier capacity x 2.2 (4.4x demand in total; S1 alone could carry 1.2x demand)


def _stock(mu: float, lead: int, factor: float = 1.5) -> dict[str, int]:
    s, S = stock_levels(mu, lead)
    return dict(reorder_point=s, order_up_to=S, initial_inventory=int(round((s + S) / 2)), storage_capacity=int(math.ceil(factor * S / 100.0) * 100))


def network(variant: str | None = None) -> dict[str, Any]:
    """`variant`: None (base); 'ample_capacity' (every supplier x2.2: concentration is harmless and diversification is pure cost)."""
    sup = {k: dict(v) for k, v in SUPPLIERS.items()}
    if variant == "ample_capacity":
        for v in sup.values():
            v["capacity"] = int(round(v["capacity"] * AMPLE_FACTOR))
    elif variant is not None:
        raise ValueError(f"unknown variant {variant!r}")
    nodes: list[dict[str, Any]] = []
    for k, v in sup.items():
        nodes.append(dict(key=k, name=v["name"], type="supplier", capacity=v["capacity"], reliability=v["reliability"], advertised_reliability=v["advertised"], unit_cost=v["price"]))
    mean_lead = math.ceil(sum(v["lead"] for v in sup.values()) / len(sup))
    for k, f in FACTORIES.items():
        nodes.append(dict(key=k, name=f["name"], type="manufacturer", capacity=f["capacity"], holding_cost=0.2, **_stock(TOTAL / len(FACTORIES), mean_lead + f["extra_in"])))
    for k in WAREHOUSES:
        nodes.append(dict(key=k, name=f"Warehouse {k[-1]}", type="warehouse", capacity=TOTAL, holding_cost=0.1, **_stock(TOTAL / len(WAREHOUSES), 3)))
    for k in DISTRIBUTORS:
        nodes.append(dict(key=k, name=f"Distributor {k[-1]}", type="distributor", capacity=TOTAL, holding_cost=0.15, **_stock(TOTAL / len(DISTRIBUTORS), 2)))
    for k, mean in DEMAND.items():
        nodes.append(dict(key=k, name=f"Store {k}", type="retailer", demand_mean=mean, holding_cost=0.3, unit_price=PRICE, stockout_penalty=PENALTY, **_stock(mean, 2, 3.0)))
    lanes: list[dict[str, Any]] = []
    for s, v in sup.items():
        for m, f in FACTORIES.items():
            lanes.append(dict(source=s, target=m, lead_time=v["lead"] + f["extra_in"], unit_cost=v["lane"], capacity=v["capacity"]))
    for m, f in FACTORIES.items():
        for w in WAREHOUSES:
            lanes.append(dict(source=m, target=w, lead_time=f["to_w"], unit_cost=f["cost"], capacity=f["capacity"]))
    for w in WAREHOUSES:
        for d in DISTRIBUTORS:
            lanes.append(dict(source=w, target=d, lead_time=2, unit_cost=0.4, capacity=TOTAL))
    for r, home in RETAILER_HOME.items():
        for d in DISTRIBUTORS:
            lead = 1 if d == home else 2
            lanes.append(dict(source=d, target=r, lead_time=lead, unit_cost=0.3 if lead == 1 else 0.35, capacity=int(math.ceil(2.5 * DEMAND[r]))))
    return {"name": f"Multi-supplier benchmark v{MS_VERSION}" + (f" ({variant})" if variant else ""),
            "description": (f"PC-48 multi-supplier benchmark v{MS_VERSION}: 4 suppliers with binding capacity (2.0x demand in total, none can carry the chain), the cheapest is the least "
                            "reliable and over-claims its reliability (trust gap); 2 sister plants, 2 warehouses, 2 distributors, 6 retailers. NOT calibrated to real data; see docs/MULTI_SUPPLIER_BENCHMARK_V1_1.md."),
            "nodes": nodes, "lanes": lanes}


def landed_cost(s: str) -> float:
    return SUPPLIERS[s]["price"] + SUPPLIERS[s]["lane"]


# ---- policies: the PC-43 set (agent-engine PC-10 keys) + supplementary trust experiments ---------------------------------------------------
POLICIES: dict[str, dict[str, Any]] = {
    "shared": {},
    "single": {"sourcing": "single"},
    "primary_backup": {"sourcing": "primary_backup", "selection_profile": "risk_aware"},
    "diversified": {"sourcing": "diversified"},
    "cost": {"selection_profile": "cost"},
    "reliability": {"selection_profile": "reliability"},
    "risk_aware": {"selection_profile": "risk_aware", "sourcing": "diversified"},
    "role": {"decision_policy": "role"},
}
POLICY_ORDER = ["single", "primary_backup", "diversified", "cost", "reliability", "risk_aware", "role"]
# existing `learning: advertised` switch (buyers start from the catalogue claim instead of the neutral prior); NOT a new learning rule (that is PC-12)
EXTRA_POLICIES: dict[str, dict[str, Any]] = {
    "shared_advertised": {"learning": "advertised"},
    "diversified_advertised": {"sourcing": "diversified", "learning": "advertised"},
    "cost_advertised": {"selection_profile": "cost", "learning": "advertised"},
}


def _d(type_, target, start, duration, magnitude, ramp=0) -> dict[str, Any]:
    return {"type": type_, "start": start, "duration": duration, "target": target, "magnitude": magnitude, "ramp": ramp}


PHASE_EXPERIMENTS = ("B", "F")      # experiments for which order shares by 30-day phase are reported
PREFERRED = "S1"        # FROZEN before validation from the development healthy runs of the shared rule (see docs)


def _experiments() -> list[dict[str, Any]]:
    out = lambda s, start=START, dur=20: _d("supplier_outage", s, start, dur, 1.0)
    return [
        {"id": "A", "name": "Healthy operations (trust gap present)", "disruptions": [], "network": None, "extra": [],
         "expect": "No disruption. With capacity binding, the rule that concentrates on one supplier should already over-order it; cost-focused should save money but suffer from S4's real reliability."},
        {"id": "B", "name": "The preferred supplier fails (S1 Value, 20 d)", "disruptions": [out(PREFERRED)], "network": None, "extra": [],
         "expect": "S1 (110/day) is the largest reliable source; its loss leaves 290/day: allocation across the remaining three matters."},
        {"id": "C", "name": "The cheapest supplier fails (S4 Bulk, 20 d)", "disruptions": [out("S4")], "network": None, "extra": [],
         "expect": "Cost-focused buyers rely on S4 (cheap, unreliable): they lose their main source; reliable-first buyers hardly notice."},
        {"id": "D", "name": "Capacity squeeze: every supplier at 50 % for 40 d", "disruptions": [_d("capacity_loss", s, START, 40, 0.5) for s in SUPPLIERS], "network": None, "extra": [],
         "expect": "200/day (55/50/30/65) for 40 days against demand 200: zero slack, so every policy must use every supplier fully and the pipeline cannot refill; service must fall."},
        {"id": "E", "name": "Sequential failures (S1, then S4, then S3; 15 d each)", "disruptions": [out("S1", START, 15), out("S4", START + 15, 15), out("S3", START + 30, 15)], "network": None, "extra": [],
         "expect": "A different supplier is lost every 15 days; remaining capacity 290, 270, 310/day."},
        {"id": "F", "name": "Knife-edge failure and recovery (the two largest suppliers S1 and S4 fail 30 d, then recover)", "disruptions": [out("S1", START, 30), out("S4", START, 30)], "network": None, "extra": [],
         "expect": "Only S2 and S3 remain: 160/day = 80 % of demand for 30 days, so service must fall for every policy; recovery of S1/S4 is observable in order shares and recovery time."},
        {"id": "G", "name": "Trust gap: observed beliefs vs advertised claims (healthy, with supplementary advertised-trust arms)", "disruptions": [], "network": None,
         "extra": ["shared_advertised", "diversified_advertised", "cost_advertised"],
         "expect": "S4 claims 0.97 and delivers 0.88. Buyers that start from the claim over-use S4 until experience corrects them; buyers that start from the neutral prior (default) learn it."},
        {"id": "H", "name": "Preferred supplier fails and demand surges (R1, R2 x2 for 15 d)", "disruptions": [out(PREFERRED)] + [_d("demand_spike", r, START, 15, 2.0) for r in ("R1", "R2")],
         "network": None, "extra": [], "expect": "Capacity and allocation stressed together on a network with no slack."},
        {"id": "I", "name": "Control: ample supplier capacity (every supplier x2.2), healthy", "disruptions": [], "network": "ample_capacity", "extra": [],
         "expect": "Concentration is harmless here (S1 alone could carry 121 % of demand): diversification should show up as pure cost; cost-focused / shared / single should do as well or better on profit."},
    ]


EXPERIMENTS = _experiments()


def definition() -> dict[str, Any]:
    return {"id": MS_ID, "version": MS_VERSION, "horizon": HORIZON, "start": START, "development_seeds": DEVELOPMENT_SEEDS, "validation_seeds": VALIDATION_SEEDS,
            "suppliers": SUPPLIERS, "factories": FACTORIES, "demand": DEMAND, "network": network(), "variants": {"ample_capacity": network("ample_capacity")},
            "policies": POLICIES, "extra_policies": EXTRA_POLICIES, "experiments": EXPERIMENTS, "preferred": PREFERRED, "ample_factor": AMPLE_FACTOR}


def definition_hash() -> str:
    return hashlib.sha256(json.dumps(definition(), sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:16]
