"""Deterministic, seeded multi-agent supply chain simulation.

Each node is an agent holding its own state and applying explainable rules.
Daily order of operations:
  disruptions -> receive -> demand -> produce -> reroute -> decide -> fulfil -> account
"""
from __future__ import annotations

import math
import random
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

from .accounting import bom_basis, build_accounting
from .metrics import METRICS_VERSION, compute_bullwhip, compute_resilience
from .recovery import report as recovery_report
from .production import plan_production
from math import ceil as _ceil
from .production import as_ratio as Fraction_
from .stats import poisson_ppf
from .models import TIER, Disruption, LaneSpec, NodeSpec, validate_disruptions, validate_network

W_RELIABILITY, W_LEAD, W_COST = 0.5, 0.25, 0.25


@dataclass
class Event:
    day: int
    type: str
    node: str
    target: str | None = None
    qty: float = 0
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"day": self.day, "type": self.type, "node": self.node,
                "target": self.target, "qty": self.qty, "reason": self.reason}


@dataclass
class Order:
    buyer: str
    qty: int
    placed: int
    due: int = 0          # promised arrival day (queue position + capacity + lead time) set at placement


@dataclass
class Shipment:
    seller: str
    buyer: str
    qty: int
    arrival: int


@dataclass
class AgentState:
    spec: NodeSpec
    inv: int = 0
    raw: int = 0                      # manufacturer raw materials
    on_order: int = 0                 # units ordered upstream, not yet received
    queue: list[Order] = field(default_factory=list)   # unfilled orders from downstream
    last_source: str | None = None
    produced_total: int = 0           # manufacturer: finished units made so far
    raw_used_total: int = 0           # manufacturer: raw units consumed so far (== ceil(bom x produced_total), see production.py)

    @property
    def backlog(self) -> int:
        return sum(o.qty for o in self.queue)


class Simulation:
    def __init__(self, nodes: list[NodeSpec], lanes: list[LaneSpec], horizon: int = 90,
                 seed: int = 0, disruptions: list[Disruption] | None = None,
                 policy: dict[str, Any] | None = None, check_invariants: bool = False):
        errs = validate_network(nodes, lanes) + validate_disruptions(nodes, disruptions or [])
        if errs:
            raise ValueError("; ".join(errs))
        self.horizon = horizon
        self.seed = seed
        self.check_invariants_each_day = check_invariants
        self.disruptions = disruptions or []
        self.policy = {"rerouting": True, **(policy or {})}
        self.agents: dict[str, AgentState] = {
            n.key: AgentState(n, inv=n.initial_inventory) for n in nodes
        }
        self.lanes = lanes
        self.inbound: dict[str, list[LaneSpec]] = defaultdict(list)
        for ln in lanes:
            self.inbound[ln.target].append(ln)
        self.lane_by_pair = {(ln.source, ln.target): ln for ln in lanes}
        # decision order: downstream first, then key; fulfil order: same
        self.order = sorted(self.agents, key=lambda k: (-TIER[self.agents[k].spec.type], k))
        self.events: list[Event] = []
        self.in_transit: dict[int, list[Shipment]] = defaultdict(list)
        self.timeseries: list[dict[str, Any]] = []
        self.costs = {"holding": 0.0, "transport": 0.0, "purchase": 0.0, "stockout": 0.0}
        self.tot_demand = self.tot_served = 0
        self.stockout_days = 0
        self.supplied = 0
        self.revenue = 0.0
        self.sup_stats: dict[str, dict[str, int]] = defaultdict(
            lambda: {"shipments": 0, "on_time": 0, "units": 0, "on_time_units": 0,
                     "cancelled_orders": 0, "cancelled_units": 0})
        self.initial_stock = sum(a.inv for a in self.agents.values() if a.spec.type != "supplier")
        self._lane_used: dict[tuple[str, str], int] = {}

    # ---- helpers -------------------------------------------------------
    def _emit(self, day, type_, node, target=None, qty=0, reason=""):
        self.events.append(Event(day, type_, node, target, qty, reason))

    def _u(self, *parts) -> float:
        """Order-independent uniform draw keyed by (seed, parts): reproducible and coupled across scenarios."""
        return random.Random(":".join(str(x) for x in (self.seed, *parts))).random()

    def _active(self, day):
        return [d for d in self.disruptions if d.active(day)]

    def _disabled(self, key, day) -> bool:
        if self.agents[key].spec.type != "supplier":
            return False
        return any(d.type == "supplier_outage" and d.target in (None, key) for d in self._active(day))

    def _capacity(self, key, day) -> int:
        cap = self.agents[key].spec.capacity
        for d in self._active(day):
            if d.type == "capacity_loss" and d.target in (key, None):
                cap = int(cap * d.magnitude)
        return cap

    def _delay(self, lane: LaneSpec, day) -> int:
        extra = 0
        for d in self._active(day):
            if d.type == "transport_delay" and d.target in (None, lane.target, lane.source):
                extra += int(d.magnitude)
        return extra

    def _demand_mult(self, key, day) -> float:
        m = 1.0
        for d in self._active(day):
            if d.type == "demand_spike" and d.target in (None, key):
                m *= d.magnitude
        return m

    # ---- daily phases --------------------------------------------------
    def _begin_day(self, day):
        for d in self.disruptions:
            if d.start == day:
                self._emit(day, "DISRUPTION_START", d.target or "network", None, d.magnitude,
                           f"{d.type} begins for {d.duration} days (magnitude {d.magnitude})")
            if d.start + d.duration == day:
                self._emit(day, "DISRUPTION_END", d.target or "network", None, 0, f"{d.type} ends")

    def _receive(self, day):
        for sh in self.in_transit.pop(day, []):
            a = self.agents[sh.buyer]
            if a.spec.type == "manufacturer":
                a.raw += sh.qty
            else:
                a.inv += sh.qty
            a.on_order -= sh.qty
            self._emit(day, "SHIPMENT_RECEIVED", sh.buyer, sh.seller, sh.qty, f"{sh.qty} units arrived from {sh.seller}")

    def _demand(self, day):
        self.day_demand = self.day_served = 0
        for key in self.order:
            a = self.agents[key]
            if a.spec.type != "retailer":
                continue
            mult = self._demand_mult(key, day)
            d = poisson_ppf(a.spec.demand_mean * mult, self._u("demand", key, day))
            served = min(d, a.inv)
            a.inv -= served
            lost = d - served
            self.day_demand += d
            self.day_served += served
            self.revenue += served * a.spec.unit_price    # accounting only; no effect on the simulation
            if lost > 0:
                self.stockout_days += 1
                self.costs["stockout"] += lost * a.spec.stockout_penalty
                self._emit(day, "STOCKOUT", key, None, lost,
                           f"demand {d} (x{mult:g}) exceeded stock {served}; {lost} sales lost")
        self.tot_demand += self.day_demand
        self.tot_served += self.day_served

    def _produce(self, day):
        for key in self.order:
            a = self.agents[key]
            if a.spec.type != "manufacturer":
                continue
            q, need = plan_production(a.raw, a.produced_total, a.raw_used_total, a.spec.bom_ratio, self._capacity(key, day))
            if q > 0:
                a.raw -= need
                a.inv += q
                a.produced_total += q
                a.raw_used_total += need
                self._emit(day, "PRODUCTION", key, None, q, f"converted raw material into {q} finished units")

    def _reroute(self, day):
        """Buyers cancel orders stuck at failed suppliers so they can re-source."""
        if not self.policy["rerouting"]:
            return
        for key, a in self.agents.items():
            if a.spec.type == "supplier" and self._disabled(key, day) and a.queue:
                for o in a.queue:
                    self.sup_stats[key]["cancelled_orders"] += 1
                    self.sup_stats[key]["cancelled_units"] += o.qty
                    self.agents[o.buyer].on_order -= o.qty
                    self._emit(day, "ORDER_CANCELLED", o.buyer, key, o.qty,
                               f"supplier {key} is down; cancelling order placed day {o.placed} to re-source")
                a.queue = []

    def _rank(self, key, day):
        cands = []
        for ln in self.inbound[key]:
            src = self.agents[ln.source]
            if self.policy["rerouting"] and self._disabled(ln.source, day):
                continue
            cands.append((ln, src))
        if not cands:
            return []
        lead_min = min(ln.lead_time for ln, _ in cands)
        cost_of = lambda ln, s: ln.unit_cost + s.spec.unit_cost
        cost_min = min(cost_of(ln, s) for ln, s in cands) or 1e-9
        ranked = []
        for ln, s in cands:
            c = cost_of(ln, s)
            score = (W_RELIABILITY * s.spec.reliability + W_LEAD * lead_min / ln.lead_time
                     + W_COST * (cost_min / c if c > 0 else 1.0))
            ranked.append((score, ln.source, ln))
        ranked.sort(key=lambda t: (-t[0], t[1]))
        return ranked

    def _decide(self, day):
        for key in self.order:
            a = self.agents[key]
            sp = a.spec
            if sp.type == "supplier":
                continue
            bom = sp.bom_ratio if sp.type == "manufacturer" else 1.0
            pos = a.inv + (a.raw + a.on_order) / bom - a.backlog
            if pos > sp.reorder_point:
                continue
            ranked = self._rank(key, day)
            if not ranked:
                self._emit(day, "ORDER_BLOCKED", key, None, 0, "reorder needed but no available upstream source")
                continue
            score, src, lane = ranked[0]
            qty = math.ceil((sp.order_up_to - pos) * bom)
            if qty <= 0:
                continue
            a.on_order += qty
            seller = self.agents[src]
            ahead = seller.backlog + qty   # units the seller must ship (FIFO) to complete this order
            due = day + max(0, math.ceil(ahead / max(1, seller.spec.capacity)) - 1) + lane.lead_time
            seller.queue.append(Order(key, qty, day, due))
            table = ", ".join(f"{s}={sc:.2f}" for sc, s, _ in ranked)
            self._emit(day, "ORDER_PLACED", key, src, qty,
                       f"inventory position {pos:.0f} <= s={sp.reorder_point}; order up to S={sp.order_up_to}; "
                       f"source scores [{table}] -> {src}")
            if a.last_source and a.last_source != src:
                self._emit(day, "SUPPLIER_SWITCH", key, src, 0,
                           f"switched sourcing from {a.last_source} to {src}")
            a.last_source = src

    def _fulfil(self, day):
        self._lane_used = {}
        for key in self.order:
            a = self.agents[key]
            if not a.queue:
                continue
            sp = a.spec
            if sp.type == "supplier" and self._disabled(key, day):
                continue
            cap_left = self._capacity(key, day)
            remaining: list[Order] = []
            for o in a.queue:
                lane = self.lane_by_pair[(key, o.buyer)]
                used = self._lane_used.get((key, o.buyer), 0)
                avail = 10**12 if sp.type == "supplier" else a.inv
                q = min(o.qty, cap_left, avail, lane.capacity - used)
                if q > 0:
                    base = lane.lead_time
                    extra = self._delay(lane, day)
                    late = 0
                    if sp.type == "supplier" and self._u("late", key, day, o.buyer) >= sp.reliability:
                        late = 2 + int(self._u("latedays", key, day, o.buyer) * 3)   # 2..4 days
                    arrival = day + base + extra + late
                    self.in_transit[arrival].append(Shipment(key, o.buyer, q, arrival))
                    cap_left -= q
                    self._lane_used[(key, o.buyer)] = used + q
                    o.qty -= q
                    if sp.type == "supplier":
                        self.supplied += q
                        self.costs["purchase"] += q * sp.unit_cost
                        st = self.sup_stats[key]
                        ok = arrival <= o.due
                        st["shipments"] += 1
                        st["on_time"] += int(ok)
                        st["units"] += q
                        st["on_time_units"] += q if ok else 0
                    else:
                        a.inv -= q
                    self.costs["transport"] += q * lane.unit_cost
                    why = f"shipped {q} of {q + o.qty} requested"
                    if extra:
                        why += f"; +{extra}d transport delay"
                    if late:
                        why += f"; +{late}d supplier lateness"
                    self._emit(day, "SHIPMENT_SENT", key, o.buyer, q, why + f"; arrives day {arrival}")
                if o.qty > 0:
                    remaining.append(o)
            a.queue = remaining

    def _account(self, day):
        inv_by = {}
        total_inv = 0
        for key, a in self.agents.items():
            if a.spec.type == "supplier":
                continue
            stock = a.inv + a.raw
            inv_by[key] = stock
            total_inv += stock
            self.costs["holding"] += stock * a.spec.holding_cost
        fill = self.day_served / self.day_demand if self.day_demand else 1.0
        self.timeseries.append({
            "day": day, "inventory": total_inv, "demand": self.day_demand, "served": self.day_served,
            "fill_rate": round(fill, 4),
            "backlog": sum(a.backlog for a in self.agents.values()),
            "in_transit": sum(s.qty for lst in self.in_transit.values() for s in lst),
            "disruptions": len(self._active(day)),
            "inventory_by_node": inv_by,
        })

    # ---- run & metrics -------------------------------------------------
    def step(self, day: int) -> None:
        self._begin_day(day)
        self._receive(day)
        self._demand(day)
        self._produce(day)
        self._reroute(day)
        self._decide(day)
        self._fulfil(day)
        self._account(day)
        if self.check_invariants_each_day:
            errs = self.invariant_errors()
            if errs:
                raise AssertionError(f"day {day}: " + "; ".join(errs))

    def invariant_errors(self) -> list[str]:
        """State checks: no negative stock, on_order == queued + in transit, unit conservation."""
        errs: list[str] = []
        pending: dict[str, int] = defaultdict(int)
        for a in self.agents.values():
            for o in a.queue:
                pending[o.buyer] += o.qty
        for lst in self.in_transit.values():
            for sh in lst:
                pending[sh.buyer] += sh.qty
        for k, a in self.agents.items():
            if a.inv < 0 or a.raw < 0 or a.on_order < 0:
                errs.append(f"{k}: negative state inv={a.inv} raw={a.raw} on_order={a.on_order}")
            if a.on_order != pending[k]:
                errs.append(f"{k}: on_order {a.on_order} != queued+in-transit {pending[k]}")
        for k, a in self.agents.items():
            if a.spec.type == "manufacturer" and a.raw_used_total != _ceil(Fraction_(a.spec.bom_ratio) * a.produced_total):
                errs.append(f"{k}: raw consumed {a.raw_used_total} != ceil(bom x produced {a.produced_total})")
        c = self._conservation()
        # units are conserved EXCEPT by manufacturing, which turns `bom` raw units into one finished unit: that difference is explicit
        if c["initial_stock"] + c["supplied"] != c["served"] + c["final_stock"] + c["in_transit"] + c["conversion_difference"]:
            errs.append(f"unit conservation violated: {c}")
        return errs

    def _conservation(self) -> dict[str, int]:
        return {"initial_stock": self.initial_stock, "supplied": self.supplied, "served": self.tot_served,
                "final_stock": sum(a.inv + a.raw for a in self.agents.values() if a.spec.type != "supplier"),
                "in_transit": sum(s.qty for lst in self.in_transit.values() for s in lst),
                **self._production_totals()}

    def _production_totals(self) -> dict[str, int]:
        raw = sum(a.raw_used_total for a in self.agents.values())
        fin = sum(a.produced_total for a in self.agents.values())
        return {"raw_consumed": raw, "finished_produced": fin, "conversion_difference": raw - fin}

    def run(self, progress=None) -> dict[str, Any]:
        """`progress(days_done, horizon)` (optional) is called after every simulated day; it may raise to abort the run."""
        for day in range(self.horizon):
            self.step(day)
            if progress is not None:
                progress(day + 1, self.horizon)
        return {"metrics": self._metrics(), "timeseries": self.timeseries,
                "events": [e.to_dict() for e in self.events]}

    def _resilience(self) -> dict[str, Any]:
        return compute_resilience(self.timeseries, self.horizon, self.disruptions)

    def _bullwhip(self) -> dict[str, Any]:
        tiers = ("retailer", "distributor", "warehouse", "manufacturer")
        series: dict[str, list[float]] = {t: [0.0] * self.horizon for t in tiers}
        for e in self.events:
            if e.type == "ORDER_PLACED":
                series[self.agents[e.node].spec.type][e.day] += e.qty if self.agents[e.node].spec.type in series else 0
        present = {t for t in tiers if any(a.spec.type == t for a in self.agents.values())}
        return compute_bullwhip([r["demand"] for r in self.timeseries], {t: v for t, v in series.items() if t in present},
                                self.disruptions, self.horizon)

    def _accounting(self) -> dict[str, Any]:
        non_sup = [a for a in self.agents.values() if a.spec.type != "supplier"]
        transit = {"raw": 0, "finished": 0}
        for lst in self.in_transit.values():
            for sh in lst:
                transit["raw" if self.agents[sh.seller].spec.type == "supplier" else "finished"] += sh.qty
        closing = {"raw": sum(a.raw for a in non_sup) + transit["raw"], "finished": sum(a.inv for a in non_sup) + transit["finished"]}
        mans = [a for a in self.agents.values() if a.spec.type == "manufacturer"]
        pt = self._production_totals()
        basis = bom_basis([a.spec.bom_ratio for a in mans], pt["finished_produced"], pt["raw_consumed"],
                          sum(1 for l in self.lanes if self.agents[l.source].spec.type == "supplier" and self.agents[l.target].spec.type != "manufacturer"))
        has_price = any(a.spec.unit_price > 0 for a in self.agents.values() if a.spec.type == "retailer")
        return build_accounting(
            revenue=self.revenue if has_price else None,
            revenue_reason=None if has_price else "no retailer has a unit_price: the legacy engine cannot value sales",
            purchase_value=self.costs["purchase"], purchase_units=self.supplied,
            opening={"raw": 0, "finished": self.initial_stock}, closing=closing,
            operating={"holding": self.costs["holding"], "transport": self.costs["transport"], "expedite": 0.0,
                       "stockout": self.costs["stockout"]},
            supplier_prices=[a.spec.unit_cost for a in self.agents.values() if a.spec.type == "supplier"],
            bom=basis["bom"], bom_exact=basis["exact"], bom_reasons=basis["reasons"],
            production={**pt, "effective_bom": None if basis["effective"] is None else round(basis["effective"], 6)},
            unsupported=["expedite shipping", "storage limits", "agent decisions (central rules)"])

    def _metrics(self) -> dict[str, Any]:
        costs = {k: round(v, 2) for k, v in self.costs.items()}
        costs["total"] = round(sum(self.costs.values()), 2)
        # purchases scale with units delivered, so a starved chain looks "cheaper"; operating cost excludes them
        costs["operating"] = round(self.costs["holding"] + self.costs["transport"] + self.costs["stockout"], 2)
        n = max(1, len(self.timeseries))
        acct = self._accounting()
        out = {
            "metrics_version": METRICS_VERSION,
            "fill_rate": round(self.tot_served / self.tot_demand, 4) if self.tot_demand else 1.0,
            "total_demand": self.tot_demand, "total_served": self.tot_served,
            "lost_sales": self.tot_demand - self.tot_served,
            "stockout_days": self.stockout_days,
            "avg_inventory": round(sum(t["inventory"] for t in self.timeseries) / n, 1),
            "costs": costs,
            "supplier_reliability": {
                k: {**v, "on_time_pct": round(v["on_time"] / v["shipments"], 4) if v["shipments"] else None,
                    "on_time_units_pct": round(v["on_time_units"] / v["units"], 4) if v["units"] else None}
                for k, v in sorted(self.sup_stats.items())},
            "resilience": (res := self._resilience()),
            "recovery": recovery_report(res, self.horizon),                      # PC-52: classification of PC-42's recovery per episode (no new measurement)
            "bullwhip": self._bullwhip(),
            "accounting": acct,
            "conservation": self._conservation(),
        }
        if acct["supported"]:                       # profit keys exist only when sales can be priced (never silently 0)
            out.update(revenue=acct["revenue"], gross_profit=acct["gross_profit"], operating_profit=acct["operating_profit"],
                       cash_profit=acct["cash_profit"])
        return out
