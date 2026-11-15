"""Supplier-concentration metrics under rejection (PC-51). Pure functions over order-flow ledger quantities (PC-49): no engine access, no randomness.

Everything here is computed from what actually happened (units ordered, accepted, received per seller and buyer), never from configured supplier relationships
or sourcing preferences. Definitions, denominators and limitations: docs/METRICS_METHODOLOGY.md section 11.

Allocation bases (never mixed inside one number):
  intended   <- ledger `intended`  (PC-55) the buyer's ORIGINAL procurement intent: the units of fresh requirements by the supplier of their first attempt, counted ONCE; units that merely
                                   re-cover quantity the buyer knew to be unmet (retries, reallocations) are not in it. Only for runs that carry the PC-55 fields; otherwise status 'unavailable'.
  requested  <- ledger `ordered`   every order message: intended + retried + reallocated units (a re-sent rejected quantity is counted again)
  accepted   <- ledger `accepted`  what sellers committed to (rejected and ignored units are NOT part of it)
  received   <- ledger `received`  what physically arrived (lags by the lead time; units still in transit at the horizon are not counted)
`rejected` and `ignored` are seller-side non-acceptance: they appear only in the rejection-exposure ratios, never as allocation.
"""
from __future__ import annotations

from typing import Any, Mapping

VERSION = 1
BASES = {"intended": "intended", "requested": "ordered", "accepted": "accepted", "received": "received"}
UNAVAILABLE = {"status": "unavailable", "total": None, "active": None, "hhi": None, "top1": None, "top2": None, "effective_suppliers": None, "shares": {}}
WINDOW_DAYS = 30


def _r(x: float | None, nd: int = 4) -> float | None:
    return None if x is None else round(x, nd)


def share_stats(units: Mapping[str, int]) -> dict[str, Any]:
    """Concentration of one allocation. `units`: seller -> units. No volume (empty or all zero) gives status 'no_volume' and None statistics, never 0.
    hhi = sum p^2; top1 = largest share; top2 = sum of the two largest shares (equal to top1 with a single seller); active = sellers with units > 0;
    effective_suppliers = 1 / hhi (the number of equal-sized suppliers that would give the same HHI)."""
    pos = {k: int(v) for k, v in units.items() if v > 0}
    total = sum(pos.values())
    if total == 0:
        return {"status": "no_volume", "total": 0, "active": 0, "hhi": None, "top1": None, "top2": None, "effective_suppliers": None, "shares": {}}
    p = sorted(((v / total, k) for k, v in pos.items()), reverse=True)
    hhi = sum(s * s for s, _ in p)
    return {"status": "ok", "total": total, "active": len(pos), "hhi": _r(hhi), "top1": _r(p[0][0]), "top2": _r(sum(s for s, _ in p[:2])),
            "effective_suppliers": _r(1.0 / hhi, 3), "shares": {k: _r(v / total) for k, v in sorted(pos.items())}}


def exposure(rows: Mapping[str, Mapping[str, int]]) -> dict[str, Any]:
    """Rejection exposure of a set of sellers: shares of the units that REACHED the sellers (`order_received`) that were rejected, ignored, or either.
    Orders still travelling to a seller at the horizon are excluded from the denominator (they have had no chance to be answered). None when nothing was received."""
    rec = sum(r.get("order_received", 0) for r in rows.values())
    rej = sum(r.get("rejected", 0) for r in rows.values())
    ign = sum(r.get("ignored", 0) for r in rows.values())
    return {"order_received": rec, "rejected": rej, "ignored": ign,
            "rejection_rate": _r(rej / rec) if rec else None, "ignored_rate": _r(ign / rec) if rec else None, "unserved_rate": _r((rej + ign) / rec) if rec else None}


def buyer_block(rows: Mapping[str, Mapping[str, int]], available: int) -> dict[str, Any]:
    """One buyer. `rows`: seller -> ledger quantities of the (seller, buyer) pair; `available`: number of contracted sellers of this tier (context only: it never
    enters a share). `shift` compares the accepted with the requested allocation: hhi_shift > 0 means rejection concentrated the buyer's dependence,
    hhi_shift ~ 0 or < 0 means the rejected volume was redistributed (or the buyer asked for a concentrated mix that sellers then spread)."""
    out: dict[str, Any] = {"suppliers_available": available, "has_choice": available >= 2}
    stats = {b: (share_stats({s: r.get(f, 0) for s, r in rows.items()}) if all(f in r for r in rows.values()) else dict(UNAVAILABLE, shares={})) for b, f in BASES.items()}
    out.update(stats)
    out["exposure"] = exposure(rows)
    rq, ac = stats["requested"], stats["accepted"]
    ok = rq["status"] == "ok" and ac["status"] == "ok"
    out["shift"] = {"hhi": _r(ac["hhi"] - rq["hhi"]) if ok else None, "top1": _r(ac["top1"] - rq["top1"]) if ok else None,
                    "active": (ac["active"] - rq["active"]) if ok else None}
    it, ac2 = stats["intended"], stats["accepted"]
    ok_i = it["status"] == "ok" and ac2["status"] == "ok"
    ok_ri = it["status"] == "ok" and rq["status"] == "ok"
    out["shift_intended_to_accepted"] = {"hhi": _r(ac2["hhi"] - it["hhi"]) if ok_i else None, "top1": _r(ac2["top1"] - it["top1"]) if ok_i else None,
                                         "active": (ac2["active"] - it["active"]) if ok_i else None}
    out["shift_requested_vs_intended"] = {"hhi": _r(rq["hhi"] - it["hhi"]) if ok_ri else None, "top1": _r(rq["top1"] - it["top1"]) if ok_ri else None,
                                          "active": (rq["active"] - it["active"]) if ok_ri else None}
    has_intent = all("intended" in r for r in rows.values())
    ordered = sum(r.get("ordered", 0) for r in rows.values())
    out["intent"] = ({"intended_units": sum(r["intended"] for r in rows.values()), "retried_units": sum(r["retried"] for r in rows.values()),
                      "reallocated_units": sum(r["reallocated"] for r in rows.values()), "ordered_units": ordered,
                      "reorder_share": _r((sum(r["retried"] + r["reallocated"] for r in rows.values())) / ordered) if ordered else None}
                     if has_intent else {"status": "unavailable"})
    out["by_supplier"] = {s: {"requested": r.get("ordered", 0), "accepted": r.get("accepted", 0), "rejected": r.get("rejected", 0), "ignored": r.get("ignored", 0),
                              "received": r.get("received", 0), "intended": r.get("intended"), "retried": r.get("retried"), "reallocated": r.get("reallocated"),
                              "rejection_rate": _r(r["rejected"] / r["order_received"]) if r.get("order_received") else None,
                              "share_shift": _r(ac["shares"].get(s, 0.0) - rq["shares"].get(s, 0.0)) if ok else None} for s, r in sorted(rows.items())}
    return out


def system_block(buyers: Mapping[str, Mapping[str, Any]], pair_rows: Mapping[str, Mapping[str, Mapping[str, int]]]) -> dict[str, Any]:
    """One tier. Only buyers that have a choice (>= 2 contracted sellers) and positive volume on the basis in question enter the aggregates of that basis.
    Two different numbers per basis, never merged: `buyer_weighted` = volume-weighted mean of the buyers' own statistics (how concentrated is a typical unit's buyer);
    `pooled` = statistics of the sellers' units summed over those buyers (how concentrated is the tier as a whole). Not summed across tiers."""
    out: dict[str, Any] = {"buyers": len(buyers), "buyers_with_choice": sum(1 for b in buyers.values() if b["has_choice"])}
    for basis in BASES:
        elig = [k for k, b in buyers.items() if b["has_choice"] and b[basis]["status"] == "ok"]
        w = sum(buyers[k][basis]["total"] for k in elig)
        pooled: dict[str, int] = {}
        for k in elig:
            for s, r in pair_rows[k].items():
                pooled[s] = pooled.get(s, 0) + r.get(BASES[basis], 0)
        wm = lambda f: _r(sum(buyers[k][basis]["total"] * buyers[k][basis][f] for k in elig) / w) if w else None
        out[basis] = {"buyers_included": len(elig), "buyers_unavailable": sum(1 for b in buyers.values() if b["has_choice"] and b[basis]["status"] == "unavailable"),
                      "units": w, "buyer_weighted": {"hhi": wm("hhi"), "top1": wm("top1"), "top2": wm("top2"), "active": wm("active")},
                      "pooled": {k: v for k, v in share_stats(pooled).items() if k != "total"}}
    rows_all = [r for k, b in buyers.items() if b["has_choice"] for r in pair_rows[k].values()]
    out["exposure"] = exposure({str(i): r for i, r in enumerate(rows_all)})
    rq, ac, it = out["requested"], out["accepted"], out["intended"]
    both = rq["buyer_weighted"]["hhi"] is not None and ac["buyer_weighted"]["hhi"] is not None
    out["shift"] = {"buyer_weighted_hhi": _r(ac["buyer_weighted"]["hhi"] - rq["buyer_weighted"]["hhi"]) if both else None,
                    "pooled_hhi": _r(ac["pooled"]["hhi"] - rq["pooled"]["hhi"]) if rq["pooled"]["hhi"] is not None and ac["pooled"]["hhi"] is not None else None}

    def diff(a, b):
        return {"buyer_weighted_hhi": _r(a["buyer_weighted"]["hhi"] - b["buyer_weighted"]["hhi"]) if a["buyer_weighted"]["hhi"] is not None and b["buyer_weighted"]["hhi"] is not None else None,
                "pooled_hhi": _r(a["pooled"]["hhi"] - b["pooled"]["hhi"]) if a["pooled"]["hhi"] is not None and b["pooled"]["hhi"] is not None else None}
    out["shift_intended_to_accepted"] = diff(ac, it)             # PC-55: accepted allocation versus the buyers' ORIGINAL intent (re-orders excluded from the intent)
    out["shift_requested_vs_intended"] = diff(rq, it)            # PC-55: how much counting every order message changes the picture of what was asked for
    inc = [k for k, b in buyers.items() if b["has_choice"] and isinstance(b.get("intent"), dict) and b["intent"].get("ordered_units")]
    ords = sum(buyers[k]["intent"]["ordered_units"] for k in inc)
    out["intent"] = ({"buyers_included": len(inc), "ordered_units": ords, "intended_units": sum(buyers[k]["intent"]["intended_units"] for k in inc),
                      "retried_units": sum(buyers[k]["intent"]["retried_units"] for k in inc), "reallocated_units": sum(buyers[k]["intent"]["reallocated_units"] for k in inc),
                      "reorder_share": _r(sum(buyers[k]["intent"]["retried_units"] + buyers[k]["intent"]["reallocated_units"] for k in inc) / ords) if ords else None}
                     if inc else {"status": "unavailable"})
    return out


def window_blocks(daily: Mapping[str, Mapping[str, list[int]]], horizon: int, width: int = WINDOW_DAYS) -> list[dict[str, Any]]:
    """Time-resolved view of one tier. `daily`: seller -> {requested, accepted, rejected, received: [units per day]} (counted on the day the order was sent / answered /
    delivered). Per window of `width` days: the pooled statistics of each basis over all sellers of the tier (all buyers pooled) and `rejection_rate_answered` =
    rejected / (accepted + rejected) of the orders answered in the window (ignored units are not visible per day). A window with rejected units is a rejection window."""
    out = []
    for a in range(0, horizon, width):
        b = min(horizon, a + width)
        w = {s: {k: sum(v[a:b]) for k, v in d.items()} for s, d in daily.items()}
        win: dict[str, Any] = {"days": [a, b - 1]}
        for basis in BASES:
            key = {"intended": "intended", "requested": "requested", "accepted": "accepted", "received": "received"}[basis]
            if any(key not in x for x in w.values()):                      # a run without the PC-55 series: unavailable, not zero
                win[basis] = dict(UNAVAILABLE, shares={})
                continue
            win[basis] = {k: v for k, v in share_stats({s: x[key] for s, x in w.items()}).items() if k not in ("shares",)}
            win[basis]["shares"] = share_stats({s: x[key] for s, x in w.items()})["shares"]
        acc, rej = sum(x["accepted"] for x in w.values()), sum(x["rejected"] for x in w.values())
        win["rejected"] = rej
        win["rejection_rate_answered"] = _r(rej / (acc + rej)) if acc + rej else None
        win["rejection_window"] = rej > 0
        win["shift_hhi"] = _r(win["accepted"]["hhi"] - win["requested"]["hhi"]) if win["accepted"]["hhi"] is not None and win["requested"]["hhi"] is not None else None
        win["shift_intended_to_accepted_hhi"] = (_r(win["accepted"]["hhi"] - win["intended"]["hhi"]) if win["accepted"]["hhi"] is not None and win["intended"]["hhi"] is not None else None)
        out.append(win)
    return out


def tier_block(pairs: Mapping[tuple[str, str], Mapping[str, int]], contracted: Mapping[str, int], daily: Mapping[str, Mapping[str, list[int]]] | None, horizon: int) -> dict[str, Any]:
    """One tier from its (seller, buyer) ledger rows. `contracted`: buyer -> number of contracted sellers of this tier. `daily` only for the tier for which a
    per-day record was kept (the raw-material tier)."""
    by_buyer: dict[str, dict[str, Mapping[str, int]]] = {}
    for (seller, buyer), d in sorted(pairs.items()):
        by_buyer.setdefault(buyer, {})[seller] = d
    buyers = {b: buyer_block(rows, contracted.get(b, len(rows))) for b, rows in sorted(by_buyer.items())}
    out = {"system": system_block(buyers, by_buyer), "buyers": buyers}
    if daily is not None:
        out["windows"] = window_blocks(daily, horizon)
        out["daily_units"] = {s: {k: list(v) for k, v in d.items()} for s, d in sorted(daily.items())}
    return out
