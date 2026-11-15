"""PC-10 controlled experiments: decision policies compared on the PC-09 benchmark through the PC-08 matched-pair batches.

    python tools/run_policy_experiments.py --split development --out ../docs/policy_experiments_development.json
    python tools/run_policy_experiments.py --split validation  --out ../docs/policy_experiments_v1.0.0.json

The policies are defined here, from the role/trade-off descriptions in docs/AGENT_POLICY_METHODOLOGY.md, BEFORE any result is looked at;
`development` seeds (2000-2029) may be used to find bugs or to revise a definition; `validation` seeds (the benchmark's 1000-1029) are used once, on the frozen
`POLICY_SET_VERSION`, and everything that was run is reported. Treatment = a policy, baseline = the shared (pre-PC-10) policy on the SAME seed and disruption.
"""
from __future__ import annotations

import hashlib
import json
import time
from typing import Any, Callable

from . import benchmark as B

POLICY_SET_VERSION = "1.0.0"
DEVELOPMENT_SEEDS = [2000 + i for i in range(30)]
VALIDATION_SEEDS = B.SEEDS

POLICIES: dict[str, dict[str, Any]] = {
    "shared": {},                                                                       # the pre-PC-10 rule (reference)
    "role": {"decision_policy": "role"},                                                # role-specific objectives (and role-default sourcing)
    "single": {"sourcing": "single"},                                                   # shared weights, one supplier per order, no backup
    "multi": {"sourcing": "diversified"},                                               # shared weights, diversified allocation
    "reliability": {"selection_profile": "reliability"},                                # reliability-focused weights, primary/backup
    "cost": {"selection_profile": "cost"},                                              # cost-focused weights, primary/backup
    "risk_aware": {"selection_profile": "risk_aware", "sourcing": "diversified"},       # risk-penalised score with diversified allocation
}
ORDER = ["role", "single", "multi", "reliability", "cost", "risk_aware"]

EXPERIMENTS = {
    "A": ("Healthy operations", []),
    "B": ("Primary supplier outage (20 d)", [B.OUTAGE_S1]),
    "B-40d": ("Primary supplier outage (40 d)", [{**B.OUTAGE_S1, "duration": 40}]),
    "F": ("Combined outage + transport delay", B.COMBINED),
}
REPORT = ["fill_rate", "service_days", "lost_sales", "operating_profit", "purchase_cost", "transport_cost", "avg_inventory", "min_inventory", "supplier_hhi",
          "supplier_switches", "detection_lag", "resilience_index"]


def policy_set_hash() -> str:
    return hashlib.sha256(json.dumps({"v": POLICY_SET_VERSION, "p": POLICIES, "e": {k: v[1] for k, v in EXPERIMENTS.items()}, "b": B.definition_hash()},
                                     sort_keys=True).encode()).hexdigest()[:16]


def run(split: str = "validation", trials: int = 30, only: list[str] | None = None, policies: list[str] | None = None,
        log: Callable[[str], None] = lambda s: None) -> dict[str, Any]:
    from . import benchmark_run as BR
    from . import montecarlo
    from .engine.metrics import METRICS_VERSION
    seeds = (DEVELOPMENT_SEEDS if split == "development" else VALIDATION_SEEDS)[:trials]
    client, Session, app, dbmod = BR._client()
    try:
        net = client.post(f"/api/networks/from-template/{B.BENCHMARK_ID}").json()
        out: dict[str, Any] = {"policy_set": {"version": POLICY_SET_VERSION, "hash": policy_set_hash(), "policies": POLICIES}, "benchmark": {"version": B.BENCHMARK_VERSION,
                               "definition_hash": B.definition_hash()}, "split": split, "seeds": seeds, "metrics_version": METRICS_VERSION, "experiments": {}}
        for eid, (name, dis) in EXPERIMENTS.items():
            if only and eid not in only:
                continue
            res: dict[str, Any] = {"name": name, "disruptions": dis, "policies": {}}
            sc = client.post("/api/scenarios", json={"network_id": net["id"], "name": f"policy {eid}", "horizon": B.HORIZON, "seed": seeds[0], "disruptions": dis,
                                                     "policy": {"engine": "agent"}}).json()["id"]
            for pname in (["shared"] + [p for p in ORDER if not policies or p in policies]):
                t0 = time.perf_counter()
                body: dict[str, Any] = {"name": f"{eid} {pname}", "trials": len(seeds), "seed_strategy": "explicit", "seeds": seeds}
                if pname == "shared":
                    body["mode"] = "monte_carlo"
                else:
                    body.update(mode="paired", baseline={"disruptions": dis, "policy": {}}, treatment={"policy": POLICIES[pname]})
                r = client.post(f"/api/scenarios/{sc}/batches", json=body)
                assert r.status_code == 201, r.text
                montecarlo.run_all_trials(Session)
                full = client.get(f"/api/batches/{r.json()['id']}").json()
                rs = full["results"]
                d: dict[str, Any] = {"status": full["status"], "completed": rs["trials_completed"], "failed": rs["trials_failed"], "seconds": round(time.perf_counter() - t0, 1),
                                     "metrics": {}, "resilience": rs["resilience"], "warnings": rs["warnings"]}
                for k in REPORT:
                    m = rs["metrics"].get(k)
                    if m:
                        d["metrics"][k] = {"treatment": m["treatment"], **({"baseline": m["baseline"], "paired": m["paired"]} if "paired" in m else {})}
                res["policies"][pname] = d
                log(f"{split} {eid} {pname}: {d['completed']}/{len(seeds)} in {d['seconds']} s")
            out["experiments"][eid] = res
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
        if k in ("detection_lag", "supplier_switches"):
            return f"{x:+.1f}" if signed else f"{x:.1f}"
        return f"{x:+,.0f}" if signed else f"{x:,.0f}"
    lines = []
    for eid, e in result["experiments"].items():
        lines += [f"#### {eid} — {e['name']} ({result['split']} seeds)", "", "| policy | metric | shared (mean) | policy (mean) | paired difference [95 % CI] | better / worse / equal |", "|---|---|---|---|---|---|"]
        for pname, d in e["policies"].items():
            if pname == "shared":
                continue
            for k in ("fill_rate", "lost_sales", "operating_profit", "purchase_cost", "supplier_hhi", "supplier_switches"):
                m = d["metrics"].get(k)
                if not m or "paired" not in m:
                    continue
                p = m["paired"]
                ci = p["diff"]["ci"]
                cis = f"[{f(k, ci['low'], True)}, {f(k, ci['high'], True)}]" if ci["low"] is not None else "—"
                win = f"{p['better']} / {p['worse']} / {p['ties']}" if p["better"] is not None else "—"
                lines.append(f"| {pname} | {k} | {f(k, p['mean_baseline'])} | {f(k, p['mean_treatment'])} | {f(k, p['diff']['mean'], True)} {cis} | {win} |")
        lines.append("")
    return "\n".join(lines)
