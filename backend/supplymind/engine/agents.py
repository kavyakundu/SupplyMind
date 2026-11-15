"""Independent agents for the agent engine.

Rules this module obeys (checked by tests/test_agents.py):
  * it never imports the simulation/world modules and never holds a reference to another agent;
  * an agent learns about anything outside itself ONLY through messages delivered to its inbox;
  * every outgoing message has latency >= 1 day; goods leave a node only via `env.handoff`.
Ground truth the agent is allowed to know about itself is exposed through `env.condition()`.
"""
from __future__ import annotations

import math
import statistics
from collections import Counter, deque
from dataclasses import dataclass, field
from typing import Any, Callable

from .agent_policy import POLICY_EXTRA_DEFAULTS, ROLES, Row, allocate, objective_card, tie_order
from .intent import IntentBook
from .messages import Message, Shipment
from .models import NodeSpec
from .production import plan_production
from .stats import poisson_ppf

POLICY_DEFAULTS: dict[str, Any] = {
    "replenishment": "base_stock",    # base_stock | s_S
    "outage_signalling": "explicit",  # explicit | silent
    "status_delay": 2,                # days before a supplier's status broadcast reaches customers
    "ack_delay": 1, "order_delay": 1,
    "ack_timeout": 3,                 # days past expected ack before a buyer treats silence as a failure
    "overdue_grace": 2,               # days past promised delivery before an order counts as late
    "suspect_days": 6,                # how long a suspect supplier is avoided
    "learning": "observed",           # observed | advertised
    "rerouting": True,                # react to detected supplier failure (cancel + re-source)
    "allocation": None,               # None = per-type default; fifo | fair_share | needs_first
    "forecast_window": 10, "smoothing_days": 3.0, "max_backlog_days": 4.0,
    "expedite": True,
    "prior_reliability": 0.85, "prior_weight": 4.0, "retry_days": 1,
    "forget_rate": 0.03,              # daily drift of a supplier's reliability belief back toward the prior
    **POLICY_EXTRA_DEFAULTS,          # PC-10: decision_policy (shared | role), selection_profile, sourcing, ... (docs/AGENT_POLICY_METHODOLOGY.md)
}
W_REL, W_LEAD, W_COST, W_FILL = 0.4, 0.2, 0.2, 0.2           # the `shared` weights (agent_policy.SHARED_WEIGHTS holds the same numbers)
INF = 10 ** 12


class Decision(tuple):
    """(day, kind, reason) that unpacks like a plain 3-tuple but may carry a structured `detail` (observations, beliefs, objective, constraints,
    alternatives, selection, state change) written by the agent at the moment of the decision."""
    def __new__(cls, day: int, kind: str, reason: str, detail: dict | None = None):
        obj = tuple.__new__(cls, (day, kind, reason))
        obj.detail = detail
        return obj


@dataclass(frozen=True)
class Contract:
    """Public, static information about a trading partner (what a catalogue/contract would say)."""
    partner: str
    lead_time: int
    lane_cost: float
    price: float = 0.0
    advertised_reliability: float | None = None


@dataclass
class Condition:
    """An agent's OWN physical condition today (it can tell if its plant is down; nothing about others)."""
    cap_mult: float = 1.0
    demand_mult: float = 1.0

    @property
    def down(self) -> bool:
        return self.cap_mult <= 0.0


class AgentEnv:
    """The only handle an agent has on the outside world."""

    def __init__(self, key: str, *, send: Callable, emit: Callable, handoff: Callable, uniform: Callable,
                 condition: Callable, lane_delay: Callable | None = None):
        self.key = key
        self._send, self._emit, self._handoff, self._uniform, self._condition = send, emit, handoff, uniform, condition
        self._lane_delay = lane_delay

    def send(self, kind: str, receiver: str, body: dict, day: int, delay: int = 1) -> None:
        if delay < 1:
            raise ValueError("message latency must be >= 1 day")
        self._send(kind, self.key, receiver, body, day, delay)

    def emit(self, day: int, type_: str, target: str | None = None, qty: float = 0, reason: str = "",
             node: str | None = None) -> None:
        self._emit(day, type_, node or self.key, target, qty, reason)   # observer log, not an information channel

    def handoff(self, shipment: Shipment) -> None:
        self._handoff(shipment)

    def uniform(self, *parts: Any) -> float:
        return self._uniform(self.key, *parts)

    def condition(self, day: int) -> Condition:
        return self._condition(self.key, day)

    def lane_delay(self, lane: tuple[str, str], day: int) -> int:
        if self._lane_delay is None:
            raise PermissionError(f"{self.key} has no visibility of transport conditions")
        return self._lane_delay(lane, day)


# ---------------------------------------------------------------------------------------------------
@dataclass
class OpenOrder:
    oid: str
    supplier: str
    qty: int
    placed: int
    ack_deadline: int
    acked: bool = False
    accepted: int | None = None
    received: int = 0
    cancelled: int = 0
    promised_delivery: int | None = None
    written_off: bool = False
    late_flagged: bool = False
    ack_missed: bool = False
    first_delivered: bool = False
    cancel_sent: int | None = None
    cancel_acked: bool = False

    @property
    def expected(self) -> int:
        if self.written_off:
            return 0
        base = self.qty if self.accepted is None else self.accepted
        return max(0, base - self.received - self.cancelled)


@dataclass
class Scorecard:
    """A buyer's OWN record of one supplier: everything here was learned from messages."""
    rel: float
    n: float
    fill: float = 1.0
    lead: float = 0.0
    n_lead: int = 0
    status: str = "up"                # up | suspect | down  (a belief, not the truth)
    suspect_until: int = -1
    fails: int = 0
    orders: int = 0
    late: int = 0
    rejects: int = 0
    silent: int = 0
    capacity_hint: float | None = None
    detected_day: int | None = None
    channel: str | None = None

    def observe(self, x: float, cap: float = 12.0) -> None:
        self.rel = (self.rel * self.n + x) / (self.n + 1)
        self.n = min(self.n + 1, cap)

    def observe_lead(self, d: float) -> None:
        self.lead = d if self.n_lead == 0 else 0.7 * self.lead + 0.3 * d
        self.n_lead += 1


@dataclass
class SaleLine:
    oid: str
    buyer: str
    remaining: int
    accepted: int
    accepted_day: int
    urgency: float
    promised_delivery: int


class Agent:
    kind = "agent"
    HISTORY_CAP = 1000

    def __init__(self, spec: NodeSpec, policy: dict[str, Any], env: AgentEnv,
                 suppliers: list[Contract], customers: list[Contract]):
        self.spec, self.key, self.policy, self.env = spec, spec.key, policy, env
        self.suppliers = list(suppliers)
        self.customers = {c.partner: c for c in customers}
        self.history: deque = deque(maxlen=self.HISTORY_CAP)
        self.decisions: Counter = Counter()
        self.ledger: Counter = Counter()
        self.queue: list[SaleLine] = []       # accepted, unshipped orders from my customers
        self.inv = spec.initial_inventory
        self._sid = 0

    # -- decision log ------------------------------------------------------------------------
    def record(self, day: int, kind: str, reason: str, detail: dict | None = None) -> None:
        self.decisions[kind] += 1
        self.history.append(Decision(day, kind, reason, detail))

    def step(self, day: int, inbox: list[Message]) -> None:  # pragma: no cover - abstract
        raise NotImplementedError

    def summary(self) -> dict[str, Any]:
        return {"type": self.spec.type, "decisions": dict(self.decisions), "ledger": dict(self.ledger),
                "objective": objective_card(self.key, self.spec.type, self.policy),
                "recent": [{"day": d, "kind": k, "reason": r} for d, k, r in list(self.history)[-5:]]}

    @property
    def backlog(self) -> int:
        return sum(l.remaining for l in self.queue)

    # -- seller behaviour --------------------------------------------------------------------
    alloc_default = "fifo"

    def is_down(self, day: int) -> bool:
        return False

    def capacity_today(self, day: int) -> int:
        return int(self.spec.capacity * self.env.condition(day).cap_mult)

    def silent_now(self, day: int) -> bool:
        return self.is_down(day) and self.policy["outage_signalling"] == "silent"

    def available_to_promise(self, day: int) -> int:        # overridden
        return 0

    def promise_ship(self, day: int, qty: int) -> int:      # overridden
        return day

    def quote_buffer(self) -> int:
        return 0

    def handle_order(self, day: int, m: Message) -> None:
        b, buyer = m.body, m.sender
        qty = int(b["qty"])
        self.ledger["orders"] += 1
        self.ledger["units_ordered"] += qty
        self.demand_today += qty
        if buyer not in self.customers:
            return
        if self.silent_now(day):
            self.record(day, "ignored_order", f"{buyer} order {b['oid']} ignored: plant down, not signalling")
            return
        if self.is_down(day):
            acc, status, reason = 0, "rejected", "unavailable"
        else:
            acc = min(qty, max(0, int(self.available_to_promise(day))))
            status = "accepted" if acc == qty else ("partial" if acc > 0 else "rejected")
            reason = "ok" if acc == qty else ("capacity" if self.spec.type == "supplier" else "stock")
        promised_ship = self.promise_ship(day, acc) if acc else None
        lead = self.customers[buyer].lead_time
        promised_delivery = promised_ship + lead + self.quote_buffer() if promised_ship is not None else None
        if acc:
            self.queue.append(SaleLine(b["oid"], buyer, acc, acc, day, float(b.get("urgency", 99.0)),
                                       promised_delivery))
        self.ledger["units_accepted"] += acc
        self.ledger["units_rejected"] += qty - acc
        self.env.send("ORDER_ACK", buyer, {"oid": b["oid"], "status": status, "accepted": acc, "reason": reason,
                                           "promised_delivery": promised_delivery}, day, self.policy["ack_delay"])
        etype = {"accepted": "ORDER_ACCEPTED", "partial": "ORDER_PARTIAL", "rejected": "ORDER_REJECTED"}[status]
        why = (f"order {b['oid']}: asked {qty}, accepted {acc} ({reason}); promised delivery day {promised_delivery}")
        self.env.emit(day, etype, buyer, acc, why)
        self.record(day, etype.lower(), why)

    def handle_cancel(self, day: int, m: Message) -> None:
        if self.silent_now(day):
            return
        oid, cancelled = m.body["oid"], 0
        for line in list(self.queue):
            if line.oid == oid:
                cancelled = line.remaining
                self.queue.remove(line)
        self.ledger["units_cancelled"] += cancelled
        self.ledger["cancels"] += int(cancelled > 0)
        self.env.send("CANCEL_ACK", m.sender, {"oid": oid, "cancelled": cancelled}, day, self.policy["ack_delay"])
        self.record(day, "cancel_accepted", f"cancelled {cancelled} units of {oid} for {m.sender}")

    def _allocate(self, budget: int) -> dict[str, int]:
        lines = self.queue
        total = sum(l.remaining for l in lines)
        if budget >= total:
            return {l.oid: l.remaining for l in lines}
        mode = self.policy["allocation"] or self.alloc_default
        if mode == "fair_share":
            shares = {l.oid: int(budget * l.remaining / total) for l in lines}
            left = budget - sum(shares.values())
            for l in sorted(lines, key=lambda l: (-(budget * l.remaining / total - shares[l.oid]), l.accepted_day, l.oid)):
                if left <= 0:
                    break
                if shares[l.oid] < l.remaining:
                    shares[l.oid] += 1
                    left -= 1
            return shares
        key = (lambda l: (l.urgency, l.accepted_day, l.oid)) if mode == "needs_first" else (lambda l: (l.accepted_day, l.oid))
        out, left = {}, budget
        for l in sorted(lines, key=key):
            q = min(l.remaining, left)
            out[l.oid] = q
            left -= q
        return out

    def stock_for_sale(self) -> int:
        return self.inv

    def take_stock(self, q: int) -> None:
        self.inv -= q

    def fulfil(self, day: int) -> None:
        if not self.queue or self.is_down(day):
            return
        budget = min(self.stock_for_sale(), self.capacity_today(day))
        budget = self._supplier_budget(day, budget)
        if budget <= 0:
            return
        alloc = self._allocate(budget)
        mode = self.policy["allocation"] or self.alloc_default
        for line in list(self.queue):
            q = min(alloc.get(line.oid, 0), line.remaining)
            if q <= 0:
                continue
            self._sid += 1
            self.take_stock(q)
            line.remaining -= q
            self.ledger["units_shipped"] += q
            self.env.handoff(Shipment(f"{self.key}>{line.buyer}#{self._sid}", line.oid, self.key, line.buyer, q,
                                      line.promised_delivery))
            self.record(day, "ship", f"shipped {q}/{line.accepted} of {line.oid} to {line.buyer} "
                                     f"(allocation={mode}, budget {budget})")
            if line.remaining == 0:
                self.queue.remove(line)

    def _supplier_budget(self, day: int, budget: int) -> int:
        return budget

    def handle_confirm(self, day: int, m: Message) -> None:
        pass


# ---------------------------------------------------------------------------------------------------
class Supplier(Agent):
    """Capacity-limited source with an unlimited raw-material stock. May fail and may be silent about it."""
    kind = "supplier"

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.inv = 0
        self.hiccup_until = -1
        self.own_otd = 1.0
        self.status_sent = "up"
        self.demand_today = 0

    def is_down(self, day: int) -> bool:
        return self.env.condition(day).down

    def stock_for_sale(self) -> int:
        return INF

    def take_stock(self, q: int) -> None:
        pass

    def available_to_promise(self, day: int) -> int:
        cap = max(1, self.capacity_today(day))
        return int(cap * self.policy["max_backlog_days"]) - self.backlog

    def promise_ship(self, day: int, qty: int) -> int:
        cap = max(1, self.capacity_today(day))
        return day + max(0, math.ceil((self.backlog + qty) / cap) - 1)

    def quote_buffer(self) -> int:
        # the supplier tracks its own delivery record and pads the promises it makes accordingly
        return int(round((1.0 - self.own_otd) * 4))

    def handle_confirm(self, day: int, m: Message) -> None:
        b = m.body
        ok = b["promised"] is None or b["day"] <= b["promised"]
        self.own_otd = 0.9 * self.own_otd + 0.1 * (1.0 if ok else 0.0)
        self.ledger["delivered_units"] += b["qty"]
        self.ledger["on_time_units"] += b["qty"] if ok else 0
        self.ledger["delivered_lines"] += 1
        self.ledger["on_time_lines"] += int(ok)

    def _supplier_budget(self, day: int, budget: int) -> int:
        if day < self.hiccup_until:
            return 0
        rel = self.spec.reliability
        if rel < 1.0 and self.env.uniform("hiccup", day) < (1.0 - rel) / 2.0:
            self.hiccup_until = day + 1 + int(self.env.uniform("hiccup_len", day) * 3)
            self.record(day, "hiccup", f"production hiccup until day {self.hiccup_until}")
            return 0
        return budget

    def step(self, day: int, inbox: list[Message]) -> None:
        self.demand_today = 0
        for m in inbox:
            if m.kind == "ORDER":
                self.handle_order(day, m)
            elif m.kind == "CANCEL":
                self.handle_cancel(day, m)
            elif m.kind == "DELIVERY_CONFIRM":
                self.handle_confirm(day, m)
            elif m.kind == "DELIVERY" and m.body.get("returned"):
                self.ledger["returned"] += m.body["qty"]
        down = self.is_down(day)
        if down and self.status_sent == "up":
            self.status_sent = "down"
            if self.policy["outage_signalling"] == "explicit":
                for c in self.customers:
                    self.env.send("STATUS", c, {"status": "down", "since": day}, day, self.policy["status_delay"])
                self.env.emit(day, "STATUS_UPDATE", None, 0, f"broadcast: DOWN (reaches customers in {self.policy['status_delay']}d)")
            self.record(day, "went_down", "plant unavailable")
        elif not down and self.status_sent == "down":
            self.status_sent = "up"
            if self.policy["outage_signalling"] == "explicit":
                for c in self.customers:
                    self.env.send("STATUS", c, {"status": "up", "since": day}, day, self.policy["status_delay"])
                self.env.emit(day, "STATUS_UPDATE", None, 0, "broadcast: UP")
            self.record(day, "recovered", "plant available again")
        self.fulfil(day)


# ---------------------------------------------------------------------------------------------------
class Buyer:
    """Procurement logic shared (as separate instances with separate state) by every downstream agent."""

    def _init_buyer(self) -> None:
        p = self.policy
        self.open_orders: dict[str, OpenOrder] = {}
        self.cards: dict[str, Scorecard] = {}
        for c in self.suppliers:
            prior = c.advertised_reliability if (p["learning"] == "advertised" and c.advertised_reliability is not None) \
                else p["prior_reliability"]
            self.cards[c.partner] = Scorecard(rel=prior, n=p["prior_weight"])
        self.demand_hist: deque = deque(maxlen=60)
        self.retry_after: dict[str, int] = {}
        self.last_source: str | None = None
        self.blocked = False
        self._oid = 0
        self.raw = 0
        self.detections: list[dict[str, Any]] = []
        self.ordered_units: Counter = Counter()      # PC-10: units this buyer has ordered from each supplier (for concentration metrics)
        self.intents = IntentBook(self.key)          # PC-55: requirements, attempts and the unmet pool (bookkeeping only: nothing here is read by a decision)
        self.alt_intents: dict[str, IntentBook] = {}  # PC-59: read-only books under the alternative attribution conventions (empty unless a study asks for them)
        self.switch_count = 0
        self.learned_lead = "both"                   # PC-12 Stage A (opt-in, set from outside through the simulation's `learned_lead` argument): where the LEARNED lead may be used: both (existing behaviour) | score | sizing | none
        self.diag = False                            # PC-12 Stage A: record reliability observations per order (read-only; nothing here is read by a decision)
        self.obs_log: dict[str, dict[str, Any]] = {}

    def _books(self) -> list[IntentBook]:
        return [self.intents, *self.alt_intents.values()] if self.alt_intents else [self.intents]

    def _shortfall_part(self, day: int, lead: float, qty: float, extra_units: int) -> int:
        """PC-59 (convention `pending_aware`): how many units of the order the buyer's OWN plan attributes to the confirmed shortfall: the plan's quantity minus the quantity it would
        have planned had `extra_units` (the confirmed-unmet raw units) counted as inbound stock (pending and accepted orders already do), in order units. Read-only: `plan` has no
        side effect and the position is shadowed for the duration of one call."""
        real = self.position
        self.position = lambda: real() + extra_units / self.bom
        try:
            cf, _ = self.plan(day, lead)
        finally:
            del self.position
        return int(round(max(0.0, (qty - cf) * self.bom)))

    # -- position ----------------------------------------------------------------------------
    @property
    def bom(self) -> float:
        return self.spec.bom_ratio if self.spec.type == "manufacturer" else 1.0

    def inbound(self) -> int:
        return sum(o.expected for o in self.open_orders.values())

    def used_space(self) -> int:
        return self.inv + self.raw

    def position(self) -> float:
        return self.inv + (self.raw + self.inbound()) / self.bom - self.backlog

    # -- inbox ----------------------------------------------------------------------------------
    def buyer_inbox(self, day: int, m: Message) -> None:
        k, b = m.kind, m.body
        if k == "ORDER_ACK":
            self._on_ack(day, b)
        elif k == "CANCEL_ACK":
            for bk in self._books():
                bk.on_cancel_ack(b["oid"], int(b["cancelled"]))
            o = self.open_orders.get(b["oid"])
            if o:
                o.cancelled += b["cancelled"]       # reduces `expected`; 0 means it had already shipped
                o.cancel_acked = True
        elif k == "STATUS":
            self._on_status(day, m.sender, b)
        elif k == "DELAY_NOTICE":
            o = self.open_orders.get(b["oid"])
            if o and o.promised_delivery is not None:
                self.record(day, "delay_notice", f"{b['oid']}: ETA day {b['eta']} vs promised {o.promised_delivery}")
        elif k == "SHIP_NOTICE":
            sc = self.cards.get(b["seller"])
            if sc is not None:
                sc.fails = 0                      # a shipment notice proves the supplier is alive
        elif k == "DELIVERY":
            self._on_delivery(day, m)

    def _on_ack(self, day: int, b: dict) -> None:
        for bk in self._books():                                              # PC-55 bookkeeping (independent of whether the order is still open)
            bk.on_ack(b["oid"], int(b["accepted"]))
        o = self.open_orders.get(b["oid"])
        if not o:
            return
        sc, p = self.cards[o.supplier], self.policy
        o.acked, o.accepted, o.promised_delivery = True, int(b["accepted"]), b.get("promised_delivery")
        sc.orders += 1
        sc.fill += 0.25 * (o.accepted / o.qty - sc.fill)
        if b["status"] == "rejected":
            sc.rejects += 1
            if p["rerouting"]:                    # a naive buyer (rerouting off) ignores failure signals entirely
                self.retry_after[o.supplier] = day + p["retry_days"]
            if b["reason"] == "unavailable":
                sc.observe(0.0)
                self._log_obs(o, "reject_unavailable")
                self._mark_down(day, o.supplier, "reject")
        else:
            sc.fails = 0
            if b["status"] == "partial":
                sc.capacity_hint = max(1.0, float(o.accepted))
            elif sc.capacity_hint:
                sc.capacity_hint *= 1.25

    def _on_status(self, day: int, supplier: str, b: dict) -> None:
        sc = self.cards.get(supplier)
        if sc is None:
            return
        if b["status"] == "down":
            self._mark_down(day, supplier, "status", hold=4 * self.policy["suspect_days"])
        else:
            if sc.status != "up":
                self.record(day, "supplier_back", f"{supplier} announced recovery (status UP)")
            sc.status, sc.detected_day, sc.fails = "up", None, 0

    def _mark_down(self, day: int, supplier: str, channel: str, hold: int | None = None) -> None:
        sc = self.cards[supplier]
        if not self.policy["rerouting"]:
            return
        if len(self.suppliers) < 2:
            # sole source: suspecting it changes nothing (no alternative), and cancelling would only add churn
            self.record(day, "suspect_ignored", f"{supplier} looks unavailable ({channel}) but is my only source")
            return
        fresh = sc.status == "up"
        sc.status = "down" if channel == "status" else "suspect"
        sc.suspect_until = day + (hold or self.policy["suspect_days"])
        if fresh:
            sc.detected_day, sc.channel = day, channel
            self.detections.append({"supplier": supplier, "day": day, "channel": channel})
            self.env.emit(day, "OUTAGE_DETECTED", supplier, 0, f"{self.key} now believes {supplier} is unavailable (via {channel})")
            self.record(day, "detected_outage", f"{supplier} believed unavailable via {channel}")
        for o in self.open_orders.values():
            if o.supplier == supplier and o.cancel_sent is None and not o.written_off and o.expected > 0 \
                    and o.received == 0:
                o.cancel_sent = day
                self.env.send("CANCEL", supplier, {"oid": o.oid}, day, self.policy["order_delay"])
                self.env.emit(day, "ORDER_CANCELLED", supplier, o.expected,
                              f"{self.key} cancels {o.oid}: {supplier} believed unavailable ({channel})")

    def _on_delivery(self, day: int, m: Message) -> None:
        b = m.body
        q = int(b["qty"])
        if b.get("returned"):
            self.inv += q                       # goods a customer refused come back to my stock
            self.ledger["returned"] += q
            return
        for bk in self._books():                                              # PC-55 bookkeeping
            bk.on_delivery(b["oid"], q)
        space = INF if not self.spec.storage_capacity else self.spec.storage_capacity - self.used_space()
        acc = max(0, min(q, space))
        ref = q - acc
        if self.spec.type == "manufacturer":
            self.raw += acc
        else:
            self.inv += acc
        seller = b["seller"]
        o = self.open_orders.get(b["oid"])
        sc = self.cards.get(seller)
        if o is not None:
            o.received += q
            if not o.first_delivered:
                o.first_delivered = True
                if sc is not None:
                    on_time = o.promised_delivery is None or day <= o.promised_delivery
                    if not o.late_flagged:
                        sc.observe(1.0 if on_time else 0.0)
                        self._log_obs(o, "delivery_on_time" if on_time else "delivery_late")
                    else:
                        self._log_obs(o, "skipped_delivery_after_overdue")      # the failure was already counted when the order went overdue
                    sc.observe_lead(day - o.placed)
        if sc is not None:
            sc.fails = 0
            if sc.status == "suspect":
                sc.status, sc.detected_day = "up", None
        self.env.emit(day, "SHIPMENT_RECEIVED", seller, acc, f"{acc} units arrived from {seller}"
                      + (f"; refused {ref} (storage full)" if ref else ""))
        if ref:
            self._sid += 1
            self.ledger["refused"] += ref
            self.env.handoff(Shipment(f"{self.key}<{seller}#{self._sid}", b["oid"], seller, self.key, ref, None,
                                      returned=True))
            self.env.emit(day, "DELIVERY_REFUSED", seller, ref, f"storage {self.used_space()}/{self.spec.storage_capacity}")

    # -- timeouts: the channels through which silent failures are discovered -------------------------
    def check_timeouts(self, day: int) -> None:
        p = self.policy
        for o in list(self.open_orders.values()):
            if o.written_off:
                continue
            sc = self.cards[o.supplier]
            if not o.acked and day > o.ack_deadline and not o.ack_missed:
                o.ack_missed = True
                sc.silent += 1
                sc.fails += 1
                sc.observe(0.0)
                self._log_obs(o, "ack_timeout")
                self.record(day, "ack_timeout", f"no ack for {o.oid} from {o.supplier} by day {o.ack_deadline}")
                self._mark_down(day, o.supplier, "timeout")
            if o.acked and o.accepted and o.promised_delivery is not None and not o.late_flagged \
                    and o.received < o.accepted and day > o.promised_delivery + p["overdue_grace"]:
                o.late_flagged = True
                sc.late += 1
                sc.fails += 1
                sc.observe(0.0)
                self._log_obs(o, "overdue")
                self.record(day, "overdue", f"{o.oid} from {o.supplier} overdue (promised day {o.promised_delivery})")
                if sc.fails >= 2:
                    self._mark_down(day, o.supplier, "overdue")
            if o.cancel_sent is not None and not o.cancel_acked and o.expected > 0 and \
                    day >= o.cancel_sent + p["order_delay"] + p["ack_delay"] + p["ack_timeout"]:
                for bk in self._books():                                      # PC-55 bookkeeping: units the buyer gives up on
                    bk.on_write_off(o.oid, o.expected)
                o.written_off = True
                self.env.emit(day, "ORDER_WRITTEN_OFF", o.supplier, o.expected,
                              f"{self.key} writes off {o.expected} units of {o.oid}: cancel never acknowledged")
                self.record(day, "write_off", f"{o.oid} written off")
        for oid in [k for k, o in self.open_orders.items() if o.expected == 0 and (o.acked or o.written_off)]:
            del self.open_orders[oid]

    # -- supplier selection ---------------------------------------------------------------------------
    def _lead_est(self, c: Contract, use: str = "score") -> float:
        """Believed lead time. `use` says where the estimate goes ("score": supplier ranking, "sizing": the replenishment horizon); the learned lead is used only where
        `learned_lead` allows it ("both" = the existing behaviour, always the default)."""
        sc = self.cards[c.partner]
        if self.policy["learning"] == "observed" and sc.n_lead and self.learned_lead in ("both", use):
            return sc.lead
        return c.lead_time + self.policy["order_delay"]

    def _log_obs(self, o: OpenOrder, kind: str) -> None:
        """PC-12 Stage A diagnostics: one reliability observation (or a skipped one) of order `o`. Recording only; a no-op unless a study asked for it."""
        if not self.diag:
            return
        rec = self.obs_log.setdefault(o.oid, {"supplier": o.supplier, "qty": o.qty, "obs": [], "skipped": 0, "detail": {}})
        if kind.startswith("skipped"):
            rec["skipped"] += 1
        else:
            rec["obs"].append(kind)
        rec["detail"][kind] = {"accepted": o.accepted, "received": o.received, "promised": o.promised_delivery}

    def candidates(self, day: int) -> list[Contract]:
        out = []
        for c in self.suppliers:
            sc = self.cards[c.partner]
            if self.policy["rerouting"]:
                if sc.status == "down":
                    if day >= sc.suspect_until:
                        sc.status, sc.detected_day = "up", None
                    else:
                        continue
                elif sc.status == "suspect":
                    if day < sc.suspect_until:
                        continue
                    sc.status, sc.detected_day = "up", None
            if self.retry_after.get(c.partner, -1) > day:
                continue
            out.append(c)
        return out

    def rank_rows(self, cands: list[Contract]) -> list[Row]:
        """Score every candidate with THIS agent's weights, from its own scorecards and the catalogue only. Best first.
        With the `shared` weights and primary/backup sourcing this is exactly the pre-PC-10 ranking (same arithmetic, same key tie-break)."""
        p = self.policy
        w = p["weights"]
        leads = {c.partner: self._lead_est(c, "score") for c in cands}
        costs = {c.partner: c.price + c.lane_cost for c in cands}
        lmin, cmin = min(leads.values()), (min(costs.values()) or 1e-9)
        rows = []
        for c in cands:
            sc = self.cards[c.partner]
            if p["learning"] == "observed":
                rel, fill = sc.rel, sc.fill
            else:
                rel = c.advertised_reliability if c.advertised_reliability is not None else p["prior_reliability"]
                fill = 1.0
            score = (w["rel"] * rel + w["lead"] * lmin / max(leads[c.partner], 1e-9)
                     + w["cost"] * (cmin / costs[c.partner] if costs[c.partner] > 0 else 1.0) + w["fill"] * fill)
            risk = min(1.0, max(0.0, (1.0 - rel) + 0.08 * min(sc.fails, 3) + 0.3 * (sc.late / max(sc.orders, 1))))
            if w["risk"]:
                score -= w["risk"] * risk
            rows.append(Row(c.partner, score, rel, fill, leads[c.partner], costs[c.partner], sc.capacity_hint, risk,
                            {"rel": round(rel, 3), "lead": round(lmin / max(leads[c.partner], 1e-9), 3),
                             "cost": round(cmin / costs[c.partner] if costs[c.partner] > 0 else 1.0, 3), "fill": round(fill, 3), "risk": round(risk, 3)}))
        legacy = p["selection_profile"] == "shared" and p["sourcing"] == "primary_backup" and p["decision_policy_version"] == "1.0.0"
        rows.sort(key=(lambda r: (-r.score, r.partner)) if legacy else (lambda r: (-round(r.score, 9), tie_order(self.key, r.partner))))
        return rows

    def rank(self, cands: list[Contract]) -> list[tuple[float, Contract, str]]:
        by = {c.partner: c for c in cands}
        return [(r.score, by[r.partner], f"{r.partner}={r.score:.2f}[rel {r.rel:.2f}, lead {r.lead:.1f}, fill {r.fill:.2f}]") for r in self.rank_rows(cands)]

    def _decision_detail(self, day: int, why: str, rows: list[Row], excluded: list[dict], rejected: dict[str, str], lines: list[dict],
                         need: int, f: float, pos: float, free: int | None) -> dict[str, Any]:
        """The structured trace of one sourcing decision. Built from the very values the decision used (never reconstructed afterwards)."""
        p = self.policy
        chosen = {l["supplier"]: l for l in lines}
        alts = [{"supplier": r.partner, "score": round(r.score, 3), "parts": r.parts, "landed_cost": round(r.landed, 3), "lead_estimate": round(r.lead, 2),
                 "believed_reliability": round(r.rel, 3), "known_capacity": None if not r.hint else int(r.hint),
                 "selected": r.partner in chosen, "qty": chosen.get(r.partner, {}).get("qty", 0),
                 "rejected_because": None if r.partner in chosen else rejected.get(r.partner, "not selected")} for r in rows] + excluded
        placed = sum(l["qty"] for l in lines)
        best = rows[0] if rows else None
        avg_cost = (sum(l["qty"] * next(r.landed for r in rows if r.partner == l["supplier"]) for l in lines) / placed) if placed else None
        exp_rate = (sum(l["qty"] * next(r.rel for r in rows if r.partner == l["supplier"]) for l in lines) / placed) if placed else None
        return {"agent": self.key, "type": self.spec.type, "decision": "source",
                "observations": {"day": day, "position": round(pos, 1), "on_hand": self.inv, "inbound": self.inbound(), "backlog": self.backlog,
                                 "forecast_per_day": round(f, 2), "need_units": need, "storage_free": free},
                "beliefs": {c.partner: {"reliability": round(self.cards[c.partner].rel, 3), "fill": round(self.cards[c.partner].fill, 3),
                                        "status": self.cards[c.partner].status, "fails": self.cards[c.partner].fails,
                                        "rejects": self.cards[c.partner].rejects, "late": self.cards[c.partner].late,
                                        "lead_estimate": round(self._lead_est(c), 2)} for c in self.suppliers},
                "objective": {"profile": p["selection_profile"], "weights": {k: round(v, 3) for k, v in p["weights"].items()}, "sourcing": p["sourcing"],
                              "priorities": (ROLES.get(self.spec.type) or {}).get("priorities"), "policy_version": p["decision_policy_version"]},
                "constraints": {"storage_free": free, "max_share": p["max_share"] if p["sourcing"] == "diversified" else None,
                                "max_suppliers": p["max_suppliers"] if p["sourcing"] == "diversified" else None,
                                "min_reliability": p["min_reliability"] if p["sourcing"] == "diversified" else None,
                                "max_cost_premium": p["max_cost_premium"] if p["sourcing"] == "diversified" else None,
                                "known_capacity": {r.partner: int(r.hint) for r in rows if r.hint}},
                "alternatives": alts, "selected": lines, "reason": why,
                "state_change": {"position_before": round(pos, 1), "units_ordered": placed, "position_after": round(pos + placed / self.bom, 1),
                                 "expected_delivery_rate": None if exp_rate is None else round(exp_rate, 3),
                                 "expected_landed_unit_cost": None if avg_cost is None else round(avg_cost, 3),
                                 "extra_unit_cost_vs_best_scored": None if (avg_cost is None or best is None) else round(avg_cost - best.landed, 3)}}

    # -- replenishment ----------------------------------------------------------------------------------
    def plan(self, day: int, lead: float) -> tuple[float, str]:
        sp, p = self.spec, self.policy
        pos = self.position()
        hist = list(self.demand_hist)[-p["forecast_window"]:]
        if p["replenishment"] == "base_stock" and (len(hist) >= 3 or (sp.type == "retailer" and sp.demand_mean > 0)):
            if len(hist) >= 3:
                f = sum(hist) / len(hist)
                sigma = math.sqrt(sum((x - f) ** 2 for x in hist) / len(hist))     # population std, plain floats
            else:
                f, sigma = sp.demand_mean, math.sqrt(sp.demand_mean)
            horizon = lead + 1.0
            target = max(f * horizon + sp.service_level_z * sigma * math.sqrt(horizon), 2 * f)
            if sp.storage_capacity:
                target = min(target, 0.95 * sp.storage_capacity)
            gap = target - pos
            if gap <= 0:
                return 0.0, f"base-stock: position {pos:.0f} >= target {target:.0f} (forecast {f:.1f}/d, sigma {sigma:.1f}, lead {lead:.1f}d)"
            qty = f + gap / p["smoothing_days"]
            return qty, (f"base-stock: position {pos:.0f} < target {target:.0f} (forecast {f:.1f}/d, sigma {sigma:.1f}, "
                         f"lead {lead:.1f}d); order f + gap/{p['smoothing_days']:g}")
        # (s,S): used by the legacy comparison policy and while there is no demand history yet
        if pos <= sp.reorder_point:
            return float(sp.order_up_to - pos), f"(s,S): position {pos:.0f} <= s={sp.reorder_point}; order up to S={sp.order_up_to}"
        return 0.0, f"(s,S): position {pos:.0f} > s={sp.reorder_point}"

    def procure(self, day: int) -> None:
        self.check_timeouts(day)
        if self.policy["learning"] == "observed" and self.policy["forget_rate"]:
            for sc in self.cards.values():        # old failures fade unless the supplier is currently suspect
                if sc.status == "up":
                    sc.rel += self.policy["forget_rate"] * (self.policy["prior_reliability"] - sc.rel)
                    sc.fill += self.policy["forget_rate"] * (1.0 - sc.fill)      # optimistic prior on fill
        cands = self.candidates(day)
        lead = (statistics.fmean(self._lead_est(c, "sizing") for c in cands) if cands else
                (statistics.fmean(self._lead_est(c, "sizing") for c in self.suppliers) if self.suppliers else 2.0))
        qty, why = self.plan(day, lead)
        hist = list(self.demand_hist)[-self.policy["forecast_window"]:]
        f = statistics.fmean(hist) if hist else (self.spec.demand_mean or 1.0)
        if qty < max(1.0, 0.2 * f):
            return
        qty_raw = qty * self.bom
        if self.spec.storage_capacity:
            free = self.spec.storage_capacity - (self.used_space() + self.inbound())
            qty_raw = min(qty_raw, free)
        remaining = int(math.ceil(qty_raw - 1e-9)) if qty_raw >= 1 else 0
        if remaining < 1:
            return
        if not cands:
            if not self.blocked:
                self.blocked = True
                self.env.emit(day, "ORDER_BLOCKED", None, remaining, f"needs {remaining} but no source believed available")
                self.record(day, "blocked", "no available source",
                        {"agent": self.key, "type": self.spec.type, "decision": "source", "observations": {"day": day, "need_units": remaining, "position": round(self.position(), 1)},
                         "beliefs": {c.partner: {"status": self.cards[c.partner].status, "suspect_until": self.cards[c.partner].suspect_until} for c in self.suppliers},
                         "alternatives": [{"supplier": c.partner, "selected": False, "rejected_because": f"believed {self.cards[c.partner].status}"} for c in self.suppliers],
                         "selected": [], "reason": "no supplier is believed available", "state_change": {"units_ordered": 0}})
            return
        self.blocked = False
        rows = self.rank_rows(cands)
        table = ", ".join(f"{r.partner}={r.score:.2f}[rel {r.rel:.2f}, lead {r.lead:.1f}, fill {r.fill:.2f}]" for r in rows)
        urgency = round(self.inv / max(f, 1.0), 2)
        free = None if not self.spec.storage_capacity else self.spec.storage_capacity - (self.used_space() + self.inbound())
        pos = self.position()
        excluded = []
        for c in self.suppliers:
            if c.partner not in {r.partner for r in rows}:
                sc = self.cards[c.partner]
                until = f" until day {sc.suspect_until}" if sc.status in ("suspect", "down") else ""
                excluded.append({"supplier": c.partner, "selected": False, "qty": 0,
                                 "rejected_because": (f"believed {sc.status}{until}" if sc.status != "up" else f"retry pause until day {self.retry_after.get(c.partner)}")})
        p = self.policy
        if p["sourcing"] == "primary_backup":
            lines, rejected, left = [], {}, remaining
            for r in rows[:2]:                                     # the pre-PC-10 rule: all to the best, the next only takes what a known capacity limit leaves
                q = left if not r.hint else min(left, int(r.hint))
                if q < 1:
                    rejected[r.partner] = "not needed" if left < 1 else "known capacity exhausted"
                    continue
                lines.append({"supplier": r.partner, "qty": q, "share": round(q / remaining, 3)})
                left -= q
                if left < 1:
                    break
            for r in rows[2:]:
                rejected[r.partner] = "backup only: ranked below the top two"
            for r in rows[:2]:
                rejected.setdefault(r.partner, "backup not needed: the best supplier takes the whole order")
        else:
            lines, rejected = allocate(remaining, rows, p["sourcing"], p)
        detail = self._decision_detail(day, why, rows, excluded, rejected, lines, remaining, f, pos, free)
        first = True
        slices = self.intents.place(day, [(l["supplier"], int(l["qty"])) for l in lines])      # PC-55: which units are a fresh requirement, which re-cover unmet units
        alt_slices: dict[str, list] = {}
        for name, bk in self.alt_intents.items():                                               # PC-59: the same decision attributed under the alternative conventions (read-only)
            cap = None
            if bk.convention == "pending_aware" and bk.pool_units() > 0:
                cap = self._shortfall_part(day, lead, qty, bk.pool_units())
            alt_slices[name] = bk.place(day, [(l["supplier"], int(l["qty"])) for l in lines], recovery_cap=cap)
        for li, l in enumerate(lines):
            self._oid += 1
            oid = f"{self.key}-{day}-{self._oid}"
            c_name, q = l["supplier"], l["qty"]
            self.open_orders[oid] = OpenOrder(oid, c_name, q, day,
                                              day + self.policy["order_delay"] + self.policy["ack_delay"] + self.policy["ack_timeout"])
            self.intents.add_order(oid, c_name, int(q), slices[li])
            for name, bk in self.alt_intents.items():
                bk.add_order(oid, c_name, int(q), alt_slices[name][li])
            self.env.send("ORDER", c_name, {"oid": oid, "qty": q, "urgency": urgency, "serves": slices[li]}, day, self.policy["order_delay"])
            self.ordered_units[c_name] += q
            self.env.emit(day, "ORDER_PLACED", c_name, q, f"{why}; sources [{table}] -> {c_name}")
            self.record(day, "order", f"{q} from {c_name}: {why}", detail if first else None)
            if self.last_source and self.last_source != c_name and first:
                self.switch_count += 1
                self.env.emit(day, "SUPPLIER_SWITCH", c_name, 0, f"{self.key} switches primary source {self.last_source} -> {c_name}")
                self.record(day, "switch", f"{self.last_source} -> {c_name}")
            if first:
                self.last_source = c_name
            first = False

    def buyer_summary(self) -> dict[str, Any]:
        return {"sourcing": {"ordered_units": dict(self.ordered_units), "switches": self.switch_count},
                "beliefs": {k: {"reliability": round(c.rel, 3), "fill": round(c.fill, 3),
                                "lead": round(c.lead, 2) if c.n_lead else None, "status": c.status,
                                "orders": c.orders, "late": c.late, "rejects": c.rejects, "silent": c.silent}
                            for k, c in self.cards.items()},
                "detections": list(self.detections)}


# ---------------------------------------------------------------------------------------------------
class Trader(Agent, Buyer):
    """Stock-holding node that both buys and sells (manufacturer, warehouse, distributor)."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._init_buyer()
        self.demand_today = 0
        self.produced_total = 0        # manufacturer: finished units made so far
        self.raw_used_total = 0        # manufacturer: raw units consumed so far (== ceil(bom x produced_total), see production.py)

    def available_to_promise(self, day: int) -> int:
        return int(max(0.0, self.position()))

    def promise_ship(self, day: int, qty: int) -> int:
        if self.inv >= self.backlog + qty:
            return day
        c = self.suppliers[0] if self.suppliers else None
        est = max((self._lead_est(c, "promise") for c in self.suppliers), default=2.0)       # a third use of the learned lead (delivery promises): allowed only under learned_lead == "both"
        return day + int(math.ceil(est))

    def step(self, day: int, inbox: list[Message]) -> None:
        self.demand_today = 0
        for m in inbox:
            if m.kind == "ORDER":
                self.handle_order(day, m)
            elif m.kind == "CANCEL":
                self.handle_cancel(day, m)
            elif m.kind == "DELIVERY_CONFIRM":
                self.handle_confirm(day, m)
            else:
                self.buyer_inbox(day, m)
        if self.demand_today > 0 or self.demand_hist:      # ignore the empty days before first orders arrive
            self.demand_hist.append(self.demand_today)
        self.produce(day)
        self.procure(day)
        self.fulfil(day)

    def produce(self, day: int) -> None:
        pass

    def summary(self) -> dict[str, Any]:
        return {**super().summary(), **self.buyer_summary(), "storage_capacity": self.spec.storage_capacity}


class Manufacturer(Trader):
    kind = "manufacturer"

    def produce(self, day: int) -> None:
        q, need = plan_production(self.raw, self.produced_total, self.raw_used_total, self.spec.bom_ratio, self.capacity_today(day))
        if q > 0:
            self.raw -= need
            self.inv += q
            self.produced_total += q
            self.raw_used_total += need
            self.env.emit(day, "PRODUCTION", None, q, f"converted raw material into {q} finished units")
            self.record(day, "produce", f"{q} units")


class Warehouse(Trader):
    kind = "warehouse"
    alloc_default = "fair_share"


class Distributor(Trader):
    kind = "distributor"
    alloc_default = "needs_first"


class Retailer(Agent, Buyer):
    kind = "retailer"

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._init_buyer()
        self.today = {"demand": 0, "served": 0, "lost": 0}

    def step(self, day: int, inbox: list[Message]) -> None:
        for m in inbox:
            self.buyer_inbox(day, m)
        mult = self.env.condition(day).demand_mult
        d = poisson_ppf(self.spec.demand_mean * mult, self.env.uniform("demand", day))
        served = min(d, self.inv)
        self.inv -= served
        lost = d - served
        self.today = {"demand": d, "served": served, "lost": lost}
        self.ledger["demand"] += d
        self.ledger["served"] += served
        self.ledger["lost"] += lost
        self.demand_hist.append(d)        # retailer sees turned-away customers, so demand is not censored
        if lost:
            self.env.emit(day, "STOCKOUT", None, lost, f"demand {d} (x{mult:g}) exceeded stock {served}; {lost} sales lost")
        self.procure(day)

    def summary(self) -> dict[str, Any]:
        return {**super().summary(), **self.buyer_summary(), "storage_capacity": self.spec.storage_capacity}


# ---------------------------------------------------------------------------------------------------
class Logistics:
    """The carrier. Owns goods in transit; the only agent that can see transport conditions on its lanes."""
    kind = "logistics"
    key = "LOGISTICS"

    def __init__(self, lanes: dict[tuple[str, str], tuple[int, float, int]], policy: dict[str, Any], env: AgentEnv):
        self.lanes, self.policy, self.env = lanes, policy, env       # lane -> (lead, unit cost, capacity)
        self.pending: dict[tuple[str, str], list[Shipment]] = {l: [] for l in lanes}
        self.moving: dict[int, list[tuple[Shipment, int]]] = {}
        self.history: deque = deque(maxlen=1000)
        self.decisions: Counter = Counter()
        self.costs = {"transport": 0.0, "expedite": 0.0}
        self.delivered: list[dict[str, Any]] = []
        self.lane_delay_seen: dict[tuple[str, str], float] = {}
        self._pending_handoffs: list[Shipment] = []
        self._n = 0

    def receive_handoff(self, sh: Shipment) -> None:
        self._pending_handoffs.append(sh)

    def units_in_system(self) -> int:
        return (sum(s.qty for lst in self.pending.values() for s in lst)
                + sum(s.qty for lst in self.moving.values() for s, _ in lst)
                + sum(s.qty for s in self._pending_handoffs))

    def arrivals(self, day: int) -> list[Message]:
        out = []
        for sh, eta in self.moving.pop(day, []):
            self._n += 1
            out.append(Message("DELIVERY", self.key, sh.seller if sh.returned else sh.buyer, day - 1, day,
                               {"sid": sh.sid, "oid": sh.oid, "qty": sh.qty, "returned": sh.returned,
                                "seller": sh.seller, "buyer": sh.buyer}))
            if not sh.returned:
                self.env.send("DELIVERY_CONFIRM", sh.seller, {"oid": sh.oid, "qty": sh.qty, "day": day,
                                                              "promised": sh.deadline}, day, 1)
                self.delivered.append({"seller": sh.seller, "buyer": sh.buyer, "qty": sh.qty, "day": day,
                                       "promised": sh.deadline,
                                       "on_time": sh.deadline is None or day <= sh.deadline})
        return out

    def step(self, day: int) -> None:
        for sh in sorted(self._pending_handoffs, key=lambda s: (s.lane, s.sid)):
            self.pending[sh.lane].append(sh)
        self._pending_handoffs = []
        for lane in sorted(self.pending):
            queue = self.pending[lane]
            if not queue:
                continue
            lead, cost, cap = self.lanes[lane]
            delay = self.env.lane_delay(lane, day)
            self.lane_delay_seen[lane] = delay
            used, rest = 0, []
            for sh in queue:
                q = min(sh.qty, cap - used)
                if q <= 0:
                    rest.append(sh)
                    continue
                part = sh if q == sh.qty else Shipment(sh.sid + "'", sh.oid, sh.seller, sh.buyer, q, sh.deadline, sh.returned)
                if q < sh.qty:
                    rest.append(Shipment(sh.sid, sh.oid, sh.seller, sh.buyer, sh.qty - q, sh.deadline, sh.returned))
                used += q
                self._dispatch(day, part, lead, cost, delay)
            self.pending[lane] = rest

    def _dispatch(self, day: int, sh: Shipment, lead: int, cost: float, delay: int) -> None:
        std_eta = day + lead + delay
        eta, mult, mode = std_eta, 1.0, "standard"
        if self.policy["expedite"] and not sh.returned and sh.deadline is not None and std_eta > sh.deadline:
            exp_eta = day + max(1, math.ceil(lead / 2)) + delay
            if exp_eta < std_eta:
                eta, mult, mode = exp_eta, 2.0, "expedite"
        self.costs["transport"] += sh.qty * cost
        if mult > 1.0:
            self.costs["expedite"] += sh.qty * cost * (mult - 1.0)
        self.moving.setdefault(eta, []).append((sh, eta))
        self.decisions[mode] += 1
        why = f"{sh.qty} units {sh.seller}->{sh.buyer}: {mode}, ETA day {eta} (lane lead {lead}d, delay +{delay}d)"
        self.history.append((day, mode, why))
        self.env.emit(day, "SHIPMENT_SENT", sh.seller if sh.returned else sh.buyer, sh.qty,
                      ("RETURN " if sh.returned else "") + why, node=sh.buyer if sh.returned else sh.seller)
        if mode == "expedite":
            self.env.emit(day, "EXPEDITED", sh.buyer, sh.qty, f"standard ETA {std_eta} misses promised day {sh.deadline}; expedite ETA {eta}", node=sh.seller)
        if not sh.returned:
            self.env.send("SHIP_NOTICE", sh.buyer, {"oid": sh.oid, "qty": sh.qty, "eta": eta, "seller": sh.seller}, day, 1)
            if sh.deadline is not None and eta > sh.deadline:
                self.env.send("DELAY_NOTICE", sh.buyer, {"oid": sh.oid, "eta": eta, "seller": sh.seller,
                                                       "reason": f"+{delay}d transport delay"}, day, 1)

    def summary(self) -> dict[str, Any]:
        return {"type": "logistics", "decisions": dict(self.decisions), "costs": {k: round(v, 2) for k, v in self.costs.items()},
                "lane_delay_seen": {f"{a}->{b}": d for (a, b), d in self.lane_delay_seen.items() if d},
                "recent": [{"day": d, "kind": k, "reason": r} for d, k, r in list(self.history)[-5:]]}
