"""Accrual accounting for a whole supply chain run (shared by both engines). Definitions: docs/METRICS_METHODOLOGY.md §2.

The chain is accounted as ONE firm ("consolidated"): goods bought from suppliers are the only purchases; transfers
between internal nodes carry no price. Inventory (opening and closing) is valued at the weighted-average price actually
paid per unit purchased during the run. With that valuation, and bom_ratio = 1, the identity
        cost of goods sold = unit value x units sold
holds exactly, which is what makes profit per unit sold independent of the horizon.
"""
from __future__ import annotations

from typing import Any, Iterable

ACCOUNTING_VERSION = 2


def bom_basis(boms: list[float], produced: int, consumed: int, direct_supplier_lanes: int) -> dict[str, Any]:
    """How finished goods are valued (PC-06). Returns {bom, exact, reasons, effective}.

    Finished goods embody the raw material actually consumed to make them, so a finished unit is valued
    v_raw x (raw consumed / finished produced) -- the REALISED ratio -- and, when units are conserved,
    COGS = v_raw x ratio x units sold holds exactly. That needs (a) every finished unit valued alike (one common bom_ratio) and
    (b) no raw material reaching a non-manufacturer directly (such units are raw-form but stored as finished); if either fails the
    valuation is approximate and says why.
    """
    if not boms:
        return {"bom": 1.0, "exact": True, "reasons": [], "effective": None}
    reasons = []
    if max(boms) - min(boms) > 1e-12:
        reasons.append("manufacturers have different bom_ratio values: finished goods are valued at one pooled ratio")
    if direct_supplier_lanes:
        reasons.append(f"{direct_supplier_lanes} supplier lane(s) deliver straight to a non-manufacturer: those goods are raw-form but are valued as finished")
    effective = consumed / produced if produced else None
    return {"bom": effective if effective is not None else sum(boms) / len(boms), "exact": not reasons, "reasons": reasons, "effective": effective}


def _units(d: dict[str, int]) -> int:
    return int(d.get("raw", 0)) + int(d.get("finished", 0))


def build_accounting(*, revenue: float | None, purchase_value: float, purchase_units: int,
                     opening: dict[str, int], closing: dict[str, int], operating: dict[str, float],
                     supplier_prices: Iterable[float], bom: float = 1.0, bom_exact: bool = True,
                     unsupported: Iterable[str] = (), revenue_reason: str | None = None,
                     bom_reasons: Iterable[str] = (), production: dict[str, Any] | None = None) -> dict[str, Any]:
    """Build the `accounting` block.

    purchase_value / purchase_units : net spend and units bought from suppliers (goods returned to a supplier are netted out)
    opening / closing               : units {"raw": ..., "finished": ...} on hand AND in transit, valued by form
    operating                       : period costs {holding, transport, expedite, stockout} (not inventoried)
    revenue None                    : the engine cannot price sales -> profit figures are None (never silently zero)
    bom                             : finished-unit value = raw unit value x bom (mean manufacturer bom_ratio)
    """
    prices = [p for p in supplier_prices]
    if purchase_units > 0:
        v_raw, basis = purchase_value / purchase_units, "average_purchase_price"
    elif prices:
        v_raw, basis = sum(prices) / len(prices), "supplier_price_list"
    else:
        v_raw, basis = 0.0, "none"
    v_fin = v_raw * bom
    value = lambda u: u.get("raw", 0) * v_raw + u.get("finished", 0) * v_fin
    ov, cv = value(opening), value(closing)
    cogs = ov + purchase_value - cv
    op_total = sum(operating.values())
    notes = ["consolidated chain: transfers between internal nodes carry no price",
             "holding, transport and expedite costs are period costs (not added to inventory value)",
             "the stockout penalty is a modelled goodwill cost, not cash"]
    if basis != "average_purchase_price":
        notes.append("no units were purchased: inventory valued at the mean supplier list price")
    if not bom_exact:
        notes.append("finished goods are valued at the effective bom (raw consumed per finished unit) but the valuation is approximate: "
                     + ("; ".join(bom_reasons) or "manufacturers have different bom_ratio values"))
    unsupported = list(unsupported)
    if unsupported:
        notes.append("not modelled by this engine: " + ", ".join(unsupported))
    out: dict[str, Any] = {
        "version": ACCOUNTING_VERSION, "basis": "accrual, consolidated chain, inventory at average purchase price",
        "supported": revenue is not None, "reason": revenue_reason if revenue is None else None,
        "revenue": None if revenue is None else round(revenue, 2),
        "opening_inventory": {**opening, "units": _units(opening), "value": round(ov, 2)},
        "purchases": {"units": purchase_units, "value": round(purchase_value, 2)},
        "closing_inventory": {**closing, "units": _units(closing), "value": round(cv, 2)},
        "unit_value": {"raw": round(v_raw, 4), "finished": round(v_fin, 4), "basis": basis},
        "cogs": round(cogs, 2),
        "operating_costs": {**{k: round(v, 2) for k, v in operating.items()}, "total": round(op_total, 2)},
        "valuation_exact": bool(bom_exact and basis != "none"), "notes": notes, "production": production,
        "gross_profit": None, "gross_margin_pct": None, "operating_profit": None, "cash_profit": None,
    }
    if revenue is not None:
        gp = revenue - cogs
        out["gross_profit"] = round(gp, 2)
        out["gross_margin_pct"] = round(100 * gp / revenue, 2) if revenue else None
        out["operating_profit"] = round(gp - op_total, 2)
        out["cash_profit"] = round(revenue - purchase_value - op_total, 2)     # the pre-2026-11-16 "gross_profit"
    return out
