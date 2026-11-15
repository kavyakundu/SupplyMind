"""How the new metric definitions surface through the API: versions, honest gaps, old history untouched."""
from supplymind.orm import Run
from test_run_snapshots import AGENT, OUT, run, setup_net


def test_runs_carry_the_metric_version_and_the_accounting_block(env):
    c, _ = env
    n = setup_net(c)
    for policy in (AGENT, {}):
        _, r = run(c, n["id"], policy, dis=OUT)
        m = c.get(f"/api/runs/{r['id']}").json()["metrics"]
        assert m["metrics_version"] == 3 and m["accounting"]["version"] == 2
        assert m["resilience"]["version"] == 3 and m["bullwhip"]["version"] == 2
        assert m["accounting"]["basis"].startswith("accrual")


def test_compare_warns_when_runs_use_different_metric_definitions(env):
    c, Session = env
    n = setup_net(c)
    _, a = run(c, n["id"], AGENT, dis=[])
    _, b = run(c, n["id"], AGENT, dis=OUT)
    assert not any("metric definitions" in w for w in c.post("/api/compare", json={"run_ids": [a["id"], b["id"]]}).json()["warnings"])
    with Session() as db:                                           # make run a look like a run stored before 2026-11-16
        r = db.get(Run, a["id"])
        m = dict(r.metrics)
        m.pop("metrics_version")
        r.metrics = m
        db.commit()
    w = c.post("/api/compare", json={"run_ids": [a["id"], b["id"]]}).json()["warnings"]
    assert any("different metric definitions" in x and "METRICS_METHODOLOGY" in x for x in w)


def test_compare_shows_missing_profit_as_missing_not_zero(env):
    c, _ = env
    n = setup_net(c)
    _, a = run(c, n["id"], AGENT, dis=[])
    _, b = run(c, n["id"], {}, dis=[])                              # legacy run: priced because retailers have a unit_price
    ok = c.post("/api/compare", json={"run_ids": [a["id"], b["id"]]}).json()
    assert all(row["metrics"]["gross_profit"] is not None for row in ok["rows"])


def test_legacy_run_without_prices_compares_without_inventing_zero_profit(env):
    c, Session = env
    n = setup_net(c)
    _, a = run(c, n["id"], AGENT, dis=[])
    _, b = run(c, n["id"], {}, dis=[])
    with Session() as db:                                           # the legacy engine without retailer prices: no profit keys at all
        r = db.get(Run, b["id"])
        m = dict(r.metrics)
        for k in ("revenue", "gross_profit", "operating_profit", "cash_profit"):
            m.pop(k, None)
        r.metrics = m
        db.commit()
    res = c.post("/api/compare", json={"run_ids": [a["id"], b["id"]]})
    assert res.status_code == 200
    rows = {row["run_id"]: row for row in res.json()["rows"]}
    assert rows[b["id"]]["metrics"]["gross_profit"] is None and rows[b["id"]]["delta_vs_first"]["gross_profit"] is None
    assert rows[a["id"]]["metrics"]["gross_profit"] > 0
    assert any("profit is not available" in w for w in res.json()["warnings"])


def test_a_stored_run_is_never_recomputed(env):
    """History is immutable: reading a run returns exactly the stored metrics, whatever the current definitions are."""
    c, Session = env
    n = setup_net(c)
    _, r = run(c, n["id"], AGENT, dis=OUT)
    with Session() as db:
        row = db.get(Run, r["id"])
        m = dict(row.metrics)
        m["gross_profit"], m["resilience"] = 123.0, {"score": 0.5, "recovery_days": 1, "recovered": True, "impact_window_fill_rate": 0.9, "impact_window": [1, 2]}
        row.metrics = m
        db.commit()
    got = c.get(f"/api/runs/{r['id']}").json()["metrics"]
    assert got["gross_profit"] == 123.0 and got["resilience"]["score"] == 0.5


def test_compare_flags_bom_runs_stored_before_the_production_rule_was_fixed(env):
    """PC-06: a run with a manufacturer bom_ratio != 1 that lacks the new conservation fields used the old per-batch rounding."""
    c, Session = env
    n = setup_net(c)
    nodes = [dict(x) for x in n["nodes"]]
    for x in nodes:
        if x["type"] == "manufacturer":
            x["bom_ratio"] = 1.5
    assert c.put(f"/api/networks/{n['id']}", json={"name": "bom", "nodes": nodes, "lanes": n["lanes"]}).status_code == 200
    _, a = run(c, n["id"], AGENT, dis=[])
    _, b = run(c, n["id"], AGENT, dis=OUT)
    ids = [a["id"], b["id"]]
    assert not any("bom_ratio" in w for w in c.post("/api/compare", json={"run_ids": ids}).json()["warnings"])
    with Session() as db:
        r = db.get(Run, a["id"])
        m = dict(r.metrics)
        m["conservation"] = {k: v for k, v in m["conservation"].items() if k not in ("raw_consumed", "finished_produced", "conversion_difference")}
        r.metrics = m
        db.commit()
    w = c.post("/api/compare", json={"run_ids": ids}).json()["warnings"]
    assert any(f"run {a['id']}" in x and "bom_ratio != 1" in x and "§8" in x for x in w)
    assert not any(f"run {b['id']} has a manufacturer" in x for x in w)

