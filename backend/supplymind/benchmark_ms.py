"""Multi-supplier benchmark, version 2 of the benchmark family (PC-43). Pure data and arithmetic: no engine imports, no randomness.

It is a SEPARATE network from the PC-09 resilience benchmark (`supplymind.benchmark`, untouched) and exists to give buyers several genuinely comparable
supplier options, so that single-source, primary/backup and diversified sourcing make different decisions that can be compared on matched seeds.

Versioned (`MS_VERSION`, `definition_hash()`): any change to a parameter, experiment, policy or seed requires a new version and fresh validation seeds;
superseded versions and their results are kept. NOT calibrated to any real supply chain; every number is an input stated here or follows from the
sizing rules (same stock rule as PC-09: s = ceil(mu (L+1) + 1.65 sqrt(mu (L+1))), S = s + 3 mu, start at (s+S)/2, storage 1.5 S, retailers 3 S).

The four suppliers are Pareto-incomparable on purpose (each beats every other on at least one attribute and loses on another) with overlapping ranges:
  S1 "Value"    mid price, mid reliability, mid lead, mid capacity (the balanced middle: best at nothing, worst at nothing)
  S2 "Steady"   most reliable, but slower and dearer than S1/S4
  S3 "Express"  fastest, but dear and with little capacity
  S4 "Bulk"     cheapest and largest, but least reliable and slowest
"""
from __future__ import annotations

import hashlib
import json
import math
from typing import Any

from .benchmark import stock_levels

MS_VERSION = "1.0.0"
MS_ID = "multi_supplier_benchmark"
HORIZON = 120
START = 30
DEVELOPMENT_SEEDS = [3000 + i for i in range(30)]
VALIDATION_SEEDS = [4000 + i for i in range(30)]          # fresh: disjoint from PC-09 (1000-1029) and PC-10 development (2000-2029) seeds

DEMAND = {"R1": 45, "R2": 40, "R3": 35, "R4": 30, "R5": 30, "R6": 20}          # units/day (Poisson means), total 200
TOTAL = sum(DEMAND.values())
SUPPLIERS = {                                                                    # catalogue = truth (advertised == actual: no trust gap; that is PC-12)
    "S1": dict(name="Value Supplier", price=10.0, reliability=0.95, lead=4, lane=0.5, capacity=200),
    "S2": dict(name="Steady Supplier", price=10.8, reliability=0.99, lead=6, lane=0.5, capacity=200),
    "S3": dict(name="Express Supplier", price=11.5, reliability=0.97, lead=2, lane=0.9, capacity=100),
    "S4": dict(name="Bulk Supplier", price=9.6, reliability=0.93, lead=7, lane=0.4, capacity=240),
}
FACTORIES = {"M1": dict(name="Plant North", capacity=220, to_w=2, cost=0.4, extra_in=0),
             "M2": dict(name="Plant Central", capacity=220, to_w=3, cost=0.5, extra_in=1)}      # sister plants, each able to carry the whole flow (1.1 x demand); M2 is one day further from every supplier
WAREHOUSES = ["W1", "W2"]
DISTRIBUTORS = ["D1", "D2"]
RETAILER_HOME = {"R1": "D1", "R2": "D1", "R3": "D1", "R4": "D2", "R5": "D2", "R6": "D2"}      # lead 1 from the home distributor, 2 from the other
PRICE, PENALTY = 30.0, 10.0
Z, REVIEW = 1.65, 3


def _stock(mu: float, lead: int, factor: float = 1.5) -> dict[str, int]:
    s, S = stock_levels(mu, lead)
    return dict(reorder_point=s, order_up_to=S, initial_inventory=int(round((s + S) / 2)), storage_capacity=int(math.ceil(factor * S / 100.0) * 100))


def network(variant: str | None = None) -> dict[str, Any]:
    """The network; `variant` (experiment G only): 'express_premium' (S3 price +30 %) or 'long_leads' (every supplier lead +3 days). None = the base network."""
    sup = {k: dict(v) for k, v in SUPPLIERS.items()}
    if variant == "express_premium":
        sup["S3"]["price"] = round(sup["S3"]["price"] * 1.3, 2)
    elif variant == "long_leads":
        for v in sup.values():
            v["lead"] += 3
    elif variant is not None:
        raise ValueError(f"unknown variant {variant!r}")
    nodes: list[dict[str, Any]] = []
    for k, v in sup.items():
        nodes.append(dict(key=k, name=v["name"], type="supplier", capacity=v["capacity"], reliability=v["reliability"], advertised_reliability=v["reliability"], unit_cost=v["price"]))
    mean_lead = math.ceil(sum(v["lead"] for v in sup.values()) / len(sup))
    for k, f in FACTORIES.items():
        nodes.append(dict(key=k, name=f["name"], type="manufacturer", capacity=f["capacity"], holding_cost=0.2, **_stock(TOTAL / len(FACTORIES), mean_lead + f["extra_in"])))
    for k in WAREHOUSES:
        nodes.append(dict(key=k, name=f"Warehouse {k[-1]}", type="warehouse", capacity=TOTAL, holding_cost=0.1, **_stock(TOTAL / len(WAREHOUSES), 3)))
    for k in DISTRIBUTORS:
        nodes.append(dict(key=k, name=f"Distributor {k[-1]}", type="distributor", capacity=TOTAL, holding_cost=0.15, **_stock(TOTAL / len(DISTRIBUTORS), 2)))
    for k, mean in DEMAND.items():
        st = _stock(mean, 2, 3.0)
        nodes.append(dict(key=k, name=f"Store {k}", type="retailer", demand_mean=mean, holding_cost=0.3, unit_price=PRICE, stockout_penalty=PENALTY, **st))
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
            "description": (f"PC-43 multi-supplier benchmark v{MS_VERSION}: 4 comparable suppliers (value / steady / express / bulk) feeding 2 sister plants, 2 warehouses, 2 distributors, "
                            "6 retailers of different sizes, every buyer with several sourcing paths. Sized by textbook (s,S) rules, NOT calibrated to real data; see docs/MULTI_SUPPLIER_BENCHMARK.md."),
            "nodes": nodes, "lanes": lanes}


def landed_cost(s: str) -> float:
    return SUPPLIERS[s]["price"] + SUPPLIERS[s]["lane"]


# ---- policies (agent-engine PC-10 policy keys; no new algorithm) ---------------------------------------------------------------
POLICIES: dict[str, dict[str, Any]] = {
    "shared": {},                                                                         # the pre-PC-10 rule: shared weights, best supplier takes the order, overflow to the second
    "single": {"sourcing": "single"},                                                     # shared weights, one supplier, no backup
    "primary_backup": {"sourcing": "primary_backup", "selection_profile": "risk_aware"},  # primary + overflow, but with the risk-aware score (shared weights + primary/backup is identical to `shared`)
    "diversified": {"sourcing": "diversified"},                                           # shared weights, split over up to 3 suppliers
    "cost": {"selection_profile": "cost"},
    "reliability": {"selection_profile": "reliability"},
    "risk_aware": {"selection_profile": "risk_aware", "sourcing": "diversified"},
    "role": {"decision_policy": "role"},
}
POLICY_ORDER = ["single", "primary_backup", "diversified", "cost", "reliability", "risk_aware", "role"]


def _d(type_, target, start, duration, magnitude, ramp=0) -> dict[str, Any]:
    return {"type": type_, "start": start, "duration": duration, "target": target, "magnitude": magnitude, "ramp": ramp}


PREFERRED = "S1"        # FROZEN before validation from the development healthy runs: the supplier the shared rule orders most from (about 75 % of units, see docs/MULTI_SUPPLIER_BENCHMARK.md)


def _experiments() -> list[dict[str, Any]]:
    out = lambda s, start=START, dur=20: _d("supplier_outage", s, start, dur, 1.0)
    return [
        {"id": "A", "name": "Healthy operations", "disruptions": [], "network": None,
         "expect": "No disruption: policies should serve (almost) all demand and differ in cost, concentration and switching."},
        {"id": "B", "name": "A used, non-preferred supplier fails (S3 Express, 20 d), alternatives remain", "disruptions": [out("S3")], "network": None,
         "expect": "The shared rule orders ~24 % from S3; three suppliers remain with ample capacity: the loss should be small."},
        {"id": "C", "name": "The preferred supplier fails (S1 Value, 20 d)", "disruptions": [out(PREFERRED)], "network": None,
         "expect": "The supplier the shared rule relies on (~75 %) is lost; policies that already spread orders may lose less, at a cost in healthy operation."},
        {"id": "D", "name": "Limited capacity across all suppliers (35 % for 30 d)", "disruptions": [_d("capacity_loss", s, START, 30, 0.35) for s in SUPPLIERS], "network": None,
         "expect": "Every supplier ships 35 % of its capacity (70/70/35/84 per day, 259 in total against demand 200): no single supplier can carry the chain and the remaining capacity is tight; allocation matters."},
        {"id": "E", "name": "Sequential supplier failures (S1, then S3, then S4; 15 d each)", "disruptions": [out("S1", START, 15), out("S3", START + 15, 15), out("S4", START + 30, 15)], "network": None,
         "expect": "A different supplier is lost every 15 days: buyers keep re-sourcing; detection, switching and the remaining capacity matter."},
        {"id": "F", "name": "Two suppliers fail for 30 days and then recover (S1 and S3)", "disruptions": [out("S1", START, 30), out("S3", START, 30)], "network": None,
         "expect": "Only S2 and S4 remain until day 60 (slow suppliers); the return of S1 and S3 is observable in order shares."},
        {"id": "G1", "name": "Preferred supplier fails; express supplier 30 % dearer", "disruptions": [out(PREFERRED)], "network": "express_premium",
         "expect": "Cost/lead-time trade-off: fast supply costs more, so policies that use S3 pay more for speed."},
        {"id": "G2", "name": "Preferred supplier fails; every supplier lead time +3 days", "disruptions": [out(PREFERRED)], "network": "long_leads",
         "expect": "Longer pipelines with buffers sized for the base network: re-sourcing is slower and stock is thinner relative to lead time."},
        {"id": "H", "name": "Preferred supplier fails and demand surges (R1, R2 x2 for 15 d)", "disruptions": [out(PREFERRED)] + [_d("demand_spike", r, START, 15, 2.0) for r in ("R1", "R2")], "network": None,
         "expect": "A surge of 42 % of demand while the main supplier is down: capacity and allocation are stressed at the same time."},
    ]


EXPERIMENTS = _experiments()


def definition() -> dict[str, Any]:
    return {"id": MS_ID, "version": MS_VERSION, "horizon": HORIZON, "start": START, "development_seeds": DEVELOPMENT_SEEDS, "validation_seeds": VALIDATION_SEEDS,
            "suppliers": SUPPLIERS, "factories": FACTORIES, "demand": DEMAND, "network": network(), "variants": {v: network(v) for v in ("express_premium", "long_leads")},
            "policies": POLICIES, "experiments": EXPERIMENTS, "preferred": PREFERRED}


def definition_hash() -> str:
    return hashlib.sha256(json.dumps(definition(), sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:16]
