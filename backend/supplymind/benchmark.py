"""Resilience benchmark network and experiment definitions (PC-09). Pure data and arithmetic: no engine imports, no randomness.

The definition is VERSIONED (`BENCHMARK_VERSION`, `definition_hash()`): any change to a parameter, an experiment, a seed or the sizing rules must
bump the version, because results are only interpretable against the exact definition that produced them (docs/BENCHMARK_NETWORK.md).

Every number is either an input stated in `ASSUMPTIONS` or derived from those inputs by the sizing rules below; none was tuned against an engine's
output. The values are PLAUSIBLE FOR THE MODEL, NOT CALIBRATED TO ANY REAL SUPPLY CHAIN.

Sizing rules
  demand      each retailer's `demand_mean` (units/day, Poisson) is an input; flows upstream are the sums of the retailers each node serves.
  stock       for a node with downstream flow mu, inbound lead time L and review period R = 3 days:
                  s = ceil(mu (L + 1) + z sqrt(mu (L + 1)))          z = 1.65 (about 95 % cycle service)
                  S = s + ceil(mu R)
              initial inventory = round((s + S) / 2), storage capacity = round up to 100 of 1.5 S (retailers: 3 S).
              i.e. each node holds lead-time demand plus a standard safety stock, as a textbook (s, S) policy would; NOT enough to ride out a long outage.
  production  manufacturer capacity = 1.15 x total demand (main factory) and 0.30 x total demand (contract factory).
  supply      primary supplier capacity = 1.3 x total demand; alternative suppliers are qualified for a minor volume share (25 % and 15 % of demand).
"""
from __future__ import annotations

import hashlib
import json
import math
from typing import Any

BENCHMARK_VERSION = "1.0.0"
BENCHMARK_ID = "resilience_benchmark"
HORIZON = 120
DISRUPTION_START = 30                 # days 0-29 are warm-up/steady state; the disruption window is 20 days unless stated
SEEDS = [1000 + i for i in range(30)]  # explicit, distinct, reproducible
Z = 1.65
REVIEW_DAYS = 3

ASSUMPTIONS = {
    "demand_mean": {"R1": 55, "R2": 40, "R3": 25, "R4": 35, "R5": 30, "R6": 15},      # units/day; total 200
    "retailer_lead": {"R1": 1, "R2": 1, "R3": 2, "R4": 1, "R5": 2, "R6": 1},          # days on the distributor -> retailer lane
    "distributor_serves": {"D1": ["R1", "R2", "R3"], "D2": ["R4", "R5", "R6"]},
    "warehouse_lead": 2, "factory_to_warehouse": {"M1": 2, "M2": 4},
    "inbound_lead": {"M1": 4, "M2": 9},                                              # lead of the PRIMARY inbound lane of each factory
    "capacity_factors": {"S1": 1.3, "S2": 0.25, "S3": 0.15, "M1": 1.15, "M2": 0.30},
    "contract_share": 0.15,                                                           # share of demand the contract factory normally carries (stock sizing only)
    "price": 30.0, "stockout_penalty": 10.0,
    "supplier": {"S1": dict(reliability=0.97, unit_cost=10.0), "S2": dict(reliability=0.94, unit_cost=12.5), "S3": dict(reliability=0.92, unit_cost=11.0)},
}
A = ASSUMPTIONS
TOTAL_DEMAND = sum(A["demand_mean"].values())


def stock_levels(mu: float, lead: int) -> tuple[int, int]:
    """(s, S) of the sizing rule."""
    cover = mu * (lead + 1)
    s = math.ceil(cover + Z * math.sqrt(cover))
    return s, s + math.ceil(mu * REVIEW_DAYS)


def _node(key, name, typ, mu=None, lead=None, capacity=None, storage_factor=1.5, **extra) -> dict[str, Any]:
    d: dict[str, Any] = dict(key=key, name=name, type=typ)
    if capacity is not None:
        d["capacity"] = int(round(capacity))
    if mu is not None:
        s, S = stock_levels(mu, lead)
        d.update(reorder_point=s, order_up_to=S, initial_inventory=int(round((s + S) / 2)), storage_capacity=int(math.ceil(storage_factor * S / 100.0) * 100))
    d.update(extra)
    return d


def benchmark_network() -> dict[str, Any]:
    dm = A["demand_mean"]
    nodes = [
        _node("S1", "Primary Supplier", "supplier", capacity=A["capacity_factors"]["S1"] * TOTAL_DEMAND, advertised_reliability=A["supplier"]["S1"]["reliability"], **A["supplier"]["S1"]),
        _node("S2", "Regional Alternative Supplier", "supplier", capacity=A["capacity_factors"]["S2"] * TOTAL_DEMAND, advertised_reliability=A["supplier"]["S2"]["reliability"], **A["supplier"]["S2"]),
        _node("S3", "Overseas Alternative Supplier", "supplier", capacity=A["capacity_factors"]["S3"] * TOTAL_DEMAND, advertised_reliability=A["supplier"]["S3"]["reliability"], **A["supplier"]["S3"]),
        _node("M1", "Main Factory", "manufacturer", mu=TOTAL_DEMAND, lead=A["inbound_lead"]["M1"], capacity=A["capacity_factors"]["M1"] * TOTAL_DEMAND, holding_cost=0.2),
        _node("M2", "Contract Factory", "manufacturer", mu=A["contract_share"] * TOTAL_DEMAND, lead=A["inbound_lead"]["M2"],
              capacity=A["capacity_factors"]["M2"] * TOTAL_DEMAND, holding_cost=0.2),
        _node("W1", "Central Warehouse", "warehouse", mu=TOTAL_DEMAND, lead=A["warehouse_lead"], capacity=1.5 * TOTAL_DEMAND, holding_cost=0.1),
    ]
    for dk, rs in A["distributor_serves"].items():
        mu = sum(dm[r] for r in rs)
        nodes.append(_node(dk, "North Distributor" if dk == "D1" else "South Distributor", "distributor", mu=mu, lead=2, capacity=1.5 * mu, holding_cost=0.15))
    for rk, mean in dm.items():
        s, S = stock_levels(mean, A["retailer_lead"][rk])
        nodes.append(dict(key=rk, name=f"Store {rk}", type="retailer", demand_mean=mean, reorder_point=s, order_up_to=S, initial_inventory=int(round((s + S) / 2)),
                          storage_capacity=int(math.ceil(3 * S / 100.0) * 100), holding_cost=0.3, unit_price=A["price"], stockout_penalty=A["stockout_penalty"]))
    lanes = [
        dict(source="S1", target="M1", lead_time=4, unit_cost=0.5, capacity=int(1.3 * TOTAL_DEMAND)),
        dict(source="S2", target="M1", lead_time=3, unit_cost=0.8, capacity=int(A["capacity_factors"]["S2"] * TOTAL_DEMAND)),      # fast but small and dearer
        dict(source="S3", target="M2", lead_time=9, unit_cost=1.2, capacity=int(A["capacity_factors"]["S3"] * TOTAL_DEMAND)),      # slow overseas lane
        dict(source="S1", target="M2", lead_time=5, unit_cost=0.6, capacity=int(0.30 * TOTAL_DEMAND)),
        dict(source="M1", target="W1", lead_time=A["factory_to_warehouse"]["M1"], unit_cost=0.4, capacity=int(1.15 * TOTAL_DEMAND)),
        dict(source="M2", target="W1", lead_time=A["factory_to_warehouse"]["M2"], unit_cost=0.9, capacity=int(A["capacity_factors"]["M2"] * TOTAL_DEMAND)),
        dict(source="W1", target="D1", lead_time=2, unit_cost=0.4, capacity=int(1.5 * sum(dm[r] for r in A["distributor_serves"]["D1"]))),
        dict(source="W1", target="D2", lead_time=2, unit_cost=0.4, capacity=int(1.5 * sum(dm[r] for r in A["distributor_serves"]["D2"]))),
    ]
    for dk, rs in A["distributor_serves"].items():
        for r in rs:
            lanes.append(dict(source=dk, target=r, lead_time=A["retailer_lead"][r], unit_cost=0.3, capacity=int(math.ceil(2.5 * dm[r]))))
    return {"name": f"Resilience benchmark v{BENCHMARK_VERSION}",
            "description": (f"PC-09 benchmark v{BENCHMARK_VERSION}: 3 suppliers (1 primary, 2 partial-volume alternatives), 2 factories (main + contract), 1 warehouse, "
                            "2 distributors, 6 retailers of different sizes. Sized by textbook (s,S) rules, not calibrated to real data; see docs/BENCHMARK_NETWORK.md."),
            "nodes": nodes, "lanes": lanes}


# ---- experiments --------------------------------------------------------------------------------------------------------------
def _d(type_, target, start, duration, magnitude, ramp=0) -> dict[str, Any]:
    return {"type": type_, "start": start, "duration": duration, "target": target, "magnitude": magnitude, "ramp": ramp}


OUTAGE_S1 = _d("supplier_outage", "S1", DISRUPTION_START, 20, 1.0)
DELAY_W1 = _d("transport_delay", "W1", DISRUPTION_START, 20, 4)                  # +4 days on every lane into or out of the warehouse hub
FACTORY_LOSS = _d("capacity_loss", "M1", DISRUPTION_START, 20, 0.5)               # main factory runs at 50 % for 20 days
ALT_S2_DOWN = _d("supplier_outage", "S2", 0, HORIZON, 1.0)                    # "the alternative is not available": down for the whole run
ALT_S3_DOWN = _d("supplier_outage", "S3", 0, HORIZON, 1.0)
SURGE = [_d("demand_spike", "R1", DISRUPTION_START, 15, 2.0), _d("demand_spike", "R2", DISRUPTION_START, 15, 2.0)]
COMBINED = [OUTAGE_S1, _d("transport_delay", "M1", DISRUPTION_START + 5, 20, 3)]

# `baseline`/`treatment` follow the PC-08 batch API: disruptions omitted = default (baseline: none; treatment: the scenario's); `policy` overrides.
EXPERIMENTS: list[dict[str, Any]] = [
    {"id": "A", "name": "Healthy operations", "mode": "monte_carlo", "disruptions": [], "baseline": None, "treatment": {},
     "expect": "Establishes normal service and its seed-to-seed variability; no effect is tested."},
    {"id": "B", "name": "Primary supplier outage (20 days)", "mode": "paired", "disruptions": [OUTAGE_S1], "baseline": {"disruptions": []}, "treatment": {},
     "expect": "If stock cover (lead-time demand + safety stock) is shorter than the outage, service falls; the paired difference measures it."},
    {"id": "C", "name": "Alternative supply available vs unavailable, under the same S1 outage", "mode": "paired", "disruptions": [OUTAGE_S1],
     "baseline": {"disruptions": [OUTAGE_S1, ALT_S2_DOWN, ALT_S3_DOWN]}, "treatment": {},
     "expect": "With S2 and S3 unavailable for the whole run (baseline) the chain has no alternative to S1; with them available (treatment) part of the lost service is "
               "recovered, limited by their capacity and lead time, at a higher purchase price."},
    {"id": "C2", "name": "Reaction to the failure: rerouting off vs on, same S1 outage", "mode": "paired", "disruptions": [OUTAGE_S1],
     "baseline": {"disruptions": [OUTAGE_S1], "policy": {"rerouting": False}}, "treatment": {"policy": {"rerouting": True}},
     "expect": "Isolates the buyers' reaction (cancel and re-source after detecting the failure) from the mere existence of alternatives."},
    {"id": "D1", "name": "Transport delay at the warehouse hub (+4 days, 20 days)", "mode": "paired", "disruptions": [DELAY_W1], "baseline": {"disruptions": []}, "treatment": {},
     "expect": "Longer pipeline: stock in transit rises, downstream stock is drawn down if cover is shorter than the added delay."},
    {"id": "D2", "name": "Main factory capacity loss (50 %, 20 days)", "mode": "paired", "disruptions": [FACTORY_LOSS], "baseline": {"disruptions": []}, "treatment": {},
     "expect": "A binding production constraint: output below demand until the loss ends and the backlog is rebuilt."},
    {"id": "E", "name": "Demand surge at R1 and R2 (x2, 15 days)", "mode": "paired", "disruptions": SURGE, "baseline": {"disruptions": []}, "treatment": {},
     "expect": "Higher sales and revenue, depleted retailer stock, larger upstream orders; service may fall at the two surged stores."},
    {"id": "F", "name": "Combined: primary outage + transport delay at the factory", "mode": "paired", "disruptions": COMBINED, "baseline": {"disruptions": []}, "treatment": {},
     "expect": "Compounding: the outage reduces supply while delays slow the replacement supply, so the combined loss exceeds the loss from the outage alone (B)."},
]
SWEEP_OUTAGE_DAYS = [5, 10, 20, 40]                                                # dose-response of Experiment B


def definition() -> dict[str, Any]:
    net = benchmark_network()
    return {"id": BENCHMARK_ID, "version": BENCHMARK_VERSION, "horizon": HORIZON, "seeds": SEEDS, "assumptions": ASSUMPTIONS, "network": {"nodes": net["nodes"], "lanes": net["lanes"]},
            "experiments": EXPERIMENTS, "sweep_outage_days": SWEEP_OUTAGE_DAYS, "engines": {"agent": {"engine": "agent"}, "legacy": {"engine": "legacy"}}}


def definition_hash() -> str:
    """Fingerprint of the complete definition (network, experiments, seeds, horizon, assumptions). Cite it next to any result."""
    return hashlib.sha256(json.dumps(definition(), sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:16]
