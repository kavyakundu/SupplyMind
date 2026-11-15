"""Procurement intent versus order attempts (PC-55). Pure bookkeeping, agent-local: no world access, no randomness, and NO influence on any decision.

The engine has no retry mechanism: every day a buyer re-plans from its inventory position (engine/agents.py `Buyer.plan`), so a quantity that a supplier rejected, cancelled or never
answered simply stays in the buyer's gap and is asked for again in a LATER, independent decision (new order id, possibly another supplier). Nothing in the messages links the two.
This module adds that link as an explicit accounting layer, kept by the buyer from information it actually has (acks that arrived, acknowledged cancels, write-offs, deliveries).

Data model
  requirement  the FRESH need of one procurement decision: id `{buyer}-R{n}`, `intended` units, `allocation` over suppliers (one requirement may span several suppliers).
  attempt      one ORDER message. Its quantity is split into SLICES [requirement, units, kind] that sum exactly to the order quantity; kind is
                 original      first attempt of a fresh requirement
                 retry         re-covers units that fell short at the SAME supplier
                 reallocation  re-covers units that fell short at ANOTHER supplier
  unmet pool   units the buyer KNOWS fell short, per (requirement, supplier), first-in-first-out. A later decision first re-covers the pool (same supplier first), and only the
               remainder is a new requirement. This mirrors the planner's own arithmetic (the shortfall is still in its gap) but is a CONVENTION: the engine cannot tell the buyer's
               intent apart from the re-ask. Equal quantities, buyer-supplier pairs or timestamps never identify an order or a requirement.
  outcomes     accepted / rejected / cancelled / written-off / received units of an order are apportioned to its slices in proportion to the slice sizes by a prefix-sum rule
               (`split`, an even-spacing dealing order): exact, monotone per slice in the cumulative total, and never above a slice's own size. A retry that falls short again credits ITS PARENT requirement.

Identities (checked by `IntentBook.errors`)
  attempted = intended + retried + reallocated                    (per requirement; slices of every order sum to the order quantity)
  unmet_open = credited - recovered >= 0                          (credited: units found unmet; recovered: units re-covered by later attempts)
  intended = covered + unmet_open,   covered = attempted - credited = accepted + unanswered - cancelled - written_off
"""
from __future__ import annotations

from typing import Any, Sequence

VERSION = 1
KINDS = ("original", "retry", "reallocation")
KIND_FIELD = {"original": "intended", "retry": "retried", "reallocation": "reallocated"}      # ledger fields counted at message passing (engine/agent_sim.py)


def deal_order(weights: Sequence[int]) -> list[int]:
    """The fixed order in which the units of an order are dealt to its slices: slice j owns the keys (i + 0.5) / w_j for i = 0 .. w_j - 1 and the keys are sorted (ties: lower slice
    first). The first t units of this sequence give every slice about t * w_j / W units (within one), the counts are exact (they sum to t), never exceed w_j, and each count can only
    grow when t grows."""
    keys = sorted(((i + 0.5) / w, j) for j, w in enumerate(weights) for i in range(w))
    return [j for _, j in keys]


def split(total: int, weights: Sequence[int], seq: Sequence[int] | None = None) -> list[int]:
    """Apportion `total` (<= sum of weights) over the slices: the number of the first `total` units of `deal_order(weights)` that belong to each slice. Monotone in `total` for every
    slice (a later, larger total never takes units away from a slice), exact, and bounded by the weights. One slice: all of it."""
    W = sum(weights)
    total = max(0, min(int(total), W))
    if len(weights) == 1:
        return [total]
    out = [0] * len(weights)
    for j in (deal_order(weights) if seq is None else seq)[:total]:
        out[j] += 1
    return out


CONVENTIONS = ("reference", "pending_aware", "fifo_any", "proportional")      # PC-59: how a later order is split into re-covered units and fresh units (docs/METRICS_METHODOLOGY.md section 14)
OUTCOMES = ("accepted", "rejected", "cancelled", "written_off", "received")
UNMET_FIELDS = ("rejected", "cancelled", "written_off")           # units the buyer finds out it will NOT get: they enter the unmet pool
STAT_FIELDS = ("attempted", "retried", "reallocated", "accepted", "rejected", "cancelled", "written_off", "received", "credited", "recovered")


class IntentBook:
    """One buyer's requirements, attempts and unmet pool."""

    def __init__(self, buyer: str, convention: str = "reference"):
        if convention not in CONVENTIONS:
            raise ValueError(f"unknown attribution convention {convention!r}")
        self.buyer, self.convention = buyer, convention
        self.requirements: dict[str, dict[str, Any]] = {}
        self.orders: dict[str, dict[str, Any]] = {}
        self.pool: list[dict[str, Any]] = []        # FIFO of units known to be unmet: {"req", "supplier", "rem"}
        self._n = 0
        self.clipped = 0                            # units the unmet credit was clipped by (should stay 0; reported, never hidden)

    # ---- placing -------------------------------------------------------------------------------------------------------------------
    def pool_units(self) -> int:
        return sum(e["rem"] for e in self.pool)

    def _take(self, i: int, e: dict[str, Any], n: int, lines: Sequence[tuple[str, int]], left: list[int], slices: list[list[list[Any]]]) -> None:
        """Line `i` re-covers `n` units of the pool entry `e` (retry at the same supplier, reallocation at another)."""
        e["rem"] -= n
        left[i] -= n
        kind = "retry" if e["supplier"] == lines[i][0] else "reallocation"
        slices[i].append([e["req"], n, kind])
        r = self.requirements[e["req"]]
        r["recovered"] += n
        r["attempted"] += n
        r["retried" if kind == "retry" else "reallocated"] += n

    def place(self, day: int, lines: Sequence[tuple[str, int]], recovery_cap: int | None = None) -> list[list[list[Any]]]:
        """One procurement decision: `lines` = [(supplier, units)] in allocation order. Returns, per line, its slices [[requirement, units, kind], ...] summing to the line's units.
        How much of the decision re-covers the unmet pool, and which pool entries and lines carry it, is the ATTRIBUTION CONVENTION (the engine records none of it):
          reference      the whole pool first (up to the order), same supplier first, oldest first                                              (PC-55)
          pending_aware  as the reference, but at most `recovery_cap` units: the part of the order the buyer's own plan attributes to the confirmed shortfall (the order minus
                         the order it would have placed had the unmet units counted as inbound); None = no information = the reference
          fifo_any       the whole pool first, oldest first, whatever the supplier
          proportional   the same amount as the reference, spread over the order's lines in proportion to their size and over the pool entries in proportion to what they still hold
        Whatever is not re-covered is fresh: the remainder of all lines becomes ONE new requirement with that multi-supplier allocation."""
        left = [int(q) for _, q in lines]
        slices: list[list[list[Any]]] = [[] for _ in lines]
        budget = min(sum(left), self.pool_units())
        if self.convention == "pending_aware" and recovery_cap is not None:
            budget = min(budget, max(0, int(recovery_cap)))
        if budget > 0:
            if self.convention in ("reference", "pending_aware"):
                for same_supplier_only in (True, False):                  # pass 1: retries at the same supplier; pass 2: reallocation of what is still unmet
                    for i, (s, _) in enumerate(lines):
                        for e in self.pool:
                            if left[i] <= 0 or budget <= 0:
                                break
                            if e["rem"] <= 0 or (same_supplier_only and e["supplier"] != s):
                                continue
                            take = min(e["rem"], left[i], budget)
                            budget -= take
                            self._take(i, e, take, lines, left, slices)
            elif self.convention == "fifo_any":
                for i in range(len(lines)):
                    for e in self.pool:
                        if left[i] <= 0 or budget <= 0:
                            break
                        if e["rem"] <= 0:
                            continue
                        take = min(e["rem"], left[i], budget)
                        budget -= take
                        self._take(i, e, take, lines, left, slices)
            else:                                                         # proportional: unit j of the recovery goes to line seqL[j] and takes from entry seqE[j]
                live = [e for e in self.pool if e["rem"] > 0]
                seq_l = deal_order(left)[:budget] if len(left) > 1 else [0] * budget
                seq_e = deal_order([e["rem"] for e in live])[:budget] if len(live) > 1 else [0] * budget
                counts: dict[tuple[int, int], int] = {}
                for i, k in zip(seq_l, seq_e):
                    counts[(i, k)] = counts.get((i, k), 0) + 1
                for (i, k), n in sorted(counts.items()):
                    self._take(i, live[k], n, lines, left, slices)
        self.pool = [e for e in self.pool if e["rem"] > 0]
        fresh = sum(left)
        if fresh > 0:
            self._n += 1
            rid = f"{self.buyer}-R{self._n}"
            alloc = {s: left[i] for i, (s, _) in enumerate(lines) if left[i] > 0}
            self.requirements[rid] = {"id": rid, "day": day, "intended": fresh, "allocation": alloc, **{f: 0 for f in STAT_FIELDS}}
            self.requirements[rid]["attempted"] = fresh
            for i, (s, _) in enumerate(lines):
                if left[i] > 0:
                    slices[i].append([rid, left[i], "original"])
        return slices

    def add_order(self, oid: str, supplier: str, qty: int, slices: Sequence[Sequence[Any]]) -> None:
        if sum(int(x[1]) for x in slices) != int(qty):
            raise ValueError(f"slices of {oid} sum to {sum(int(x[1]) for x in slices)}, not {qty}")
        n = len(slices)
        self.orders[oid] = {"supplier": supplier, "qty": int(qty), "slices": [list(x) for x in slices], "weights": [int(x[1]) for x in slices],
                            "seq": deal_order([int(x[1]) for x in slices]) if n > 1 else None,
                            "cum": {f: 0 for f in OUTCOMES}, "alloc": {f: [0] * n for f in OUTCOMES}, "unmet_alloc": [0] * n}

    # ---- outcomes (all from what the buyer has seen) -----------------------------------------------------------------------------------
    def _advance(self, oid: str, field: str, cum: int, new: list[int] | None = None) -> None:
        """Move one outcome of an order to the cumulative `cum` and book the change on the slices' requirements. `new` (optional): the slice allocation to use instead of the
        proportional `split` (rejected is the exact complement of accepted, so that accepted + rejected = the slice size). Units found unmet (rejected, cancelled, written off) are
        credited to the slice's requirement and appended to the unmet pool; a slice can never be credited above its own size (`clipped` counts any excess; it should stay 0)."""
        o = self.orders.get(oid)
        if o is None:
            return
        new = split(cum, o["weights"], o["seq"]) if new is None else new
        old = o["alloc"][field]
        for k, (rid, _, _) in enumerate(o["slices"]):
            d = new[k] - old[k]
            if not d:
                continue
            r = self.requirements[rid]
            r[field] += d
            if field in UNMET_FIELDS:
                take = min(d, o["weights"][k] - o["unmet_alloc"][k])
                self.clipped += d - take
                if take > 0:
                    o["unmet_alloc"][k] += take
                    r["credited"] += take
                    self.pool.append({"req": rid, "supplier": o["supplier"], "rem": take})
        o["alloc"][field] = new
        o["cum"][field] = cum

    def on_ack(self, oid: str, accepted: int) -> None:
        """An ORDER_ACK reached the buyer: `accepted` units accepted, the rest of the order rejected (slice by slice the exact complement of the accepted part)."""
        o = self.orders.get(oid)
        if o is None or o["cum"]["accepted"] + o["cum"]["rejected"] > 0:
            return
        acc = split(int(accepted), o["weights"], o["seq"])
        self._advance(oid, "accepted", int(accepted), acc)
        self._advance(oid, "rejected", o["qty"] - int(accepted), [w - a for w, a in zip(o["weights"], acc)])

    def on_cancel_ack(self, oid: str, cancelled: int) -> None:
        o = self.orders.get(oid)
        if o is None or cancelled <= 0:
            return
        self._advance(oid, "cancelled", o["cum"]["cancelled"] + int(cancelled))

    def on_write_off(self, oid: str, units: int) -> None:
        o = self.orders.get(oid)
        if o is None or units <= 0:
            return
        self._advance(oid, "written_off", o["cum"]["written_off"] + int(units))

    def on_delivery(self, oid: str, units: int) -> None:
        o = self.orders.get(oid)
        if o is None or units <= 0:
            return
        self._advance(oid, "received", o["cum"]["received"] + int(units))

    # ---- reading -------------------------------------------------------------------------------------------------------------------------
    @staticmethod
    def view(r: dict[str, Any]) -> dict[str, Any]:
        """A requirement with its derived quantities: `unmet_open` (still unmet) and `covered` = intended - unmet_open; `status`."""
        unmet = r["credited"] - r["recovered"]
        covered = r["intended"] - unmet
        status = "fully_covered" if unmet == 0 else ("unmet" if unmet >= r["intended"] else "partly_unmet")
        return {**r, "unmet_open": unmet, "covered": covered, "status": status, "unanswered": r["attempted"] - r["accepted"] - r["rejected"]}

    def summary(self) -> dict[str, Any]:
        """Totals over this buyer's requirements (no per-requirement list: it would be large; use `requirement_views()` in tests and tools)."""
        views = [self.view(r) for r in self.requirements.values()]
        tot = {f: sum(v[f] for v in views) for f in ("intended", *STAT_FIELDS, "unmet_open", "covered", "unanswered")}
        by_status = {s: sum(1 for v in views if v["status"] == s) for s in ("fully_covered", "partly_unmet", "unmet")}
        fresh: dict[str, int] = {}
        for v in views:
            for s, q in v["allocation"].items():
                fresh[s] = fresh.get(s, 0) + q
        return {"requirements": len(views), "totals": tot, "by_status": by_status, "intended_by_supplier": dict(sorted(fresh.items())),
                "unmet_pool_units": sum(e["rem"] for e in self.pool), "clipped_units": self.clipped, "errors": self.errors()}

    def requirement_views(self) -> list[dict[str, Any]]:
        return [self.view(r) for r in self.requirements.values()]

    def errors(self) -> list[str]:
        e: list[str] = []
        for r in self.requirements.values():
            v = self.view(r)
            if r["attempted"] != r["intended"] + r["retried"] + r["reallocated"]:
                e.append(f"{r['id']}: attempted {r['attempted']} != intended {r['intended']} + retried {r['retried']} + reallocated {r['reallocated']}")
            if r["recovered"] != r["retried"] + r["reallocated"]:
                e.append(f"{r['id']}: recovered {r['recovered']} != retried + reallocated")
            if v["unmet_open"] < 0:
                e.append(f"{r['id']}: negative unmet_open {v['unmet_open']} (credited {r['credited']}, recovered {r['recovered']})")
            if not self.clipped and v["covered"] != r["accepted"] + v["unanswered"] - r["cancelled"] - r["written_off"]:
                e.append(f"{r['id']}: covered {v['covered']} != accepted + unanswered - cancelled - written_off")
            if r["accepted"] + r["rejected"] > r["attempted"] or r["received"] > r["accepted"]:
                e.append(f"{r['id']}: outcome exceeds attempts (accepted {r['accepted']}, rejected {r['rejected']}, received {r['received']}, attempted {r['attempted']})")
        for oid, o in self.orders.items():
            if sum(o["weights"]) != o["qty"]:
                e.append(f"{oid}: slices do not sum to the order quantity")
        return e
