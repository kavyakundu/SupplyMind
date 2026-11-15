"""Agent engine: the world that hosts independent agents.

The world owns ground truth (disruptions, the message bus, accounting). Agents get a narrow `AgentEnv`
and can learn about anything else only through delivered messages. See docs/SIMULATION_ENGINE.md.
"""
from __future__ import annotations

import random
import statistics
from collections import Counter, defaultdict
from typing import Any, Callable, Sequence

from .agent_policy import (DECISION_POLICY_VERSIONS, EXTRA_BOUNDS, EXTRA_ENUMS, OVERRIDABLE, ROLES, SOURCING_MODES, effective_policy,
                           weights_errors)
from .agents import (POLICY_DEFAULTS, Agent, AgentEnv, Condition, Contract, Distributor, Logistics, Manufacturer,
                     Retailer, Supplier, Warehouse)
from .messages import Message, Shipment
from .accounting import bom_basis, build_accounting
from .production import as_ratio
from math import ceil
from .metrics import METRICS_VERSION, WARMUP_DAYS, compute_bullwhip, compute_resilience
from .intent import CONVENTIONS, IntentBook, KIND_FIELD, VERSION as INTENT_VERSION
from .recovery import report as recovery_report
from .models import TIER, Disruption, LaneSpec, NodeSpec, validate_disruptions, validate_network
from .simulation import Event

AGENT_CLASSES = {"supplier": Supplier, "manufacturer": Manufacturer, "warehouse": Warehouse,
                 "distributor": Distributor, "retailer": Retailer}
POLICY_ENUMS = {**EXTRA_ENUMS, "engine": ("agent", "legacy"), "replenishment": ("base_stock", "s_S"),
                "outage_signalling": ("explicit", "silent"), "learning": ("observed", "advertised"),
                "allocation": (None, "fifo", "fair_share", "needs_first")}
POLICY_BOUNDS = {"status_delay": (1, 60), "ack_delay": (1, 30), "order_delay": (1, 30), "ack_timeout": (1, 60),
                 "overdue_grace": (0, 60), "suspect_days": (1, 120), "forecast_window": (3, 60),
                 "smoothing_days": (1.0, 30.0), "max_backlog_days": (0.5, 60.0), "forget_rate": (0.0, 1.0),
                 "prior_reliability": (0.0, 1.0), "prior_weight": (0.0, 50.0), "retry_days": (1, 30), **EXTRA_BOUNDS}


LEARNED_LEAD_USES = ("both", "score", "sizing", "none")      # PC-12 Stage A: where a buyer may use its learned lead time (see AgentSimulation)

POLICY_EXTRA_KEYS = ("decision_policy", "selection_profile", "sourcing", "max_share", "max_suppliers", "max_cost_premium", "min_reliability", "spread",
                     "weights", "role_overrides", "agent_overrides")


def _override_errors(layer: Any, where: str, *, keys: set[str] | None = None) -> list[str]:
    errs: list[str] = []
    if not isinstance(layer, dict):
        return [f"{where} must be an object"]
    for name, o in layer.items():
        if keys is not None and name not in keys:
            errs.append(f"{where}: unknown {'agent' if where.endswith('agent_overrides') else 'role'} '{name}'")
            continue
        if not isinstance(o, dict):
            errs.append(f"{where}.{name} must be an object")
            continue
        for k, v in o.items():
            w = f"{where}.{name}.{k}"
            if k not in OVERRIDABLE:
                errs.append(f"{w}: not overridable per agent (allowed: {', '.join(OVERRIDABLE)})")
            elif k == "weights":
                errs += weights_errors(v, f"{where}.{name}")
            elif k in POLICY_ENUMS:
                if v not in POLICY_ENUMS[k]:
                    errs.append(f"{w} must be one of {[x for x in POLICY_ENUMS[k] if x is not None]}, got {v!r}")
            elif k in POLICY_BOUNDS:
                lo, hi = POLICY_BOUNDS[k]
                if isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= v <= hi:
                    errs.append(f"{w} must be a number between {lo} and {hi}, got {v!r}")
    return errs


def validate_policy(policy: dict[str, Any], node_keys: set[str] | None = None) -> list[str]:
    """Reject unknown keys and out-of-range / wrong-enum values (HTTP 422 upstream). `node_keys` (when known) also checks agent_overrides."""
    errs = []
    if (policy or {}).get("engine") == "legacy":                      # PC-10 policies are agent-engine features; silently ignoring them would mislead
        errs += [f"policy.{k} is not supported by the legacy engine (it has central rules, no individual objectives)"
                 for k in (policy or {}) if k in POLICY_EXTRA_KEYS and (policy or {})[k] not in (None, {}, "shared")]
    for k, v in (policy or {}).items():
        if k == "role_overrides":
            errs += _override_errors(v, "policy.role_overrides", keys=set(ROLES))
        elif k == "agent_overrides":
            errs += _override_errors(v, "policy.agent_overrides", keys=node_keys)
        elif k == "weights":
            errs += weights_errors(v, "policy")
        elif k in POLICY_ENUMS:
            if v not in POLICY_ENUMS[k]:
                errs.append(f"policy.{k} must be one of {[x for x in POLICY_ENUMS[k] if x is not None]}, got {v!r}")
        elif k in POLICY_BOUNDS:
            lo, hi = POLICY_BOUNDS[k]
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= v <= hi:
                errs.append(f"policy.{k} must be a number between {lo} and {hi}, got {v!r}")
        elif k in ("rerouting", "expedite"):
            if not isinstance(v, bool):
                errs.append(f"policy.{k} must be true or false")
        else:
            errs.append(f"unknown policy key '{k}'")
    return errs


class AgentSimulation:
    def __init__(self, nodes: list[NodeSpec], lanes: list[LaneSpec], horizon: int = 90, seed: int = 0,
                 disruptions: list[Disruption] | None = None, policy: dict[str, Any] | None = None,
                 check_invariants: bool = False, step_order: Callable[[list[str]], list[str]] | None = None,
                 intent_conventions: Sequence[str] | None = None, learned_lead: str = "both", learning_diagnostics: bool = False):
        if learned_lead not in LEARNED_LEAD_USES:
            raise ValueError(f"learned_lead must be one of {list(LEARNED_LEAD_USES)}, got {learned_lead!r}")
        errs = validate_network(nodes, lanes) + validate_disruptions(nodes, disruptions or [])
        errs += validate_policy({k: v for k, v in (policy or {}).items() if k in ("role_overrides", "agent_overrides", "weights", "decision_policy",
                                                                                   "selection_profile", "sourcing")}, {n.key for n in nodes})
        if errs:
            raise ValueError("; ".join(errs))
        self.horizon, self.seed = horizon, seed
        self.disruptions = disruptions or []
        self.policy = {**POLICY_DEFAULTS, **{k: v for k, v in (policy or {}).items() if k in POLICY_DEFAULTS}}
        self.check = check_invariants
        self.specs = {n.key: n for n in nodes}
        self.events: list[Event] = []
        self.bus: dict[int, list[Message]] = defaultdict(list)
        self.msg_counts: Counter = Counter()
        self._seq = 0
        self.timeseries: list[dict[str, Any]] = []
        self.costs = {"holding": 0.0, "purchase": 0.0, "stockout": 0.0}
        self.revenue = 0.0
        self.tot_demand = self.tot_served = self.stockout_days = 0

        # PC-49: world-level ledger of order flows per (seller, buyer): ordered -> received by the seller -> accepted | rejected | ignored -> shipped | cancelled |
        # still queued -> received by the buyer | still in transit. Counted where the units/messages actually pass (bus, hand-off, arrival), never from agent beliefs.
        self.flow: dict[tuple[str, str], Counter] = defaultdict(Counter)
        self._order_qty: dict[str, tuple[str, str, int]] = {}
        # PC-51: the same ledger events per day (requested at the order's send day, accepted / rejected at the answer's day, received at the delivery day), for
        # time-resolved concentration. Recording only: nothing reads it while the simulation runs.
        self._flow_day: dict[tuple[str, str], dict[str, list[int]]] = {}
        self.lanes = lanes
        lane_specs = {(l.source, l.target): l for l in lanes}
        self.logistics = Logistics({k: (l.lead_time, l.unit_cost, l.capacity) for k, l in lane_specs.items()},
                                   self.policy, self._env("LOGISTICS", logistics=True))
        self.agents: dict[str, Agent] = {}
        for n in nodes:
            suppliers = [Contract(l.source, l.lead_time, l.unit_cost, self.specs[l.source].unit_cost,
                                  self.specs[l.source].advertised_reliability)
                         for l in lanes if l.target == n.key]
            customers = [Contract(l.target, l.lead_time, l.unit_cost) for l in lanes if l.source == n.key]
            self.agents[n.key] = AGENT_CLASSES[n.type](n, effective_policy(self.policy, n.key, n.type), self._env(n.key), suppliers, customers)
        default_order = sorted(self.agents, key=lambda k: (-TIER[self.specs[k].type], k))
        self.step_order = step_order(list(default_order)) if step_order else default_order
        self.initial_stock = sum(a.inv for a in self.agents.values() if a.spec.type != "supplier")
        self.opening = {"raw": sum(getattr(a, "raw", 0) for a in self.agents.values() if a.spec.type != "supplier"),
                        "finished": self.initial_stock}
        self._prev_net_shipped: Counter = Counter()
        # PC-59: read-only attribution books under alternative conventions, fed by the same events as the production (reference) book. Off by default: no output and no
        # behaviour changes unless a study asks for them (`metrics.sourcing.intent_sensitivity` then appears).
        self.intent_conventions = tuple(dict.fromkeys(intent_conventions)) if intent_conventions else ()
        for c in self.intent_conventions:
            if c not in CONVENTIONS:
                raise ValueError(f"unknown attribution convention {c!r}")
        for a in self.agents.values():
            if hasattr(a, "alt_intents"):
                a.alt_intents = {c: IntentBook(a.key, c) for c in self.intent_conventions if c != "reference"}
        # PC-12 Stage A (opt-in, defaults reproduce the existing behaviour and add no output): where buyers may use their LEARNED lead time, and read-only recording of
        # every reliability observation per order (`metrics.learning_diagnostics`, present only when requested). Constructor arguments, not policy keys: the policy
        # dict echoed in every run is unchanged.
        self.learned_lead, self.learning_diagnostics = learned_lead, bool(learning_diagnostics)
        for a in self.agents.values():
            if hasattr(a, "learned_lead"):
                a.learned_lead, a.diag = learned_lead, self.learning_diagnostics

    # ---- the narrow interface handed to each agent --------------------------------------------------
    def _env(self, key: str, logistics: bool = False) -> AgentEnv:
        return AgentEnv(key, send=self._send, emit=self._emit, handoff=self._handoff, uniform=self._uniform,
                        condition=self._condition, lane_delay=self._lane_delay if logistics else None)

    def _send(self, kind, sender, receiver, body, day, delay) -> None:
        self._seq += 1
        self.msg_counts[kind] += 1
        self.bus[day + delay].append(Message(kind, sender, receiver, day, day + delay, body, self._seq))
        if kind == "ORDER":
            self._order_qty[body["oid"]] = (receiver, sender, int(body["qty"]))
            self.flow[(receiver, sender)]["ordered"] += int(body["qty"])
            self._tally((receiver, sender), "requested", day, int(body["qty"]))
            for _rid, q, kind in body.get("serves", []):                        # PC-55: how many of the ordered units are a fresh requirement / a retry / a reallocation
                self.flow[(receiver, sender)][KIND_FIELD[kind]] += int(q)
                self._tally((receiver, sender), KIND_FIELD[kind], day, int(q))
        elif kind == "ORDER_ACK" and body["oid"] in self._order_qty:
            seller, buyer, q = self._order_qty[body["oid"]]
            self.flow[(seller, buyer)]["accepted"] += int(body["accepted"])
            self.flow[(seller, buyer)]["rejected"] += q - int(body["accepted"])
            self._tally((seller, buyer), "accepted", day, int(body["accepted"]))
            self._tally((seller, buyer), "rejected", day, q - int(body["accepted"]))
        elif kind == "CANCEL_ACK":
            self.flow[(sender, receiver)]["cancelled"] += int(body["cancelled"])

    def _tally(self, pair: tuple[str, str], field: str, day: int, qty: int) -> None:
        d = self._flow_day.setdefault(pair, {})
        row = d.get(field)
        if row is None:
            row = d[field] = [0] * self.horizon
        if 0 <= day < self.horizon:
            row[day] += qty

    def _emit(self, day, type_, node, target, qty, reason) -> None:
        self.events.append(Event(day, type_, node, target, qty, reason))

    def _handoff(self, sh: Shipment) -> None:
        self.flow[(sh.seller, sh.buyer)]["returned_out" if sh.returned else "shipped"] += sh.qty
        self.logistics.receive_handoff(sh)

    def _uniform(self, key: str, *parts: Any) -> float:
        return random.Random(":".join(str(x) for x in (self.seed, key, *parts))).random()

    def _condition(self, key: str, day: int) -> Condition:
        c, node = Condition(), self.specs[key]
        for d in self.disruptions:
            s = d.severity(day)
            if s <= 0:
                continue
            if d.type == "supplier_outage" and node.type == "supplier" and d.target in (None, key):
                c.cap_mult *= 1.0 - s * min(1.0, d.magnitude)
            elif d.type == "capacity_loss" and d.target in (None, key):
                c.cap_mult *= 1.0 - s * (1.0 - min(1.0, d.magnitude))
            elif d.type == "demand_spike" and node.type == "retailer" and d.target in (None, key):
                c.demand_mult *= 1.0 + s * (d.magnitude - 1.0)
        return c

    def _lane_delay(self, lane: tuple[str, str], day: int) -> int:
        extra = 0
        for d in self.disruptions:
            s = d.severity(day)
            if s > 0 and d.type == "transport_delay" and d.target in (None, lane[0], lane[1]):
                extra += int(round(s * d.magnitude))
        return extra

    # ---- day loop ------------------------------------------------------------------------------------
    def step(self, day: int) -> None:
        for d in self.disruptions:
            if d.start == day:
                self._emit(day, "DISRUPTION_START", d.target or "network", None, d.magnitude,
                           f"{d.type} begins for {d.duration} days (magnitude {d.magnitude}, ramp {d.ramp})")
            if d.start + d.duration == day:
                self._emit(day, "DISRUPTION_END", d.target or "network", None, 0, f"{d.type} ends")
        inbox: dict[str, list[Message]] = defaultdict(list)
        arrivals = self.logistics.arrivals(day)
        for m in arrivals:
            self._seq += 1
            m.seq = self._seq
            self.msg_counts[m.kind] += 1
            if m.kind == "DELIVERY":
                self.flow[(m.body["seller"], m.body["buyer"])]["returned_in" if m.body.get("returned") else "received"] += int(m.body["qty"])
                if not m.body.get("returned"):
                    self._tally((m.body["seller"], m.body["buyer"]), "received", day, int(m.body["qty"]))
        # inbox order must depend only on message content, never on emission order (which depends on how the
        # world happened to step the agents), otherwise competing buyers would be served in scheduler order
        content_key = lambda m: (m.sender, m.kind, str(m.body.get("oid", "")), str(m.body.get("sid", "")), m.body.get("qty", 0))
        for m in sorted(self.bus.pop(day, []) + arrivals, key=content_key):
            inbox[m.receiver].append(m)
            if m.kind == "ORDER":
                self.flow[(m.receiver, m.sender)]["order_received"] += int(m.body["qty"])
        for key in self.step_order:
            self.agents[key].step(day, inbox.get(key, []))
        self.logistics.step(day)
        self._account(day)
        if self.check:
            errs = self.invariant_errors()
            if errs:
                raise AssertionError(f"day {day}: " + "; ".join(errs))

    def _account(self, day: int) -> None:
        inv_by, total_inv, dem, srv = {}, 0, 0, 0
        for key, a in self.agents.items():
            t = a.spec.type
            if t == "supplier":
                # purchases are NET of goods the buyers returned to the supplier (a returned unit is not a purchase,
                # and it may be shipped again later: counting shipments alone would pay for it twice)
                net = a.ledger["units_shipped"] - a.ledger["returned"]
                self.costs["purchase"] += (net - self._prev_net_shipped[key]) * a.spec.unit_cost
                self._prev_net_shipped[key] = net
                continue
            stock = a.inv + getattr(a, "raw", 0)
            inv_by[key] = stock
            total_inv += stock
            self.costs["holding"] += stock * a.spec.holding_cost
            if t == "retailer":
                dem += a.today["demand"]
                srv += a.today["served"]
                lost = a.today["lost"]
                self.costs["stockout"] += lost * a.spec.stockout_penalty
                self.revenue += a.today["served"] * a.spec.unit_price
                self.stockout_days += int(lost > 0)
        self.tot_demand += dem
        self.tot_served += srv
        self.timeseries.append({
            "day": day, "inventory": total_inv, "demand": dem, "served": srv,
            "fill_rate": round(srv / dem, 4) if dem else 1.0,
            "backlog": sum(a.backlog for a in self.agents.values()),
            "in_transit": self.logistics.units_in_system(),
            "disruptions": sum(1 for d in self.disruptions if d.active(day)),
            "inventory_by_node": inv_by,
        })

    # ---- invariants ----------------------------------------------------------------------------------
    def _conservation(self) -> dict[str, int]:
        sup = [a for a in self.agents.values() if a.spec.type == "supplier"]
        return {"initial_stock": self.initial_stock,
                "supplied": sum(a.ledger["units_shipped"] - a.ledger["returned"] for a in sup),
                "served": self.tot_served,
                "final_stock": sum(a.inv + getattr(a, "raw", 0) for a in self.agents.values() if a.spec.type != "supplier"),
                "in_transit": self.logistics.units_in_system(), **self._production_totals()}

    def _production_totals(self) -> dict[str, int]:
        mans = [a for a in self.agents.values() if a.spec.type == "manufacturer"]
        raw, fin = sum(a.raw_used_total for a in mans), sum(a.produced_total for a in mans)
        return {"raw_consumed": raw, "finished_produced": fin, "conversion_difference": raw - fin}

    def invariant_errors(self) -> list[str]:
        errs = []
        for k, a in self.agents.items():
            raw = getattr(a, "raw", 0)
            if a.inv < 0 or raw < 0:
                errs.append(f"{k}: negative stock inv={a.inv} raw={raw}")
            cap = a.spec.storage_capacity
            if cap and a.spec.type != "supplier" and a.inv + raw > cap:
                errs.append(f"{k}: storage {a.inv + raw} exceeds capacity {cap}")
            for l in a.queue:
                if l.remaining < 0:
                    errs.append(f"{k}: negative order line {l.oid}")
        for k, a in self.agents.items():
            if a.spec.type == "manufacturer" and a.raw_used_total != ceil(as_ratio(a.spec.bom_ratio) * a.produced_total):
                errs.append(f"{k}: raw consumed {a.raw_used_total} != ceil(bom x produced {a.produced_total})")
        c = self._conservation()
        # units are conserved EXCEPT by manufacturing, which turns `bom` raw units into one finished unit: that difference is explicit
        if c["initial_stock"] + c["supplied"] != c["served"] + c["final_stock"] + c["in_transit"] + c["conversion_difference"]:
            errs.append(f"unit conservation violated: {c}")
        return errs

    # ---- run & metrics -----------------------------------------------------------------------------------
    def run(self, progress=None) -> dict[str, Any]:
        """`progress(days_done, horizon)` (optional) is called after every simulated day; it may raise to abort the run."""
        for day in range(self.horizon):
            self.step(day)
            if progress is not None:
                progress(day + 1, self.horizon)
        return {"metrics": self._metrics(), "timeseries": self.timeseries,
                "events": [e.to_dict() for e in self.events], "decisions": self._decisions()}

    def _decisions(self) -> list[dict[str, Any]]:
        """Every agent's own decision history (capped per agent), flattened and ordered for storage."""
        out = []
        for key, a in [*self.agents.items(), (self.logistics.key, self.logistics)]:
            for entry in a.history:
                day, kind, reason = entry
                out.append({"day": day, "agent": key, "kind": kind, "reason": reason, "detail": getattr(entry, "detail", None)})
        out.sort(key=lambda d: (d["day"], d["agent"], d["kind"]))
        return out

    def _bullwhip(self) -> dict[str, Any]:
        tiers = ("retailer", "distributor", "warehouse", "manufacturer")
        series: dict[str, list[float]] = {t: [0.0] * self.horizon for t in tiers}
        for e in self.events:
            t = self.specs[e.node].type if e.node in self.specs else None
            if e.type == "ORDER_PLACED" and t in series:
                series[t][e.day] += e.qty
        present = {t for t in tiers if any(sp.type == t for sp in self.specs.values())}
        return compute_bullwhip([r["demand"] for r in self.timeseries], {t: v for t, v in series.items() if t in present},
                                self.disruptions, self.horizon)

    def _in_system_by_form(self) -> dict[str, int]:
        """Units the carrier holds, by physical form: goods sold by a supplier are raw material, anything else is finished."""
        out = {"raw": 0, "finished": 0}
        lg = self.logistics
        ships = ([s for lst in lg.pending.values() for s in lst] + [s for lst in lg.moving.values() for s, _ in lst]
                 + list(lg._pending_handoffs))
        for s in ships:
            out["raw" if self.specs[s.seller].type == "supplier" else "finished"] += s.qty
        return out

    def _accounting(self) -> dict[str, Any]:
        sup = [a for a in self.agents.values() if a.spec.type == "supplier"]
        units = sum(a.ledger["units_shipped"] - a.ledger["returned"] for a in sup)
        transit = self._in_system_by_form()
        non_sup = [a for a in self.agents.values() if a.spec.type != "supplier"]
        closing = {"raw": sum(getattr(a, "raw", 0) for a in non_sup) + transit["raw"],
                   "finished": sum(a.inv for a in non_sup) + transit["finished"]}
        pt = self._production_totals()
        basis = bom_basis([a.spec.bom_ratio for a in self.agents.values() if a.spec.type == "manufacturer"], pt["finished_produced"],
                          pt["raw_consumed"], sum(1 for l in self.lanes if self.specs[l.source].type == "supplier" and self.specs[l.target].type != "manufacturer"))
        c = self.costs
        return build_accounting(
            revenue=self.revenue, purchase_value=c["purchase"], purchase_units=units, opening=self.opening, closing=closing,
            operating={"holding": c["holding"], "transport": self.logistics.costs["transport"],
                       "expedite": self.logistics.costs["expedite"], "stockout": c["stockout"]},
            supplier_prices=[a.spec.unit_cost for a in sup], bom=basis["bom"], bom_exact=basis["exact"], bom_reasons=basis["reasons"],
            production={**pt, "effective_bom": None if basis["effective"] is None else round(basis["effective"], 6)})

    def _information(self) -> dict[str, Any]:
        outage_start: dict[str, list[tuple[int, int]]] = defaultdict(list)
        for d in self.disruptions:
            if d.type != "supplier_outage":
                continue
            for k, a in self.agents.items():
                if a.spec.type == "supplier" and d.target in (None, k):
                    outage_start[k].append((d.start, d.start + d.duration))
        dets, lags, false_s, redet = [], [], 0, 0
        first: dict[tuple, int] = {}
        for key, a in self.agents.items():
            for det in getattr(a, "detections", []):
                win = next(((s, e) for s, e in outage_start.get(det["supplier"], []) if s <= det["day"] <= e + 30), None)
                if win is None:
                    false_s += 1
                    dets.append({**det, "buyer": key, "lag": None, "false": True})
                    continue
                episode = (key, det["supplier"], win)
                if episode in first:              # later re-probe of the same outage, not a new discovery
                    redet += 1
                    dets.append({**det, "buyer": key, "lag": det["day"] - win[0], "false": False, "redetection": True})
                    continue
                first[episode] = det["day"]
                lag = det["day"] - win[0]
                lags.append(lag)
                dets.append({**det, "buyer": key, "lag": lag, "false": False, "redetection": False})
        # buyers of an outaged supplier that never noticed during the outage
        missed = sum(1 for (sup, wins) in outage_start.items() for win in wins for a in self.agents.values()
                     if sup in getattr(a, "cards", {}) and (a.key, sup, win) not in first)
        return {"detections": dets, "avg_detection_lag": round(statistics.fmean(lags), 2) if lags else None,
                "max_detection_lag": max(lags) if lags else None, "false_suspicions": false_s,
                "redetections": redet, "never_detected": missed,
                "outage_signalling": self.policy["outage_signalling"], "status_delay": self.policy["status_delay"]}

    def _sourcing(self) -> dict[str, Any]:
        """Supplier concentration of the buyers that HAVE a choice (>= 2 suppliers): Herfindahl index of the units each ordered per supplier
        (1.0 = everything from one supplier, 1/n = evenly spread), pooled by units; plus how often a buyer changed its primary source."""
        per, units_tot, hhi_tot = {}, 0, 0.0
        for k, a in self.agents.items():
            if a.spec.type == "supplier" or len(a.suppliers) < 2:
                continue
            u = dict(a.ordered_units)
            n = sum(u.values())
            h = sum((v / n) ** 2 for v in u.values()) if n else None
            per[k] = {"suppliers": len(a.suppliers), "units": n, "hhi": None if h is None else round(h, 4), "switches": a.switch_count,
                      "shares": {s: round(v / n, 3) for s, v in sorted(u.items())} if n else {}}
            if n:
                units_tot += n
                hhi_tot += n * h
        return {"version": 2, "hhi": round(hhi_tot / units_tot, 4) if units_tot else None, "switches": sum(v["switches"] for v in per.values()),
                "buyers_with_choice": len(per), "per_buyer": per, "flows": self._flows(), "concentration": self._concentration(), "intent": self._intent(),
                **({"intent_sensitivity": self._intent_sensitivity()} if self.intent_conventions else {})}

    def _intent_sensitivity(self) -> dict[str, Any]:
        """PC-59: the concentration of the raw-material tier under every requested attribution convention, from the SAME run. Per convention the supplier-tier ledger rows are
        rebuilt with that convention's `intended` / `retried` / `reallocated` per (seller, buyer) pair and passed to the unchanged PC-51/PC-55 `concentration.tier_block`, so every
        definition and denominator is the one of `metrics.sourcing.concentration`; requested, accepted and received are identical across conventions by construction (checked)."""
        from . import concentration as C
        pairs = self._pair_flows()
        sup = {k for k, a in self.agents.items() if a.spec.type == "supplier"}
        prs = {pair: d for pair, d in pairs.items() if pair[0] in sup and any(d.values())}
        contracted = {k: sum(1 for c in a.suppliers if self.specs[c.partner].type == "supplier") for k, a in self.agents.items()}
        out: dict[str, Any] = {"version": 1, "conventions": {}, "errors": []}
        for conv in self.intent_conventions:
            rows = {pair: dict(d) for pair, d in prs.items()}
            err: list[str] = []
            summ: Counter = Counter()
            for k, a in self.agents.items():
                book = getattr(a, "intents", None) if conv == "reference" else getattr(a, "alt_intents", {}).get(conv)
                if book is None or not book.orders:
                    continue
                err += [f"{k}: {e}" for e in book.errors()]
                if book.clipped:
                    err.append(f"{k}: {book.clipped} units clipped")
                per: dict[str, Counter] = {}
                for o in book.orders.values():
                    c = per.setdefault(o["supplier"], Counter())
                    for _rid, q, kind in o["slices"]:
                        c[KIND_FIELD[kind]] += q
                for supplier, c in per.items():
                    if (supplier, k) in rows:
                        r = rows[(supplier, k)]
                        if c["intended"] + c["retried"] + c["reallocated"] != r["ordered"]:
                            err.append(f"{supplier}>{k}: {conv} classifies {c['intended'] + c['retried'] + c['reallocated']} units, the ledger has ordered {r['ordered']}")
                        r["intended"], r["retried"], r["reallocated"] = c["intended"], c["retried"], c["reallocated"]
                sm = book.summary()
                for f in ("intended", "retried", "reallocated", "unmet_open", "covered"):
                    summ[f] += sm["totals"][f]
                summ["requirements"] += sm["requirements"]
            out["conventions"][conv] = {"supplier_tier": C.tier_block(rows, contracted, None, self.horizon), "requirements": summ["requirements"],
                                        "totals": {f: summ[f] for f in ("intended", "retried", "reallocated", "unmet_open", "covered")}, "reconciled": not err, "errors": err}
            out["errors"] += [f"{conv}: {e}" for e in err]
        out["reconciled"] = not out["errors"]
        return out

    def _intent(self) -> dict[str, Any]:
        """PC-55: procurement requirements versus order attempts (engine/intent.py), summed over the buyers' own books and reconciled against the PC-49 ledger. The books are what the
        buyers recorded from the acks, cancel-acks, write-offs and deliveries THEY received; the ledger is what the world counted when messages passed. Per (seller, buyer) pair:
        ordered/intended/retried/reallocated must be equal, and accepted/rejected/cancelled equal the books' plus the answers still travelling at the horizon; received is equal."""
        pairs = self._pair_flows()
        ack_flight: Counter = Counter()
        for msgs in self.bus.values():
            for m in msgs:
                if m.kind == "ORDER_ACK" and m.body["oid"] in self._order_qty:
                    seller, buyer, q = self._order_qty[m.body["oid"]]
                    ack_flight[(seller, buyer, "accepted")] += int(m.body["accepted"])
                    ack_flight[(seller, buyer, "rejected")] += q - int(m.body["accepted"])
                elif m.kind == "CANCEL_ACK":
                    ack_flight[(m.sender, m.receiver, "cancelled")] += int(m.body["cancelled"])
        errs: list[str] = []
        by_buyer: dict[str, Any] = {}
        tot: Counter = Counter()
        n_req = 0
        by_status: Counter = Counter()
        for k, a in self.agents.items():
            book = getattr(a, "intents", None)
            if book is None or not book.orders:
                continue
            sm = book.summary()
            errs += [f"{k}: {e}" for e in sm["errors"]]
            per_sup: dict[str, Counter] = {}
            for oid, o in book.orders.items():
                c = per_sup.setdefault(o["supplier"], Counter())
                c["ordered"] += o["qty"]
                for _rid, q, kind in o["slices"]:
                    c[KIND_FIELD[kind]] += q
                for f in ("accepted", "rejected", "cancelled", "received"):
                    c[f] += o["cum"][f]
            for sup, c in sorted(per_sup.items()):
                d = pairs.get((sup, k), {})
                for f in ("ordered", "intended", "retried", "reallocated"):
                    if d.get(f, 0) != c[f]:
                        errs.append(f"{sup}>{k}: ledger {f} {d.get(f, 0)} != buyer book {c[f]}")
                for f in ("accepted", "rejected", "cancelled"):
                    if d.get(f, 0) != c[f] + ack_flight[(sup, k, f)]:
                        errs.append(f"{sup}>{k}: ledger {f} {d.get(f, 0)} != buyer book {c[f]} + still travelling {ack_flight[(sup, k, f)]}")
                if d.get("received", 0) != c["received"]:
                    errs.append(f"{sup}>{k}: ledger received {d.get('received', 0)} != buyer book {c['received']}")
            t = sm["totals"]
            by_buyer[k] = {"type": a.spec.type, "requirements": sm["requirements"], "by_status": sm["by_status"], "intended_by_supplier": sm["intended_by_supplier"],
                           **{f: t[f] for f in ("intended", "retried", "reallocated", "accepted", "rejected", "cancelled", "written_off", "received", "unmet_open", "covered")},
                           "unmet_pool_units": sm["unmet_pool_units"]}
            for f in ("intended", "retried", "reallocated", "attempted", "accepted", "rejected", "cancelled", "written_off", "received", "unmet_open", "covered", "credited", "recovered"):
                tot[f] += t[f]
            n_req += sm["requirements"]
            by_status.update(sm["by_status"])
        att = tot["attempted"]
        return {"version": INTENT_VERSION, "requirements": n_req, "by_status": dict(by_status), "totals": dict(tot),
                "reorder_share": round((tot["retried"] + tot["reallocated"]) / att, 4) if att else None,
                "by_buyer": by_buyer, "reconciled": not errs, "errors": errs,
                "note": "retry / reallocation = units that re-cover quantity the buyer knew to be unmet (rejected, cancelled, written off): an accounting classification, not an observed intention"}

    def _concentration(self) -> dict[str, Any]:
        """PC-51: supplier concentration under rejection, from the ledger quantities of `_pair_flows` (see engine/concentration.py and METRICS_METHODOLOGY.md section 11).
        One block per tier (a tier = the sellers of one type: suppliers -> plants, plants -> warehouses, ...); units are never summed across tiers. The raw-material tier
        (sellers of type 'supplier') also gets 30-day windows and the per-day units."""
        from . import concentration as C
        pairs = self._pair_flows()
        tiers: dict[str, dict[tuple[str, str], dict[str, int]]] = {}
        for (seller, buyer), d in pairs.items():
            if any(d.values()):
                tiers.setdefault(self.specs[seller].type, {})[(seller, buyer)] = d
        out: dict[str, Any] = {"version": C.VERSION, "window_days": C.WINDOW_DAYS,
                               "bases": {"intended": "ledger intended (PC-55: fresh requirements by first-attempt supplier, counted once)", "requested": "ledger ordered", "accepted": "ledger accepted", "received": "ledger received"}, "tiers": {}}
        for t, prs in sorted(tiers.items()):
            contracted = {k: sum(1 for c in a.suppliers if self.specs[c.partner].type == t) for k, a in self.agents.items()}
            daily = None
            if t == "supplier":
                daily = {}
                for (seller, _), rows in self._flow_day.items():
                    if self.specs[seller].type == t:
                        agg = daily.setdefault(seller, {f: [0] * self.horizon for f in ("requested", "intended", "retried", "reallocated", "accepted", "rejected", "received")})
                        for f, vals in rows.items():
                            agg[f] = [x + y for x, y in zip(agg[f], vals)]
            out["tiers"][t] = C.tier_block(prs, contracted, daily, self.horizon)
        return out

    FLOW_FIELDS = ("ordered", "order_in_flight", "order_received", "accepted", "rejected", "ignored", "cancelled", "queued", "shipped", "in_transit", "received", "unfulfilled",
                   "intended", "retried", "reallocated")

    def _pair_flows(self) -> dict[tuple[str, str], dict[str, int]]:
        """Per (seller, buyer): the order-flow quantities in UNITS at the end of the run. Identities (checked by `flow_errors`):
          ordered        = order_received + order_in_flight         (orders still travelling to the seller at the horizon)
          order_received = accepted + rejected + ignored             (ignored: a silent, failed seller never answered)
          accepted       = shipped + cancelled + queued              (queued: accepted, not yet shipped, still on the seller's books)
          shipped        = received + in_transit                     (in_transit: with the carrier or in hand-off; returns are tracked separately)
          unfulfilled    = ordered - received                        (everything ordered that has not arrived: rejected, ignored, cancelled, queued, in transit, in flight)"""
        in_flight: Counter = Counter()
        for msgs in self.bus.values():
            for m in msgs:
                if m.kind == "ORDER":
                    in_flight[(m.receiver, m.sender)] += int(m.body["qty"])
        queued: Counter = Counter()
        for k, a in self.agents.items():
            for line in a.queue:
                queued[(k, line.buyer)] += line.remaining
        transit: Counter = Counter()
        lg = self.logistics
        for lst in lg.pending.values():
            for sh in lst:
                if not sh.returned:
                    transit[(sh.seller, sh.buyer)] += sh.qty
        for lst in lg.moving.values():
            for sh, _ in lst:
                if not sh.returned:
                    transit[(sh.seller, sh.buyer)] += sh.qty
        for sh in lg._pending_handoffs:
            if not sh.returned:
                transit[(sh.seller, sh.buyer)] += sh.qty
        out = {}
        for pair in set(self.flow) | set(in_flight) | set(queued) | set(transit):
            f = self.flow[pair]
            d = {"ordered": f["ordered"], "order_in_flight": in_flight[pair], "order_received": f["order_received"], "accepted": f["accepted"],
                 "rejected": f["rejected"], "ignored": f["order_received"] - f["accepted"] - f["rejected"], "cancelled": f["cancelled"],
                 "queued": queued[pair], "shipped": f["shipped"], "in_transit": transit[pair], "received": f["received"],
                 "intended": f["intended"], "retried": f["retried"], "reallocated": f["reallocated"]}
            d["unfulfilled"] = d["ordered"] - d["received"]
            out[pair] = d
        return out

    @staticmethod
    def flow_errors(d: dict[str, int], where: str) -> list[str]:
        e = []
        if d["ordered"] != d["order_received"] + d["order_in_flight"]:
            e.append(f"{where}: ordered {d['ordered']} != received-by-seller {d['order_received']} + in flight {d['order_in_flight']}")
        if d["order_received"] != d["accepted"] + d["rejected"] + d["ignored"] or d["ignored"] < 0:
            e.append(f"{where}: orders received {d['order_received']} != accepted {d['accepted']} + rejected {d['rejected']} + ignored {d['ignored']}")
        if d["accepted"] != d["shipped"] + d["cancelled"] + d["queued"]:
            e.append(f"{where}: accepted {d['accepted']} != shipped {d['shipped']} + cancelled {d['cancelled']} + queued {d['queued']}")
        if d["shipped"] != d["received"] + d["in_transit"]:
            e.append(f"{where}: shipped {d['shipped']} != received {d['received']} + in transit {d['in_transit']}")
        if "intended" in d and d["ordered"] != d["intended"] + d["retried"] + d["reallocated"]:          # PC-55: every ordered unit is classified exactly once
            e.append(f"{where}: ordered {d['ordered']} != intended {d['intended']} + retried {d['retried']} + reallocated {d['reallocated']}")
        return e

    def _flows(self) -> dict[str, Any]:
        """PC-49 order-flow ledger. `by_supplier` pools the raw-material suppliers over all their buyers. Share denominators:
        `ordered_share` = units ordered from the supplier / units ordered from all suppliers; `accepted_share` and `received_share` likewise over accepted / received units.
        (`sourcing.hhi` is the pooled Herfindahl over the buyers that have a choice, on the units each buyer ordered from ITS suppliers.)"""
        pairs = self._pair_flows()
        errs: list[str] = []
        by_pair = {}
        for (sel, buy), d in sorted(pairs.items()):
            if any(d.values()):
                by_pair[f"{sel}>{buy}"] = d
                errs += self.flow_errors(d, f"{sel}>{buy}")
        sup = {k for k, a in self.agents.items() if a.spec.type == "supplier"}
        by_sup = {k: {f: 0 for f in self.FLOW_FIELDS} for k in sorted(sup)}
        for (sel, _), d in pairs.items():
            if sel in sup:
                for f in self.FLOW_FIELDS:
                    by_sup[sel][f] += d[f]
        tot = {f: sum(v[f] for v in by_sup.values()) for f in ("ordered", "accepted", "received")}
        for v in by_sup.values():
            for f in ("ordered", "accepted", "received"):
                v[f + "_share"] = round(v[f] / tot[f], 4) if tot[f] else None
        for k in sup:                                              # the supplier's own ledger must agree with the world's count
            L = self.agents[k].ledger
            if L["units_accepted"] != by_sup[k]["accepted"] or L["units_rejected"] != by_sup[k]["rejected"] or L["units_shipped"] != by_sup[k]["shipped"]:
                errs.append(f"{k}: supplier ledger (accepted {L['units_accepted']}, rejected {L['units_rejected']}, shipped {L['units_shipped']}) differs from the world ledger")
        return {"by_pair": by_pair, "by_supplier": by_sup, "totals": tot, "reconciled": not errs, "errors": errs}

    def _decision_policy(self) -> dict[str, Any]:
        """What each agent optimised in this run (frozen into the run's metrics; the scenario snapshot holds the configuration that produced it)."""
        from .agent_policy import objective_card
        name = self.policy["decision_policy"]
        return {"name": name, "version": DECISION_POLICY_VERSIONS[name],
                "agents": {k: objective_card(k, a.spec.type, a.policy) for k, a in self.agents.items()}}

    def _supplier_metrics(self) -> dict[str, Any]:
        out = {}
        for key, a in self.agents.items():
            if a.spec.type != "supplier":
                continue
            ds = [d for d in self.logistics.delivered if d["seller"] == key]
            L = a.ledger
            units = sum(d["qty"] for d in ds)
            otu = sum(d["qty"] for d in ds if d["on_time"])
            out[key] = {
                "shipments": len(ds), "on_time": sum(d["on_time"] for d in ds), "units": units, "on_time_units": otu,
                "on_time_pct": round(sum(d["on_time"] for d in ds) / len(ds), 4) if ds else None,
                "on_time_units_pct": round(otu / units, 4) if units else None,
                "cancelled_orders": L["cancels"], "cancelled_units": L["units_cancelled"],
                "orders_received": L["orders"], "units_ordered": L["units_ordered"],
                "units_accepted": L["units_accepted"], "units_rejected": L["units_rejected"],
                "acceptance_rate": round(L["units_accepted"] / L["units_ordered"], 4) if L["units_ordered"] else None,
                "units_shipped": L["units_shipped"], "own_otd_estimate": round(a.own_otd, 3),
            }
        return out

    def _metrics(self) -> dict[str, Any]:
        c = dict(self.costs)
        c["transport"] = self.logistics.costs["transport"]      # base freight, incl. return legs
        c["expedite"] = self.logistics.costs["expedite"]        # premium paid on expedited shipments
        n = max(1, len(self.timeseries))
        out_costs = {k: round(v, 2) for k, v in c.items()}
        out_costs["total"] = round(sum(c.values()), 2)
        # purchases scale with units delivered, so operating cost excludes them
        out_costs["operating"] = round(c["holding"] + c["transport"] + c["expedite"] + c["stockout"], 2)
        acct = self._accounting()
        out = {
            "engine": "agent",
            "fill_rate": round(self.tot_served / self.tot_demand, 4) if self.tot_demand else 1.0,
            "total_demand": self.tot_demand, "total_served": self.tot_served,
            "lost_sales": self.tot_demand - self.tot_served, "stockout_days": self.stockout_days,
            "avg_inventory": round(sum(t["inventory"] for t in self.timeseries) / n, 1),
            "costs": out_costs,
            "metrics_version": METRICS_VERSION,
            "revenue": acct["revenue"],
            "gross_profit": acct["gross_profit"],            # accrual: revenue - cost of goods sold (2026-11-16; was revenue - all costs)
            "operating_profit": acct["operating_profit"],    # gross profit - holding - transport - expedite - stockout
            "cash_profit": acct["cash_profit"],              # revenue - purchases - operating costs (the pre-2026-11-16 "gross_profit")
            "accounting": acct,
            "supplier_reliability": self._supplier_metrics(),
            "sourcing": self._sourcing(),
            "decision_policy": self._decision_policy(),
            "resilience": (res := compute_resilience(self.timeseries, self.horizon, self.disruptions)),
            "recovery": recovery_report(res, self.horizon),                      # PC-52: classification of PC-42's recovery per episode (no new measurement)
            "conservation": self._conservation(),
            "bullwhip": self._bullwhip(),
            "information": self._information(),
            "messages": dict(self.msg_counts),
            "logistics": self.logistics.summary(),
            "agents": {k: a.summary() for k, a in self.agents.items()},
            "policy": {k: self.policy[k] for k in POLICY_DEFAULTS},
        }
        if self.learning_diagnostics:
            out["learning_diagnostics"] = self._learning_diagnostics()
        return out

    def _learning_diagnostics(self) -> dict[str, Any]:
        """PC-12 Stage A: how many orders gave the buyer more than one reliability observation, and in which sequence (read-only; built from the records the buyers kept)."""
        seqs: Counter = Counter()
        kinds: Counter = Counter()
        with_obs = multi = skipped = 0
        examples: list[dict[str, Any]] = []
        for key, a in self.agents.items():
            for oid, rec in sorted(getattr(a, "obs_log", {}).items()):
                n = len(rec["obs"])
                with_obs += int(n >= 1)
                skipped += rec["skipped"]
                kinds.update(rec["obs"])
                if n >= 2:
                    multi += 1
                    seq = " > ".join(rec["obs"])
                    seqs[seq] += 1
                    if len(examples) < 10:
                        examples.append({"buyer": key, "order": oid, "supplier": rec["supplier"], "ordered": rec["qty"], "sequence": seq, "detail": rec["detail"]})
        return {"version": 1, "orders_with_an_observation": with_obs, "orders_with_multiple_observations": multi, "skipped_second_observations": skipped,
                "observations_by_kind": dict(kinds), "multiple_sequences": dict(seqs), "examples": examples}
