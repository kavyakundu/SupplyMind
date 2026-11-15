"""PC-43 experiments: the eight sourcing policies on the multi-supplier benchmark, through PC-08 Monte-Carlo batches.

    python tools/run_ms_benchmark.py --split development --trials 30 --out ../docs/ms_benchmark_development_v1.0.0.json
    python tools/run_ms_benchmark.py --split validation  --out ../docs/ms_benchmark_validation_v1.0.0.json

Each (experiment, policy) is one single-arm batch over the split's explicit seeds; policies are compared on the SAME seeds (the agent engine draws demand
statelessly from (seed, node, day), so trials of different policies, and of different disruptions, see identical demand: verified by tests), and paired
differences are computed here from the per-trial summaries. Nothing in the engines or in the policy algorithms is changed.
"""
from __future__ import annotations

import time
from typing import Any, Callable

from . import benchmark_ms as M
from . import mcstats

KPIS = ["fill_rate", "service_days", "lost_sales", "gross_profit", "operating_profit", "purchase_cost", "transport_cost", "avg_inventory", "min_inventory",
        "supplier_hhi", "supplier_switches", "unmet_units", "detection_lag", "recovery_days", "resilience_index", "max_supplier_share"]
PRIMARY = ("fill_rate", "operating_profit")           # the endpoints of the multiple-comparison family (PC-48): one test per (experiment, policy, endpoint)
ALPHA = 0.05
HIGHER = {"fill_rate": True, "service_days": True, "lost_sales": False, "gross_profit": True, "operating_profit": True, "resilience_index": True,
          "unmet_units": False}                                  # other KPIs have no good direction on their own (cost, inventory, concentration, switching ...)


def seeds_of(split: str, trials: int, bm=M) -> list[int]:
    return (bm.DEVELOPMENT_SEEDS if split == "development" else bm.VALIDATION_SEEDS)[:trials]


def _arrays(trials: list[dict]) -> dict[str, list[Any]]:
    out: dict[str, list[Any]] = {k: [] for k in KPIS}
    for k in ("supplier_units", "supplier_ordered", "supplier_received", "supplier_rejected"):
        out[k] = []
    for t in sorted(trials, key=lambda t: t["idx"]):
        r = (t.get("result") or {}).get("treatment") if t["status"] == "completed" else None
        for k in KPIS:
            out[k].append(None if r is None else r.get(k))
        for k in ("supplier_units", "supplier_ordered", "supplier_received", "supplier_rejected"):
            out[k].append(None if r is None else r.get(k))
    return out


def _paired(a: list[Any], b: list[Any], kpi: str, conf: float = 0.95) -> dict[str, Any]:
    return mcstats.describe_paired(list(zip(a, b)), HIGHER.get(kpi), conf)


def utilisation(units: list[dict | None], variant: str | None, bm=M) -> dict[str, float]:
    """Mean share of each supplier's nominal capacity (capacity x horizon) actually shipped: a supplier running near 1.0 is the binding one, near 0 is unused."""
    net = bm.network(variant)
    cap = {n["key"]: n["capacity"] for n in net["nodes"] if n["type"] == "supplier"}
    rows = [u for u in units if u]
    return {k: round(sum(u.get(k, 0) for u in rows) / (len(rows) * c * bm.HORIZON), 4) for k, c in cap.items()} if rows else {}


def shares(rows: list[dict | None]) -> dict[str, float]:
    """Pooled share of each supplier in a per-trial quantity (denominator: the total of that quantity over all suppliers and all trials)."""
    rows = [r for r in rows if r]
    tot = {}
    for r in rows:
        for k, v in r.items():
            tot[k] = tot.get(k, 0) + v
    T = sum(tot.values())
    return {k: round(v / T, 4) for k, v in sorted(tot.items())} if T else {}


def corrected(result: dict[str, Any], alpha: float = ALPHA) -> dict[str, Any]:
    """Multiple-comparison correction (Holm-Bonferroni) over the family of paired policy-vs-shared tests on the primary endpoints (fill rate, operating profit),
    across every experiment and every policy of the run. Adds `p`, `holm_p`, `significant` (at family-wise `alpha`) to each `paired_vs_shared[endpoint]` entry and
    returns the family description. Differences are tested with a paired t-test (mcstats.paired_t_test); an unadjusted 95 % interval that excludes zero is NOT enough."""
    items = []
    for eid, e in result["experiments"].items():
        for pname, d in e["policies"].items():
            if "paired_vs_shared" not in d:
                continue
            for k in PRIMARY:
                items.append((eid, pname, k, mcstats.paired_t_test(zip(e["policies"]["shared"]["per_trial"][k], d["per_trial"][k]))))
    adj = mcstats.holm_adjust([t["p"] for *_, t in items])
    for (eid, pname, k, t), a in zip(items, adj):
        entry = result["experiments"][eid]["policies"][pname]["paired_vs_shared"][k]
        entry["p"], entry["holm_p"] = t["p"], a
        entry["significant"] = None if a is None else bool(a < alpha)
    m = sum(1 for *_, t in items if t["p"] is not None)
    return {"method": "Holm-Bonferroni step-down on two-sided paired t-test p-values", "family": f"paired policy-vs-shared tests on {', '.join(PRIMARY)} over all experiments and policies",
            "tests": m, "alpha": alpha, "significant": sum(1 for a in adj if a is not None and a < alpha),
            "unadjusted_ci_excludes_zero": sum(1 for eid, e in result["experiments"].items() for d in e["policies"].values() if "paired_vs_shared" in d for k in PRIMARY
                                                if (lambda c: c["low"] is not None and (c["low"] > 0 or c["high"] < 0))(d["paired_vs_shared"][k]["diff"]["ci"]))}


def phase_shares(policy: dict[str, Any], disruptions: list[dict], seeds: list[int], variant: str | None = None, bm=M) -> dict[str, dict[str, float]]:
    """Share of the plants' raw-material units ordered from each supplier in four 30-day phases (direct engine runs on the same seeds; supplementary)."""
    from .engine import AgentSimulation, Disruption, LaneSpec, NodeSpec
    net = bm.network(variant)
    nodes, lanes = [NodeSpec.from_dict(n) for n in net["nodes"]], [LaneSpec.from_dict(l) for l in net["lanes"]]
    sup = {n["key"] for n in net["nodes"] if n["type"] == "supplier"}
    phases: dict[str, dict[str, float]] = {f"days {a}-{a + 29}": {s: 0.0 for s in sorted(sup)} for a in range(0, bm.HORIZON, 30)}
    for seed in seeds:
        ev = AgentSimulation(nodes, lanes, bm.HORIZON, seed, [Disruption.from_dict(d) for d in disruptions], {"engine": "agent", **policy}).run()["events"]
        for e in ev:
            if e["type"] == "ORDER_PLACED" and e["target"] in sup:
                phases[f"days {e['day'] // 30 * 30}-{e['day'] // 30 * 30 + 29}"][e["target"]] += e["qty"]
    out = {}
    for ph, d in phases.items():
        tot = sum(d.values())
        out[ph] = {k: round(v / tot, 3) if tot else 0.0 for k, v in d.items()}
    return out


def run(split: str = "validation", trials: int = 30, only: list[str] | None = None, policies: list[str] | None = None, legacy: bool = True, phases: int = 10,
        log: Callable[[str], None] = lambda s: None, bm=M) -> dict[str, Any]:
    from . import benchmark_run as BR
    from . import montecarlo
    from .engine.metrics import METRICS_VERSION
    seeds = seeds_of(split, trials, bm)
    client, Session, app, dbmod = BR._client()
    try:
        out: dict[str, Any] = {"benchmark": {"id": bm.MS_ID, "version": bm.MS_VERSION, "definition_hash": bm.definition_hash(), "preferred": bm.PREFERRED}, "split": split,
                               "seeds": seeds, "metrics_version": METRICS_VERSION, "policies": {**bm.POLICIES, **getattr(bm, "EXTRA_POLICIES", {})}, "experiments": {}}
        nets: dict[str | None, int] = {}
        for exp in bm.EXPERIMENTS:
            if only and exp["id"] not in only:
                continue
            variant = exp["network"]
            if variant not in nets:
                n = bm.network(variant)
                r = client.post("/api/networks", json={"name": n["name"], "description": n["description"], "nodes": n["nodes"], "lanes": n["lanes"]})
                assert r.status_code == 201, r.text
                nets[variant] = r.json()["id"]
            sc = client.post("/api/scenarios", json={"network_id": nets[variant], "name": f"ms {exp['id']}", "horizon": bm.HORIZON, "seed": seeds[0],
                                                     "disruptions": exp["disruptions"], "policy": {"engine": "agent"}})
            assert sc.status_code == 201, sc.text
            res: dict[str, Any] = {"name": exp["name"], "expect": exp["expect"], "disruptions": exp["disruptions"], "network": variant, "policies": {}}
            allp = {**bm.POLICIES, **getattr(bm, "EXTRA_POLICIES", {})}
            plan = [("shared", bm.POLICIES["shared"], "agent")] + [(p, bm.POLICIES[p], "agent") for p in bm.POLICY_ORDER if not policies or p in policies]
            plan += [(p, allp[p], "agent") for p in exp.get("extra", []) if not policies or p in policies]
            if legacy and variant is None:
                plan.append(("legacy", {"engine": "legacy"}, "legacy"))
            for pname, pol, eng in plan:
                t0 = time.perf_counter()
                body = {"name": f"ms {exp['id']} {pname}", "mode": "monte_carlo", "trials": len(seeds), "seed_strategy": "explicit", "seeds": seeds, "treatment": {"policy": pol}}
                b = client.post(f"/api/scenarios/{sc.json()['id']}/batches", json=body)
                assert b.status_code == 201, b.text
                montecarlo.run_all_trials(Session)
                full = client.get(f"/api/batches/{b.json()['id']}").json()
                tr = client.get(f"/api/batches/{b.json()['id']}/trials").json()
                arr = _arrays(tr)
                d: dict[str, Any] = {"engine": eng, "status": full["status"], "completed": full["progress"]["completed"], "failed": full["progress"]["failed"],
                                     "cancelled": full["progress"]["cancelled"], "seconds": round(time.perf_counter() - t0, 1), "per_trial": {k: v for k, v in arr.items() if k != "supplier_units"},
                                     "summary": {k: mcstats.describe(arr[k]) for k in KPIS}, "supplier_utilisation": utilisation(arr["supplier_units"], variant, bm),
                                     "ordered_shares": shares(arr["supplier_ordered"]), "received_shares": shares(arr["supplier_received"]),
                                     "rejected_units_mean": {k: round(sum(r[k] for r in arr["supplier_rejected"] if r) / max(1, sum(1 for r in arr["supplier_rejected"] if r)), 1) for k in (arr["supplier_rejected"][0] or {})},
                                     "resilience_outcomes": full["results"]["resilience"]["treatment_outcomes"]}
                res["policies"][pname] = d
                log(f"{split} {exp['id']} {pname}: {d['completed']}/{len(seeds)} in {d['seconds']} s")
            sh = res["policies"]["shared"]["per_trial"]
            for pname, d in res["policies"].items():
                if pname != "shared" and d["engine"] == "agent":
                    d["paired_vs_shared"] = {k: _paired(sh[k], d["per_trial"][k], k) for k in KPIS}
            if phases and exp["id"] in getattr(bm, "PHASE_EXPERIMENTS", ("C", "F")) and variant is None:
                res["order_shares_by_phase"] = {p: phase_shares(bm.POLICIES[p], exp["disruptions"], seeds[:phases], None, bm) for p in ["shared"] + bm.POLICY_ORDER if not policies or p in policies or p == "shared"}
            out["experiments"][exp["id"]] = res
        base = out["experiments"].get("A")
        if base:                                                  # each policy's disruption impact against its OWN healthy run on the same seeds
            for eid, e in out["experiments"].items():
                if eid == "A" or e["network"] is not None:
                    continue
                for pname, d in e["policies"].items():
                    h = base["policies"].get(pname)
                    if h:
                        d["impact_vs_healthy"] = {k: _paired(h["per_trial"][k], d["per_trial"][k], k) for k in KPIS}
        out["multiple_comparisons"] = corrected(out)
        return out
    finally:
        app.dependency_overrides.clear()


def markdown(result: dict[str, Any]) -> str:
    def f(k, x, signed=False):
        if x is None:
            return "—"
        if k in ("fill_rate", "service_days"):
            return f"{x * 100:+.2f}" if signed else f"{x * 100:.2f}%"
        if k in ("supplier_hhi", "resilience_index"):
            return f"{x:+.3f}" if signed else f"{x:.3f}"
        if k in ("detection_lag", "supplier_switches", "recovery_days"):
            return f"{x:+.1f}" if signed else f"{x:.1f}"
        return f"{x:+,.0f}" if signed else f"{x:,.0f}"
    lines = []
    for eid, e in result["experiments"].items():
        lines += [f"#### {eid} — {e['name']} ({result['split']} seeds)", "", "| policy | fill rate | lost sales | operating profit | purchase cost | HHI | switches | fill diff vs shared [CI] | profit diff vs shared [CI] |", "|---|---|---|---|---|---|---|---|---|"]
        for pname, d in e["policies"].items():
            s = d["summary"]
            row = [pname] + [f(k, s[k]["mean"]) for k in ("fill_rate", "lost_sales", "operating_profit", "purchase_cost", "supplier_hhi", "supplier_switches")]
            pv = d.get("paired_vs_shared")
            for k in ("fill_rate", "operating_profit"):
                if pv:
                    p = pv[k]
                    ci = p["diff"]["ci"]
                    row.append(f"{f(k, p['diff']['mean'], True)} [{f(k, ci['low'], True)}, {f(k, ci['high'], True)}]" if ci["low"] is not None else f"{f(k, p['diff']['mean'], True)}")
                else:
                    row.append("—")
            lines.append("| " + " | ".join(row) + " |")
        lines.append("")
    return "\n".join(lines)
