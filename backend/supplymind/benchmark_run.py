"""Runs the PC-09 benchmark experiments through the PC-08 Monte-Carlo implementation (batches, explicit seeds, matched pairs).

    python tools/run_benchmark.py --out ../docs/benchmark_results_v1.0.0.json        (from backend/)

Nothing here changes the engines or the benchmark definition: it only submits batches for the definition in `supplymind.benchmark` and collects
their statistics. The same definition + the same code reproduces the same numbers (everything is seeded).
"""
from __future__ import annotations

import copy
import os
import time
from typing import Any, Callable

from . import benchmark as B
from .engine.metrics import METRICS_VERSION

REPORT_METRICS = ["fill_rate", "service_days", "lost_sales", "operating_profit", "avg_inventory", "min_inventory", "revenue", "gross_profit", "detection_lag", "purchase_cost"]


def _client():
    os.environ.setdefault("SUPPLYMIND_WORKERS", "0")
    os.environ["SUPPLYMIND_MC_SLOTS"] = "100"
    from fastapi.testclient import TestClient
    from sqlalchemy.orm import sessionmaker

    from . import db as dbmod
    from .main import app
    eng = dbmod.make_engine("sqlite:///:memory:")
    dbmod.Base.metadata.create_all(eng)
    Session = sessionmaker(bind=eng, expire_on_commit=False)

    def override():
        s = Session()
        try:
            yield s
        finally:
            s.close()
    app.dependency_overrides[dbmod.get_db] = override
    return TestClient(app), Session, app, dbmod


def _arm(spec: dict | None, default_disruptions: list | None) -> dict | None:
    if spec is None:
        return None
    out: dict[str, Any] = {}
    if "disruptions" in spec:
        out["disruptions"] = spec["disruptions"]
    elif default_disruptions is not None:
        out["disruptions"] = default_disruptions
    if "policy" in spec:
        out["policy"] = spec["policy"]
    return out


def _digest(batch: dict) -> dict[str, Any]:
    r = batch["results"]
    out: dict[str, Any] = {"status": batch["status"], "trials": batch["n_trials"], "completed": r["trials_completed"], "failed": r["trials_failed"],
                           "cancelled": r["trials_cancelled"], "warnings": r["warnings"], "metrics": {}}
    for k in REPORT_METRICS:
        m = r["metrics"].get(k)
        if not m:
            continue
        row = {"treatment": m["treatment"]}
        if "baseline" in m:
            row["baseline"] = m["baseline"]
            row["paired"] = m["paired"]
        out["metrics"][k] = row
    if "service_retained" in r["metrics"]:
        out["metrics"]["service_retained"] = {"treatment": r["metrics"]["service_retained"]["treatment"]}
    out["resilience"] = r["resilience"]
    if "pairing_check" in r:
        out["pairing_check"] = r["pairing_check"]
    return out


def order_amplification(engine: str, disruptions: list[dict], seeds: list[int]) -> dict[str, Any]:
    """Supplementary (direct engine runs on the same seeds): per tier, the peak 7-day ordered volume during days 30-60 divided by the mean 7-day ordered
    volume in the undisturbed days 14-30, for baseline and disruption runs. Not a PC-02/03 metric; it only describes upstream ordering behaviour."""
    from .engine import AgentSimulation, Disruption, LaneSpec, NodeSpec, Simulation
    net = B.benchmark_network()
    nodes = [NodeSpec.from_dict(n) for n in net["nodes"]]
    lanes = [LaneSpec.from_dict(l) for l in net["lanes"]]
    types = {n.key: n.type for n in nodes}
    cls = AgentSimulation if engine == "agent" else Simulation

    def amp(dis: list[dict], seed: int) -> dict[str, float | None]:
        ev = cls(nodes, lanes, B.HORIZON, seed, [Disruption.from_dict(d) for d in dis], {"engine": engine}).run()["events"]
        out: dict[str, float | None] = {}
        for tier in ("retailer", "distributor", "warehouse", "manufacturer"):
            daily = [0.0] * B.HORIZON
            for e in ev:
                if e["type"] == "ORDER_PLACED" and types.get(e["node"]) == tier:
                    daily[e["day"]] += e["qty"]
            wk = [sum(daily[d:d + 7]) for d in range(B.HORIZON - 6)]
            pre = sum(wk[14:24]) / len(wk[14:24])
            out[tier] = max(wk[30:61]) / pre if pre > 0 else None
        return out
    res: dict[str, Any] = {}
    for label, dis in (("baseline", []), ("disrupted", disruptions)):
        runs = [amp(dis, s) for s in seeds]
        res[label] = {t: (sum(r[t] for r in runs if r[t] is not None) / max(1, sum(1 for r in runs if r[t] is not None))) for t in runs[0]}
    return res


def run(engines: tuple[str, ...] = ("agent", "legacy"), trials: int = 30, only: list[str] | None = None, sweep: bool = True,
        log: Callable[[str], None] = lambda s: None) -> dict[str, Any]:
    from . import montecarlo
    client, Session, app, dbmod = _client()
    try:
        net = client.post(f"/api/networks/from-template/{B.BENCHMARK_ID}").json()
        seeds = B.SEEDS[:trials]
        out: dict[str, Any] = {"benchmark": {"id": B.BENCHMARK_ID, "version": B.BENCHMARK_VERSION, "definition_hash": B.definition_hash(), "horizon": B.HORIZON,
                                             "seeds": seeds, "trials": len(seeds), "metrics_version": METRICS_VERSION}, "engines": {}}
        for engine in engines:
            res: dict[str, Any] = {}
            plan = [(e["id"], e["name"], e["mode"], e["disruptions"], e["baseline"], e["treatment"], e["expect"]) for e in B.EXPERIMENTS if not only or e["id"] in only]
            if sweep and (not only or "B" in only):
                for days in B.SWEEP_OUTAGE_DAYS:
                    d = [{**B.OUTAGE_S1, "duration": days}]
                    plan.append((f"B-{days}d", f"Primary supplier outage ({days} days)", "paired", d, {"disruptions": []}, {}, "dose-response of Experiment B"))
            for eid, name, mode, dis, baseline, treatment, expect in plan:
                t0 = time.perf_counter()
                sc = client.post("/api/scenarios", json={"network_id": net["id"], "name": f"{eid} {engine}", "horizon": B.HORIZON, "seed": seeds[0],
                                                         "disruptions": dis, "policy": {"engine": engine}})
                assert sc.status_code == 201, sc.text
                body: dict[str, Any] = {"name": f"benchmark {B.BENCHMARK_VERSION} {eid} ({engine})", "mode": mode, "trials": len(seeds), "seed_strategy": "explicit", "seeds": seeds}
                if mode == "paired":
                    body["baseline"] = _arm(baseline, None)
                    body["treatment"] = _arm(treatment, None) or {}
                bt = client.post(f"/api/scenarios/{sc.json()['id']}/batches", json=body)
                assert bt.status_code == 201, bt.text
                montecarlo.run_all_trials(Session)
                full = client.get(f"/api/batches/{bt.json()['id']}").json()
                res[eid] = {"name": name, "expect": expect, "mode": mode, "disruptions": dis, "seconds": round(time.perf_counter() - t0, 1), **_digest(full)}
                if eid == "E":
                    res[eid]["order_amplification"] = order_amplification(engine, dis, seeds[: min(10, len(seeds))])
                log(f"{engine} {eid}: {res[eid]['completed']}/{len(seeds)} trials in {res[eid]['seconds']} s")
            out["engines"][engine] = res
        return out
    finally:
        app.dependency_overrides.clear()


def markdown(result: dict[str, Any]) -> str:
    """Compact tables of the headline metrics (means, paired differences with their intervals)."""
    def f(k, x, signed=False):
        if x is None:
            return "—"
        if k in ("fill_rate", "service_days"):
            return f"{x * 100:+.2f} pts" if signed else f"{x * 100:.2f}%"
        return f"{x:+,.0f}" if signed else f"{x:,.0f}"
    lines = []
    for eng, res in result["engines"].items():
        lines += [f"### {eng} engine", "", "| Exp | metric | baseline mean | treatment mean | mean difference [95 % CI] | better / worse / equal | n |", "|---|---|---|---|---|---|---|"]
        for eid, r in res.items():
            for k in ("fill_rate", "lost_sales", "operating_profit", "min_inventory"):
                m = r["metrics"].get(k)
                if not m:
                    continue
                if "paired" in m:
                    p = m["paired"]
                    d = p["diff"]
                    ci = f"[{f(k, d['ci']['low'], True)}, {f(k, d['ci']['high'], True)}]" if d["ci"]["low"] is not None else "—"
                    lines.append(f"| {eid} | {k} | {f(k, p['mean_baseline'])} | {f(k, p['mean_treatment'])} | {f(k, d['mean'], True)} {ci} | {p['better']} / {p['worse']} / {p['ties']} | {p['n']} |")
                else:
                    t = m["treatment"]
                    lines.append(f"| {eid} | {k} | — | {f(k, t['mean'])} (sd {f(k, t['sd'])}) | — | — | {t['n']} |")
        lines.append("")
    return "\n".join(lines)
