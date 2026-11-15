"""PC-42: resilience recovery must not be declared while the disruption's effects are still travelling through the chain.

Controlled series are hand-calculated (100 units/day demand, reference stock 1,000 units, disruption window days 30-49).
The root cause being tested: v2 declared recovery on the first 5 consecutive non-degraded days after the disruption ended; downstream stock-outs
that arrive later (after a quiet spell) were then outside the evaluation window and the trial was labelled `absorbed`."""
import pytest

from supplymind import benchmark as B
from supplymind import montecarlo
from supplymind.engine import AgentSimulation, Disruption, LaneSpec, NodeSpec, Simulation
from supplymind.engine.metrics import DEPLETION_FRACTION, METRICS_VERSION, compute_resilience

H = 120


class D:
    def __init__(self, start, duration, type="supplier_outage"):
        self.start, self.duration, self.type = start, duration, type


def series(served=None, inventory=None, demand=100, H=H, with_inventory=True):
    """`served`/`inventory`: {day: value} overrides on top of full service and 1,000 units of stock."""
    served, inventory = served or {}, inventory or {}
    out = []
    for d in range(H):
        row = {"day": d, "demand": demand, "served": served.get(d, demand)}
        if with_inventory:
            row["inventory"] = inventory.get(d, 1000)
        out.append(row)
    return out


def span(a, b, v):
    return {d: v for d in range(a, b)}


def ep0(r):
    return r["episodes"][0]


# ---------------------------------------------------------------------------------------------------- the defect, by hand
def test_delayed_stockouts_after_a_quiet_spell_are_not_called_absorbed():
    """Outage 30-49. Service is perfect until day 55 (stock carries it), then 14 days at 70 %, while system stock stays below 50 % until day 71."""
    ts = series(served=span(56, 70, 70), inventory={**span(35, 72, 100)})
    r = compute_resilience(ts, H, [D(30, 20)])
    e = ep0(r)
    assert e["disruption_end"] == 50 and e["service_quiet_day"] == 50          # the v2 rule would have declared recovery at day 50 (recovery_days 0, absorbed)
    assert e["impact_end"] == 72 and e["recovery_days"] == 22                    # v3: stock is rebuilt on day 72 and the next 5 days are clean
    assert e["post_disruption_shortfall_units"] == pytest.approx(14 * 30) == e["shortfall_units"]       # 420 units, all of it after the disruption ended
    assert e["delayed_impact"] is True and e["inventory_depleted"] is True and e["min_inventory_ratio"] == 0.1
    assert e["during_fill"] == 1.0                                               # nothing visible inside the disruption window itself
    assert r["outcome"] == "recovered" and r["recovered"] is True and r["delayed_impact"] is True
    assert r["loss_ratio"] == pytest.approx(420 / 2000) and r["index"] == pytest.approx(0.79) and r["score"] == pytest.approx(0.79)
    assert e["horizon_ended_before_recovery"] is False and e["absorbed"] is False


def test_v2_behaviour_is_still_reproducible_from_the_same_series_without_stock_data():
    ts = series(served=span(56, 70, 70), with_inventory=False)                   # no inventory column: service-only rule, as in v2
    r = compute_resilience(ts, H, [D(30, 20)])
    assert ep0(r)["recovery_days"] == 0 and r["outcome"] == "absorbed"           # exactly the misclassification; the note says why it can happen
    assert any("service only" in n for n in r["notes"]) and r["reference"]["inventory"] is None


def test_truly_absorbed_outage_stays_absorbed():
    ts = series(inventory=span(30, 60, 700))                                      # stock dips to 70 % (above the 50 % depletion line); service never drops
    r = compute_resilience(ts, H, [D(30, 20)])
    e = ep0(r)
    assert r["outcome"] == "absorbed" and r["index"] == 1.0 and r["loss_ratio"] == 0.0 and e["recovery_days"] == 0 and e["impact_end"] == 50
    assert e["delayed_impact"] is False and e["inventory_depleted"] is False and r["delayed_impact"] is False


def test_service_held_but_stock_run_down_is_absorbed_with_a_longer_impact_window():
    ts = series(inventory={**span(35, 60, 200)})                                  # stock down to 20 % until day 59, service never drops
    r = compute_resilience(ts, H, [D(30, 20)])
    e = ep0(r)
    assert r["outcome"] == "absorbed" and r["index"] == 1.0                       # no service was lost
    assert e["inventory_depleted"] is True and e["impact_end"] == 60 and e["recovery_days"] == 10 and e["delayed_impact"] is False
    assert e["service_quiet_day"] == 50                                           # the disruption ended, service never suffered, stock was rebuilt later


def test_fast_recovery():
    ts = series(served=span(30, 40, 50), inventory=span(30, 42, 300))             # outage 30-39 halves service; stock back on day 42
    r = compute_resilience(ts, H, [D(30, 10)])
    e = ep0(r)
    assert e["disruption_end"] == 40 and e["impact_end"] == 42 and e["recovery_days"] == 2
    assert e["shortfall_units"] == pytest.approx(500) and r["loss_ratio"] == pytest.approx(0.5) and r["outcome"] == "recovered"


def test_slow_recovery_is_longer_than_the_service_recovery_when_stock_lags():
    ts = series(served=span(30, 40, 50), inventory=span(30, 80, 300))            # service returns at once, stock only on day 80
    r = compute_resilience(ts, H, [D(30, 10)])
    e = ep0(r)
    assert e["service_quiet_day"] == 40 and e["impact_end"] == 80 and e["recovery_days"] == 40
    assert e["shortfall_units"] == pytest.approx(500)                              # the slow stock rebuild adds no service loss by itself


def test_effects_continuing_beyond_the_horizon_are_reported_as_unresolved_not_as_recovery():
    ts = series(served=span(56, 120, 70), inventory=span(35, 120, 100))
    r = compute_resilience(ts, H, [D(30, 20)])
    e = ep0(r)
    assert r["outcome"] == "not_recovered" and r["recovered"] is False and r["recovery_days"] is None
    assert e["impact_end"] is None and e["horizon_ended_before_recovery"] is True and e["delayed_impact"] is True
    assert e["shortfall_units"] == pytest.approx(64 * 30) and r["loss_ratio"] == pytest.approx(64 * 30 / 2000) == 0.96 and r["index"] == pytest.approx(0.04)


def test_service_fine_but_stock_still_depleted_at_the_horizon_is_flagged_unresolved():
    ts = series(inventory=span(35, 120, 100))                                      # stock never rebuilt; service has not (yet) suffered
    r = compute_resilience(ts, H, [D(30, 20)])
    e = ep0(r)
    assert e["horizon_ended_before_recovery"] is True and e["impact_end"] is None and r["outcome"] == "not_recovered"
    assert r["index"] == 1.0 and e["shortfall_units"] == 0                          # no service was lost: the flag says the effect has not ended, not that service failed


def test_a_disruption_that_reaches_the_horizon_is_censored_as_before():
    r = compute_resilience(series(served=span(100, 120, 50)), H, [D(100, 50)])
    assert ep0(r)["censored"] is True and r["outcome"] == "not_recovered" and ep0(r)["horizon_ended_before_recovery"] is True


def test_overlapping_disruptions_form_one_episode_and_the_aftermath_is_counted_once():
    ts = series(served=span(60, 72, 60), inventory=span(35, 75, 100))
    r = compute_resilience(ts, H, [D(30, 20), D(40, 20)])                           # windows 30-49 and 40-59 overlap: one episode 30-59
    assert len(r["episodes"]) == 1
    e = ep0(r)
    assert (e["start"], e["disruption_end"], e["disruptions"]) == (30, 60, 2)
    assert e["impact_end"] == 75 and e["delayed_impact"] is True and e["shortfall_units"] == pytest.approx(12 * 40)
    assert r["loss_ratio"] == pytest.approx(480 / 3000)                              # normal service of the merged window (30 days x 100)


def test_two_separate_episodes_are_judged_separately():
    ts = series(served={**span(56, 62, 70), **span(86, 90, 50)}, inventory={**span(35, 66, 100), **span(80, 90, 100)})
    r = compute_resilience(ts, H, [D(30, 20), D(80, 5)])
    a, b = r["episodes"]
    assert a["impact_end"] == 66 and a["delayed_impact"] is True and a["shortfall_units"] == pytest.approx(180) and b["start"] == 80
    assert b["impact_end"] == 90 and b["delayed_impact"] is True and b["post_disruption_shortfall_units"] == pytest.approx(200) and r["totals"]["post_disruption_shortfall_units"] == pytest.approx(a["post_disruption_shortfall_units"] + b["post_disruption_shortfall_units"])


def test_a_partial_disruption_with_a_small_effect_is_judged_by_its_effect():
    ts = series(served=span(40, 44, 96), inventory=span(30, 55, 600))               # 4 % shortfall for 4 days: 16 units; stock never below 50 %
    r = compute_resilience(ts, H, [D(30, 20)])
    assert r["index"] == pytest.approx(1 - 16 / 2000) and r["outcome"] == "absorbed"   # index >= 0.99 and no degraded 3-day stretch (96 % > 95 %)
    assert ep0(r)["delayed_impact"] is False


def test_no_disruption_is_never_called_absorbed_even_with_depleted_stock():
    r = compute_resilience(series(inventory=span(60, 90, 50)), H, [])
    assert r["outcome"] == "no_disruption" and r["applicable"] is False and r["index"] is None and r["delayed_impact"] is False


def test_the_unclipped_loss_ratio_and_the_clipped_index_are_both_kept():
    r = compute_resilience(series(served=span(56, 106, 40), inventory=span(35, 110, 100)), H, [D(30, 20)])   # 50 days x 60 units lost = 3,000
    assert r["loss_ratio"] == pytest.approx(3000 / 2000) == 1.5                     # unclipped: more than the disruption window's whole normal service
    assert r["index"] == 0.0 and r["score"] == 0.0 and r["outcome"] == "recovered" and ep0(r)["impact_end"] == 110


def test_a_short_pre_disruption_history_gives_no_stock_reference_and_says_so():
    r = compute_resilience(series(served=span(14, 20, 50), inventory=span(14, 30, 50)), H, [D(14, 6)])         # only 4 undisturbed days after warm-up
    assert r["reference"]["basis"] == "assumed_full_service" and r["reference"]["inventory"] is None
    assert any("service only" in n for n in r["notes"])


def test_definition_constants_and_versions():
    assert METRICS_VERSION == 3 and DEPLETION_FRACTION == 0.5
    r = compute_resilience(series(), H, [D(30, 5)])
    assert r["version"] == 3 and r["parameters"]["depletion_fraction"] == 0.5 and r["reference"]["depleted_below"] == 500


def test_results_are_bounded_and_deterministic_for_random_series():
    import random
    rnd = random.Random(7)
    for _ in range(100):
        ts = [{"day": d, "demand": 100, "served": rnd.randint(0, 100), "inventory": rnd.randint(0, 1500)} for d in range(H)]
        dis = [D(rnd.randint(20, 80), rnd.randint(1, 30)) for _ in range(rnd.randint(1, 3))]
        a, b = compute_resilience(ts, H, dis), compute_resilience(ts, H, dis)
        assert a == b and 0.0 <= a["index"] <= 1.0
        for e in a["episodes"]:
            assert (e["impact_end"] is None) == (not e["recovered"]) and (e["impact_end"] is None or e["impact_end"] >= e["disruption_end"])


# ---------------------------------------------------------------------------------------------------- the benchmark, both engines
NET = B.benchmark_network()
NODES = [NodeSpec.from_dict(n) for n in NET["nodes"]]
LANES = [LaneSpec.from_dict(l) for l in NET["lanes"]]
ENG = {"agent": AgentSimulation, "legacy": Simulation}
SEEDS = B.SEEDS[:6]


def go(engine, dis, seed):
    return ENG[engine](NODES, LANES, B.HORIZON, seed, [Disruption.from_dict(d) for d in dis], {"engine": engine}).run()


@pytest.mark.parametrize("engine", ["legacy", "agent"])
def test_the_20_day_outage_is_no_longer_absorbed_and_the_delay_is_visible(engine):
    for s in SEEDS:
        m = go(engine, [B.OUTAGE_S1], s)["metrics"]["resilience"]
        e = m["episodes"][0]
        assert m["outcome"] in ("recovered", "not_recovered") and m["delayed_impact"] is True, (engine, s)
        assert e["during_fill"] >= 0.97 and e["post_disruption_shortfall_units"] > 300                  # nothing visible during the outage, the loss comes after
        assert e["impact_end"] is None or e["impact_end"] >= 65                                          # the corrected impact ends only after stock is rebuilt
        assert e["inventory_depleted"] is True and m["loss_ratio"] > 0.1


@pytest.mark.parametrize("engine", ["legacy", "agent"])
def test_short_outages_and_mild_partial_disruptions_are_still_absorbed(engine):
    for dis in ([{**B.OUTAGE_S1, "duration": 5}], [{**B.OUTAGE_S1, "duration": 10}] if engine == "agent" else [{**B.OUTAGE_S1, "duration": 5}]):
        for s in SEEDS:
            m = go(engine, dis, s)["metrics"]["resilience"]
            assert m["outcome"] == "absorbed" and m["index"] == 1.0 and m["delayed_impact"] is False, (engine, dis[0]["duration"], s)
    if engine == "agent":                                                                                 # a 30 % supplier shortfall is partial: judged by its effect
        m = go(engine, [{**B.OUTAGE_S1, "magnitude": 0.3}], SEEDS[0])["metrics"]["resilience"]
        assert m["outcome"] == "absorbed"


@pytest.mark.parametrize("engine", ["legacy", "agent"])
def test_longer_outages_take_longer_to_recover_and_may_not_recover_within_the_horizon(engine):
    end = {}
    for days in (10, 20, 40):
        e = go(engine, [{**B.OUTAGE_S1, "duration": days}], SEEDS[0])["metrics"]["resilience"]["episodes"][0]
        end[days] = e
    when = {d: (e["impact_end"] if e["impact_end"] is not None else 10**6) for d, e in end.items()}
    assert when[10] < when[20] < when[40], when                                                        # the impact lasts longer the longer the outage
    if engine == "legacy":                                                                             # stock is still not rebuilt 50 days after a 40-day outage
        assert end[40]["horizon_ended_before_recovery"] is True and end[40]["impact_end"] is None


@pytest.mark.parametrize("engine", ["legacy", "agent"])
def test_healthy_and_combined_runs(engine):
    assert go(engine, [], SEEDS[0])["metrics"]["resilience"]["outcome"] == "no_disruption"
    f = go(engine, B.COMBINED, SEEDS[0])["metrics"]["resilience"]
    assert len(f["episodes"]) == 1 and f["episodes"][0]["disruptions"] == 2 and f["outcome"] in ("recovered", "not_recovered") and f["delayed_impact"] is True


@pytest.mark.parametrize("engine", ["legacy", "agent"])
def test_no_trial_is_called_absorbed_when_its_matched_baseline_shows_a_loss(engine):
    """PC-42 consistency check against the PC-08 matched pairs (the benchmark's own experiments, 6 seeds each)."""
    for exp in B.EXPERIMENTS:
        if exp["mode"] != "paired" or exp["id"] in ("C", "C2"):
            continue
        n_abs_loss = 0
        for s in SEEDS:
            base, hit = go(engine, [], s)["metrics"], go(engine, exp["disruptions"], s)["metrics"]
            extra = hit["lost_sales"] - base["lost_sales"]
            tolerated = (1 - 0.99) * hit["resilience"]["totals"]["disruption_reference_units"] + montecarlo.ABSORBED_CHECK_UNITS      # the label's own 1 % allowance
            if hit["resilience"]["outcome"] == "absorbed" and extra > tolerated:
                n_abs_loss += 1
                # Known residual (documented): a small, localised stock-out after a quiet spell while system stock stays above 50 % is not seen by the
                # single-run label. It must stay marginal (agent D2 seed 1003: 43 units against a 41-unit tolerance), never a material loss.
                assert extra <= 2 * tolerated, (engine, exp["id"], s, extra, tolerated)
        assert n_abs_loss == 0 or exp["id"] in ("D1", "D2"), (engine, exp["id"], n_abs_loss)       # the outage experiments (B, F) and E have none at all


def test_the_batch_reports_the_consistency_check_and_the_delayed_impact_counts(env):
    c, Session = env
    net = c.post(f"/api/networks/from-template/{B.BENCHMARK_ID}").json()
    sc = c.post("/api/scenarios", json={"network_id": net["id"], "name": "B", "horizon": B.HORIZON, "seed": 1, "disruptions": [B.OUTAGE_S1], "policy": {"engine": "agent"}}).json()["id"]
    b = c.post(f"/api/scenarios/{sc}/batches", json={"mode": "paired", "trials": 4, "seed_strategy": "explicit", "seeds": B.SEEDS[:4], "baseline": {"disruptions": []}}).json()
    montecarlo.run_all_trials(Session)
    res = c.get(f"/api/batches/{b['id']}").json()["results"]["resilience"]
    assert res["delayed_impact_trials"] == 4 and res["paired_consistency"]["absorbed_despite_paired_loss"] == 0 and res["paired_consistency"]["pairs"] == 4
    assert sum(res["treatment_outcomes"].values()) == 4 and "absorbed" not in res["treatment_outcomes"]
    t = c.get(f"/api/batches/{b['id']}/trials/0").json()["result"]["treatment"]
    assert t["delayed_impact"] is True and t["impact_end"] >= 65 and t["resilience_index"] < 0.9 and t["horizon_ended_before_recovery"] is False


# ---------------------------------------------------------------------------------------------------- compatibility with stored history
def test_new_runs_are_stamped_v3_and_stored_v2_runs_are_returned_unchanged(env):
    from sqlalchemy import select
    from supplymind.orm import Run
    from test_run_snapshots import run as make_run, setup_net
    c, Session = env
    n = setup_net(c)
    _, r = make_run(c, n["id"], {"engine": "agent"})
    assert r["metrics"]["metrics_version"] == 3 and r["metrics"]["resilience"]["version"] == 3
    with Session() as db:                                                    # pretend this run was stored by the previous release
        row = db.get(Run, r["id"])
        m = dict(row.metrics)
        old = {**m["resilience"], "version": 2}
        for k in ("delayed_impact",):
            old.pop(k, None)
        m["resilience"], m["metrics_version"] = old, 2
        row.metrics = m
        db.commit()
    again = c.get(f"/api/runs/{r['id']}").json()
    assert again["metrics"]["resilience"] == old and again["metrics"]["metrics_version"] == 2           # never recomputed or reinterpreted
    _, other = make_run(c, n["id"], {"engine": "agent"}, seed=9, name="new")
    w = c.post("/api/compare", json={"run_ids": [r["id"], other["id"]]}).json()["warnings"]
    assert any("different metric definitions" in x and "PC-42" in x for x in w)
