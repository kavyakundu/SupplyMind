"""Multi-supplier benchmark, version 1.2 (PC-50). Pure data and arithmetic: no engine imports, no randomness.

Successor of `benchmark_ms11` (v1.1.0, untouched, with its results). v1.1.0 showed a fill-rate ceiling: diversified / risk-aware / role-objective sourcing reached
100 % service in most constrained experiments, so those policies could not be told apart. v1.2 keeps the topology, the plants/warehouses/distributors/retailers, the
supplier prices, reliabilities (incl. S4's trust gap), lead times, lane costs, the eight policies and the three advertised-trust arms of v1.1.0, and changes only
what limits service (each change tuned on DEVELOPMENT seeds 7000-7029; see docs/MULTI_SUPPLIER_BENCHMARK_V1_2.md for the draft history):
  1. supplier capacity 110/100/60/130 -> 70/60/40/80 per day (400 -> 250 = 2.0x -> 1.25x demand; no supplier above 40 % of demand): after any single supplier loss
     the remaining nominal capacity is below demand;
  2. leaner inventory buffers in the base network (z 1.65 -> 0.5, review days 3 -> 2); the control experiment I keeps the generous PC-09 / v1.1.0 rule and ample capacity;
  3. harsher, longer disruptions (60-day single outages, 50 % squeeze for 40 days, 40-day knife-edge, overlapping/correlated failures, wider demand surge).
Not used (not supported by the engines or not needed): stochastic demand beyond Poisson, longer lead-time variants.

Versioned (`MS_VERSION`, `definition_hash()`): any change requires a new version and fresh validation seeds; superseded versions and results are kept.
NOT calibrated to any real supply chain.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
from typing import Any

from . import benchmark_ms11 as P          # the frozen predecessor: suppliers, factories, demand, policies are reused unchanged

MS_VERSION = "1.2.0"
MS_ID = "multi_supplier_benchmark_v1_2"
HORIZON = 120
START = 30
DEVELOPMENT_SEEDS = [7000 + i for i in range(30)]
VALIDATION_SEEDS = [8000 + i for i in range(30)]          # fresh: disjoint from PC-09 (1000s), PC-10 (2000s), PC-43 (3000s, 4000s), PC-48 (5000s, 6000s)

DEMAND = dict(P.DEMAND)
TOTAL = P.TOTAL
SUPPLIERS = copy.deepcopy(P.SUPPLIERS)
CAPACITY12 = {"S1": 70, "S2": 60, "S3": 40, "S4": 80}       # v1.1.0: 110/100/60/130 (2.0x demand); v1.2: 250/day = 1.25x demand, no supplier above 40 % of demand
for _k, _c in CAPACITY12.items():
    SUPPLIERS[_k]["capacity"] = _c
FACTORIES = copy.deepcopy(P.FACTORIES)
WAREHOUSES = list(P.WAREHOUSES)
DISTRIBUTORS = list(P.DISTRIBUTORS)
RETAILER_HOME = dict(P.RETAILER_HOME)
PRICE, PENALTY = P.PRICE, P.PENALTY
AMPLE_FACTOR = 3.2                  # control: S1 alone (224/day) can carry the chain; 4.0x demand in total

# ---- the one structural change: a leaner stock rule --------------------------------------------------------------------------------------
Z12 = 0.5                  # safety factor (PC-09 / v1.1.0: 1.65)
REVIEW12 = 2               # days of demand between the reorder point and the order-up-to level (PC-09 / v1.1.0: 3)


Z_CONTROL, REVIEW_CONTROL = 1.65, 3      # the control experiment I uses the generous PC-09 / v1.1.0 rule (the v1.1.0 control conditions)


def stock_levels(mu: float, lead: int, z: float | None = None, review: int | None = None) -> tuple[int, int]:
    cover = mu * (lead + 1)
    s = math.ceil(cover + (Z12 if z is None else z) * math.sqrt(cover))
    return s, s + math.ceil(mu * (REVIEW12 if review is None else review))


def _stock(mu: float, lead: int, factor: float = 1.5, generous: bool = False) -> dict[str, int]:
    s, S = stock_levels(mu, lead, *((Z_CONTROL, REVIEW_CONTROL) if generous else (None, None)))
    return dict(reorder_point=s, order_up_to=S, initial_inventory=int(round((s + S) / 2)), storage_capacity=int(math.ceil(factor * S / 100.0) * 100))


def network(variant: str | None = None) -> dict[str, Any]:
    """`variant`: None (base, lean buffers); 'generous_control' (every supplier capacity x3.2 AND the generous PC-09 / v1.1.0 stock rule: the conditions of the v1.1.0
    control, where concentration is harmless and slack is plentiful, so diversification is mostly cost)."""
    sup = {k: dict(v) for k, v in SUPPLIERS.items()}
    gen = variant == "generous_control"
    if gen:
        for v in sup.values():
            v["capacity"] = int(round(v["capacity"] * AMPLE_FACTOR))
    elif variant is not None:
        raise ValueError(f"unknown variant {variant!r}")
    nodes: list[dict[str, Any]] = []
    for k, v in sup.items():
        nodes.append(dict(key=k, name=v["name"], type="supplier", capacity=v["capacity"], reliability=v["reliability"], advertised_reliability=v["advertised"], unit_cost=v["price"]))
    mean_lead = math.ceil(sum(v["lead"] for v in sup.values()) / len(sup))
    for k, f in FACTORIES.items():
        nodes.append(dict(key=k, name=f["name"], type="manufacturer", capacity=f["capacity"], holding_cost=0.2, **_stock(TOTAL / len(FACTORIES), mean_lead + f["extra_in"], generous=gen)))
    for k in WAREHOUSES:
        nodes.append(dict(key=k, name=f"Warehouse {k[-1]}", type="warehouse", capacity=TOTAL, holding_cost=0.1, **_stock(TOTAL / len(WAREHOUSES), 3, generous=gen)))
    for k in DISTRIBUTORS:
        nodes.append(dict(key=k, name=f"Distributor {k[-1]}", type="distributor", capacity=TOTAL, holding_cost=0.15, **_stock(TOTAL / len(DISTRIBUTORS), 2, generous=gen)))
    for k, mean in DEMAND.items():
        nodes.append(dict(key=k, name=f"Store {k}", type="retailer", demand_mean=mean, holding_cost=0.3, unit_price=PRICE, stockout_penalty=PENALTY, **_stock(mean, 2, 3.0, generous=gen)))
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
            "description": (f"PC-50 multi-supplier benchmark v{MS_VERSION}: the v1.1.0 supplier tier (capacity 2.0x demand, cheapest supplier least reliable and over-claiming) with LEAN "
                            "inventory buffers so that service can fall short for any policy; 2 sister plants, 2 warehouses, 2 distributors, 6 retailers. NOT calibrated to real data; see docs/MULTI_SUPPLIER_BENCHMARK_V1_2.md."),
            "nodes": nodes, "lanes": lanes}


def landed_cost(s: str) -> float:
    return SUPPLIERS[s]["price"] + SUPPLIERS[s]["lane"]


POLICIES: dict[str, dict[str, Any]] = copy.deepcopy(P.POLICIES)
POLICY_ORDER = list(P.POLICY_ORDER)
EXTRA_POLICIES: dict[str, dict[str, Any]] = copy.deepcopy(P.EXTRA_POLICIES)
PHASE_EXPERIMENTS = ("B", "F")
PREFERRED = "S1"


def _d(type_, target, start, duration, magnitude, ramp=0) -> dict[str, Any]:
    return {"type": type_, "start": start, "duration": duration, "target": target, "magnitude": magnitude, "ramp": ramp}


def _experiments() -> list[dict[str, Any]]:
    out = lambda s, start=START, dur=20: _d("supplier_outage", s, start, dur, 1.0)
    return [
        {"id": "A", "name": "Healthy operations (trust gap present)", "disruptions": [], "network": None, "extra": [],
         "expect": "No disruption. Lean buffers: rejections and slow lanes translate into lost sales for any policy that over-orders from a capacity-limited supplier."},
        {"id": "B", "name": "The preferred supplier fails (S1 Value, 60 d)", "disruptions": [out(PREFERRED, START, 60)], "network": None, "extra": [],
         "expect": "S1 (70/day) is a large, fairly reliable source; 180/day nominal remain for 60 days against demand 200."},
        {"id": "C", "name": "The cheapest supplier fails (S4 Bulk, 60 d)", "disruptions": [out("S4", START, 60)], "network": None, "extra": [],
         "expect": "Cost-focused buyers lose their main source; 170/day nominal remain for 60 days."},
        {"id": "D", "name": "Capacity squeeze: every supplier at 50 % for 40 d", "disruptions": [_d("capacity_loss", s, START, 40, 0.5) for s in SUPPLIERS], "network": None, "extra": [],
         "expect": "125/day (35/30/20/40) for 40 days against demand 200: a 37 % deficit."},
        {"id": "E", "name": "Overlapping (correlated) failures: S1 days 30-55, S4 days 45-70, S3 days 62-77", "disruptions": [out("S1", START, 25), out("S4", START + 15, 25), out("S3", START + 32, 15)], "network": None, "extra": [],
         "expect": "Two suppliers are down together on days 45-55 (100/day nominal remain) and again on days 62-70 (S1 back; S4 and S3 down: 130/day)."},
        {"id": "F", "name": "Knife-edge failure and recovery (S1 and S4 fail 40 d, then recover)", "disruptions": [out("S1", START, 40), out("S4", START, 40)], "network": None, "extra": [],
         "expect": "Only S2 and S3 remain: 100/day = 50 % of demand for 40 days; recovery observed over the last 50 days."},
        {"id": "G", "name": "Trust gap: observed beliefs vs advertised claims (healthy, with supplementary advertised-trust arms)", "disruptions": [], "network": None,
         "extra": ["shared_advertised", "diversified_advertised", "cost_advertised"],
         "expect": "S4 claims 0.97 and delivers 0.88."},
        {"id": "H", "name": "Preferred supplier fails and demand surges (S1 out 30 d; R1, R2, R3 x2 for 20 d)", "disruptions": [out(PREFERRED, START, 30)] + [_d("demand_spike", r, START, 20, 2.0) for r in ("R1", "R2", "R3")],
         "network": None, "extra": [], "expect": "Capacity and allocation stressed together."},
        {"id": "I", "name": "Control: v1.1.0 control conditions (supplier capacity x3.2, generous PC-09 buffers), healthy", "disruptions": [], "network": "generous_control", "extra": [],
         "expect": "Concentration is harmless here (S1 alone can carry the chain) and buffers are generous: diversification should show up mostly as cost."},
    ]


EXPERIMENTS = _experiments()


def definition() -> dict[str, Any]:
    return {"id": MS_ID, "version": MS_VERSION, "horizon": HORIZON, "start": START, "development_seeds": DEVELOPMENT_SEEDS, "validation_seeds": VALIDATION_SEEDS,
            "suppliers": SUPPLIERS, "factories": FACTORIES, "demand": DEMAND, "stock_rule": {"z": Z12, "review_days": REVIEW12},
            "network": network(), "variants": {"generous_control": network("generous_control")}, "control_stock_rule": {"z": Z_CONTROL, "review_days": REVIEW_CONTROL},
            "policies": POLICIES, "extra_policies": EXTRA_POLICIES, "experiments": EXPERIMENTS, "preferred": PREFERRED, "ample_factor": AMPLE_FACTOR}


def definition_hash() -> str:
    return hashlib.sha256(json.dumps(definition(), sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:16]
