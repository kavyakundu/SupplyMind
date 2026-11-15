"""Plain data models for the simulation engine (no web / DB dependencies)."""
from __future__ import annotations

import re
from dataclasses import dataclass, fields, asdict
from typing import Any

NODE_TYPES = ("supplier", "manufacturer", "warehouse", "distributor", "retailer")
TIER = {t: i for i, t in enumerate(NODE_TYPES)}
DISRUPTION_TYPES = ("supplier_outage", "demand_spike", "transport_delay", "capacity_loss")


def _pick(cls, d: dict[str, Any]):
    names = {f.name for f in fields(cls)}
    return cls(**{k: v for k, v in d.items() if k in names})


@dataclass
class NodeSpec:
    key: str
    name: str
    type: str
    capacity: int = 1000            # max units shipped (or produced) per day
    initial_inventory: int = 0
    reorder_point: int = 0          # s
    order_up_to: int = 0            # S
    reliability: float = 1.0        # supplier: probability a shipment leaves on schedule
    unit_cost: float = 0.0          # supplier: price per unit
    holding_cost: float = 0.1       # per unit per day
    demand_mean: float = 0.0        # retailer: mean daily demand
    stockout_penalty: float = 5.0   # retailer: cost per lost unit
    bom_ratio: float = 1.0          # manufacturer: raw units per finished unit
    # --- agent engine ---
    storage_capacity: int = 0       # max units on hand (raw + finished); 0 = unlimited (legacy engine ignores)
    unit_price: float = 0.0         # retailer: selling price per unit (revenue / profit metrics)
    advertised_reliability: float | None = None   # supplier: catalogue claim buyers may trust (None = no claim)
    service_level_z: float = 1.65   # buyer: safety-stock z-score (1.65 ~ 95%)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "NodeSpec":
        return _pick(cls, d)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class LaneSpec:
    source: str
    target: str
    lead_time: int = 2
    unit_cost: float = 0.5          # transport cost per unit
    capacity: int = 10_000          # max units per day on this lane

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "LaneSpec":
        return _pick(cls, d)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Disruption:
    type: str
    start: int
    duration: int
    target: str | None = None       # node key; None = all applicable
    magnitude: float = 1.0          # spike multiplier / delay days / remaining capacity fraction
                                    # (outage: fraction of capacity lost, 1.0 = complete outage)
    ramp: int = 0                   # agent engine: days to ramp severity up at start and down at the end

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Disruption":
        return _pick(cls, d)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def active(self, day: int) -> bool:
        return self.start <= day < self.start + self.duration

    def severity(self, day: int) -> float:
        """0..1 intensity on `day`; linear ramp over `ramp` days at both ends (1.0 everywhere if ramp == 0)."""
        if not self.active(day):
            return 0.0
        if self.ramp <= 0:
            return 1.0
        up = (day - self.start + 1) / (self.ramp + 1)
        down = (self.start + self.duration - day) / (self.ramp + 1)
        return max(0.0, min(1.0, up, down))


KEY_PATTERN = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")

# Issue stages (errors only). They decide what an error blocks:
#   structure     - the network is internally inconsistent; it can never be saved or run
#   completeness  - the network is unfinished (e.g. a node nobody supplies); blocks saving unless drafts are allowed,
#                   and always blocks running
#   readiness     - structurally fine but pointless to simulate (no supplier / no demand); saved freely, blocks running
STAGES = ("structure", "completeness", "readiness")

_NONNEG_NODE_FIELDS = ("capacity", "initial_inventory", "reorder_point", "order_up_to", "unit_cost", "holding_cost",
                       "demand_mean", "stockout_penalty", "unit_price", "storage_capacity", "service_level_z")


@dataclass
class Issue:
    """One validation finding, located on a node, a lane and/or a field so a UI can point at it."""
    severity: str                              # "error" | "warning"
    code: str
    message: str
    stage: str | None = None                   # errors only: one of STAGES
    node: str | None = None
    lane: tuple[str, str] | None = None
    field: str | None = None

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["lane"] = list(self.lane) if self.lane else None
        return d


def validate_network_issues(nodes: list[NodeSpec], lanes: list[LaneSpec]) -> list[Issue]:
    """Structured validation. Errors carry a stage; warnings never block anything. Unusual but workable structures
    (direct supplier->retailer lanes, multi-sourcing, bottleneck lanes) are deliberately NOT reported."""
    out: list[Issue] = []

    def err(code, msg, stage="structure", **kw):
        out.append(Issue("error", code, msg, stage, **kw))

    def warn(code, msg, **kw):
        out.append(Issue("warning", code, msg, None, **kw))

    by_key: dict[str, NodeSpec] = {}
    for n in nodes:
        if not n.key or len(n.key) > 40:
            err("bad_key", f"node key {n.key!r} must be 1-40 characters", node=n.key, field="key")
        if n.key in by_key:
            err("duplicate_key", f"duplicate node key '{n.key}'", node=n.key, field="key")
        by_key[n.key] = n
        if n.type not in TIER:
            err("unknown_type", f"node '{n.key}' has unknown type '{n.type}'", node=n.key, field="type")
        if n.order_up_to < n.reorder_point:
            err("bad_policy", f"node '{n.key}': order_up_to must be >= reorder_point", node=n.key, field="order_up_to")
        if n.storage_capacity < 0:
            err("bad_storage", f"node '{n.key}': storage_capacity must be >= 0 (0 = unlimited)", node=n.key,
                field="storage_capacity")
        if n.storage_capacity and n.initial_inventory > n.storage_capacity:
            err("storage_below_initial",
                f"node '{n.key}': initial_inventory {n.initial_inventory} exceeds storage_capacity {n.storage_capacity}",
                node=n.key, field="initial_inventory")
        for f in _NONNEG_NODE_FIELDS:
            if f != "storage_capacity" and getattr(n, f) < 0:
                err("invalid_value", f"node '{n.key}': {f} must be >= 0", node=n.key, field=f)
        for f in ("reliability", "advertised_reliability"):
            v = getattr(n, f)
            if v is not None and not 0 <= v <= 1:
                err("invalid_value", f"node '{n.key}': {f} must be between 0 and 1", node=n.key, field=f)
        if n.bom_ratio <= 0:
            err("invalid_value", f"node '{n.key}': bom_ratio must be > 0", node=n.key, field="bom_ratio")

    has_in: set[str] = set()
    seen_pairs: set[tuple[str, str]] = set()
    valid_lanes: list[LaneSpec] = []
    for ln in lanes:
        pair = (ln.source, ln.target)
        s, t = by_key.get(ln.source), by_key.get(ln.target)
        if s is None or t is None:
            err("unknown_endpoint", f"lane {ln.source}->{ln.target} references an unknown node", lane=pair)
            continue
        if s.type in TIER and t.type in TIER and TIER[s.type] >= TIER[t.type]:
            err("lane_direction", f"lane {ln.source}->{ln.target} must flow downstream ({s.type} -> {t.type} is invalid)",
                lane=pair)
        if ln.lead_time < 1:
            err("bad_lead_time", f"lane {ln.source}->{ln.target}: lead_time must be >= 1", lane=pair, field="lead_time")
        if ln.capacity < 1:
            err("invalid_value", f"lane {ln.source}->{ln.target}: capacity must be >= 1", lane=pair, field="capacity")
        if ln.unit_cost < 0:
            err("invalid_value", f"lane {ln.source}->{ln.target}: unit_cost must be >= 0", lane=pair, field="unit_cost")
        if pair in seen_pairs:
            # both engines keep only one lane per pair in some code paths, which silently changes results
            err("duplicate_lane", f"duplicate lane {ln.source}->{ln.target}: only one lane per pair of nodes is allowed",
                lane=pair)
        seen_pairs.add(pair)
        has_in.add(ln.target)
        valid_lanes.append(ln)
    for n in nodes:
        if n.type in TIER and n.type != "supplier" and n.key not in has_in:
            err("no_upstream", f"node '{n.key}' ({n.type}) has no upstream lane", stage="completeness", node=n.key)

    # ---- readiness: what a simulation needs in order to mean anything
    if not any(n.type == "supplier" for n in nodes):
        err("no_supplier", "the network has no supplier: nothing can be produced or shipped", stage="readiness")
    if not any(n.type == "retailer" and n.demand_mean > 0 for n in nodes):
        err("no_demand", "the network has no retailer with positive demand (demand_mean > 0): there is nothing to simulate",
            stage="readiness")

    # ---- warnings (never block)
    outbound = {ln.source for ln in valid_lanes}
    children: dict[str, list[str]] = {}
    for ln in valid_lanes:
        children.setdefault(ln.source, []).append(ln.target)
    reached = {n.key for n in nodes if n.type == "supplier"}
    frontier = list(reached)
    while frontier:
        for c in children.get(frontier.pop(), []):
            if c not in reached:
                reached.add(c)
                frontier.append(c)
    inbound_count: dict[str, int] = {}
    for ln in valid_lanes:
        inbound_count[ln.target] = inbound_count.get(ln.target, 0) + 1
    for n in nodes:
        if n.key and not KEY_PATTERN.match(n.key):
            warn("unusual_key", f"node key '{n.key}' should start with a letter and use only letters, digits and '_'",
                 node=n.key, field="key")
        if n.type not in TIER:
            continue
        if n.type != "retailer" and n.key not in outbound:
            warn("no_downstream", f"node '{n.key}' has no outbound lane: nothing it holds or makes can reach a customer",
                 node=n.key)
        if n.type != "supplier" and n.key in has_in and n.key not in reached:
            warn("no_supply_path", f"node '{n.key}' cannot be reached from any supplier and will never receive stock",
                 node=n.key)
        if n.type == "retailer" and n.demand_mean == 0:
            warn("zero_demand", f"retailer '{n.key}' has demand_mean 0 and will never sell anything", node=n.key,
                 field="demand_mean")
        if n.type != "supplier" and n.reorder_point == 0 and n.order_up_to == 0:
            warn("no_stock_policy", f"node '{n.key}' has no (s,S) inventory policy (reorder_point and order_up_to are 0)",
                 node=n.key, field="order_up_to")
        if n.storage_capacity and n.order_up_to and n.storage_capacity < n.order_up_to:
            warn("storage_below_policy",
                 f"node '{n.key}': storage_capacity {n.storage_capacity} is below order_up_to {n.order_up_to}, so the "
                 "policy can never be reached", node=n.key, field="storage_capacity")
        if n.type == "manufacturer" and inbound_count.get(n.key, 0) == 1:
            warn("single_source", f"manufacturer '{n.key}' has a single supplier: an outage there starves everything "
                                  "downstream", node=n.key)
    return out


def blocking(issues: list[Issue], *, for_save: bool, allow_incomplete: bool = False) -> list[Issue]:
    """Errors that stop saving (for_save) or running (not for_save)."""
    if for_save:
        stages = {"structure"} if allow_incomplete else {"structure", "completeness"}
    else:
        stages = set(STAGES)
    return [i for i in issues if i.severity == "error" and i.stage in stages]


def is_ready(issues: list[Issue]) -> bool:
    """True when a simulation may be run: no errors of any stage."""
    return not any(i.severity == "error" for i in issues)


def validate_network(nodes: list[NodeSpec], lanes: list[LaneSpec]) -> list[str]:
    """Error messages that make a network unusable by the engines (structure + completeness). Kept as the stable,
    string-based API used by both engines; readiness (no supplier / no demand) is enforced by the API layer."""
    return [i.message for i in validate_network_issues(nodes, lanes)
            if i.severity == "error" and i.stage in ("structure", "completeness")]


def validate_disruptions(nodes: list[NodeSpec], disruptions: list[Disruption]) -> list[str]:
    """Reject disruptions that would silently do nothing (wrong target type, bad magnitude)."""
    errs: list[str] = []
    by_key = {n.key: n for n in nodes}
    for i, d in enumerate(disruptions):
        tag = f"disruption #{i + 1} ({d.type})"
        if d.type not in DISRUPTION_TYPES:
            errs.append(f"{tag}: unknown type")
            continue
        if d.start < 0 or d.duration < 1:
            errs.append(f"{tag}: start must be >= 0 and duration >= 1")
        if d.ramp < 0:
            errs.append(f"{tag}: ramp must be >= 0")
        if d.type == "supplier_outage" and not 0 <= d.magnitude <= 1:
            errs.append(f"{tag}: magnitude (fraction of capacity lost) must be between 0 and 1")
        if d.target is not None and d.target not in by_key:
            errs.append(f"{tag}: target '{d.target}' is not a node")
            continue
        t = by_key[d.target].type if d.target else None
        if d.type == "supplier_outage" and t not in (None, "supplier"):
            errs.append(f"{tag}: target must be a supplier (or empty for all suppliers), got {t}")
        if d.type == "demand_spike" and t not in (None, "retailer"):
            errs.append(f"{tag}: target must be a retailer (or empty for all retailers), got {t}")
        if d.type == "demand_spike" and d.magnitude < 0:
            errs.append(f"{tag}: magnitude (demand multiplier) must be >= 0")
        if d.type == "transport_delay" and d.magnitude < 0:
            errs.append(f"{tag}: magnitude (extra days) must be >= 0")
        if d.type == "capacity_loss" and not 0 <= d.magnitude <= 1:
            errs.append(f"{tag}: magnitude (remaining capacity fraction) must be between 0 and 1")
    return errs


LEGACY_PARALLEL_CODE = "legacy_parallel_nodes"


def legacy_engine_warnings(nodes: list[NodeSpec], lanes: list[LaneSpec]) -> list[dict[str, Any]]:
    """PC-36. Warnings that apply only when the LEGACY engine runs this network.

    The legacy engine sends each order, in full, to the best-ranked source (score on reliability, lead time and cost; ties broken
    by the lowest node key) and never looks at the seller's capacity or backlog. When a buyer can choose between several sellers of
    the same tier ("parallel nodes"), the engine therefore uses one of them and leaves the others idle. One warning per such tier.
    """
    by_key = {n.key: n for n in nodes}
    sellers: dict[str, set[str]] = {}          # tier -> parallel sellers that some buyer can choose between
    buyers: dict[str, set[str]] = {}
    inbound: dict[str, list[str]] = {}
    for l in lanes:
        inbound.setdefault(l.target, []).append(l.source)
    for buyer, srcs in inbound.items():
        tiers: dict[str, list[str]] = {}
        for src in srcs:
            if src in by_key:
                tiers.setdefault(by_key[src].type, []).append(src)
        for tier, group in tiers.items():
            if len(group) >= 2:
                sellers.setdefault(tier, set()).update(group)
                buyers.setdefault(tier, set()).add(buyer)
    out = []
    for tier in NODE_TYPES:
        if tier not in sellers:
            continue
        s, b = sorted(sellers[tier]), sorted(buyers[tier])

        def show(ks):
            return ", ".join(ks[:6]) + (f" and {len(ks) - 6} more" if len(ks) > 6 else "")

        out.append({"code": LEGACY_PARALLEL_CODE, "tier": tier, "nodes": s, "buyers": b, "message": (
            f"legacy engine: {len(s)} parallel {tier} nodes ({show(s)}) can supply {show(b)}. The legacy engine sends every order of a "
            f"buyer to a single best-ranked source (ties go to the lowest node key) and ignores its capacity, so these nodes are not "
            f"used together and the chain is limited by one of them. Use the agent engine for networks with parallel nodes.")})
    return out
