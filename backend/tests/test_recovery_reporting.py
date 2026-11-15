"""PC-52: recovery-time reporting. Hand-calculated series (pure functions) first, then both engines, then the Monte-Carlo aggregation and the API.
PC-52 classifies what PC-42 decided (it has no recovery rule of its own); the tests also prove that it never disagrees with PC-42. Definitions: docs/METRICS_METHODOLOGY.md section 12."""
import pytest

from supplymind import montecarlo
from supplymind.engine import AgentSimulation, Disruption, LaneSpec, NodeSpec, Simulation, TEMPLATES
from supplymind.engine import recovery as R
from supplymind.engine.metrics import compute_resilience
from test_montecarlo import OUTAGE_ALL, batch, fast, net, scenario, trials  # noqa: F401  (fixtures and helpers)
from test_resilience_v3 import D, H, series, span

T = TEMPLATES["four_tier"]()


def rep(ts, dis, horizon=H):
    return R.report(compute_resilience(ts, horizon, dis), horizon)


def ep(r, i=0):
    return r["episodes"][i]


def recovers_after(k, inventory=None, **kw):
    """Disruption 30-39 halves service; days 40..40+k-1 are still degraded (80 %), service is normal from day 40+k: PC-42 recovers on day 40+k, i.e. recovery_days = k."""
    served = {**span(30, 40, 50), **span(40, 40 + k, 80)}
    return rep(series(served=served, **kw), [D(30, 10)])


def never_recovers():
    return rep(series(served=span(40, H, 70)), [D(30, 10)])


# ---------------------------------------------------------------------------------------------------- 1-3: the three outcomes, exact
def test_recovery_on_the_first_eligible_day_is_zero_days_and_confirmed_four_days_later():
    r = rep(series(), [D(30, 10)])                                              # service never drops: the disruption ends on day 40 and day 40 starts a settled stretch
    e = ep(r)
    assert r["outcome"] == "recovered" and (e["start"], e["end"]) == (30, 40)
    assert e["outcome"] == "recovered" and e["recovery_days"] == 0 and e["days_to_confirm"] == 4 and e["censoring"] is None and e["reason"] is None
    assert e["observation_days"] == 80 and r["recovery_days_required"] == 5


def test_recovery_after_several_days_hand_calculation():
    """Days 30-39: 50 served of 100. Days 40-44: 80 (fill .8 < .95: still degraded). From day 45: 100. First day >= 40 starting 5 settled days = 45 -> recovery_days = 45 - 40 = 5."""
    r = recovers_after(5)
    e = ep(r)
    assert (e["outcome"], e["recovery_days"], e["days_to_confirm"]) == ("recovered", 5, 9)
    assert compute_resilience(series(served={**span(30, 40, 50), **span(40, 45, 80)}), H, [D(30, 10)])["episodes"][0]["recovery_days"] == 5      # PC-42 says the same


def test_a_trial_that_never_recovers_is_right_censored_with_no_duration():
    r = never_recovers()
    e = ep(r)
    assert r["outcome"] == "not_recovered" and e["outcome"] == "not_recovered" and e["recovery_days"] is None and e["days_to_confirm"] is None
    assert e["censoring"] == "horizon" and e["reason"] is None and e["binding_condition"] == "service"           # service itself never settled
    assert e["observation_days"] == 80


def test_the_different_reasons_for_right_censoring_are_distinguished():
    reach = rep(series(served=span(100, H, 50)), [D(100, 50)])                                                  # the disruption is still active when the horizon arrives
    close = rep(series(), [D(112, 5)])                                                                          # ends on day 117: only 3 days left, a 5-day stretch cannot be observed
    inter = rep(series(served={**span(30, 40, 50), **span(40, 44, 80)}), [D(30, 10), D(44, 3)])                # the next episode begins before the first recovers
    assert (ep(reach)["outcome"], ep(reach)["censoring"]) == ("not_recovered", "disruption_active_at_horizon")
    assert (ep(close)["outcome"], ep(close)["censoring"], ep(close)["recovery_days"]) == ("not_recovered", "horizon_too_close", None)
    assert (ep(inter)["outcome"], ep(inter)["censoring"]) == ("not_recovered", "next_episode_began")
    assert (ep(inter, 1)["outcome"], ep(inter, 1)["recovery_days"]) == ("recovered", 0)                         # the second episode is judged on its own


# ---------------------------------------------------------------------------------------------------- 4-5: aggregation keeps every trial
def mixed_arm():
    ks = [0, 2, 2, 5, 5, 9]
    return [recovers_after(k) for k in ks] + [never_recovers() for _ in range(3)] + [recovers_after(3, with_inventory=False)]       # + 1 unmeasurable (no stock baseline)


def test_a_mix_of_recovered_unrecovered_and_unmeasurable_trials_keeps_every_trial_in_the_denominators():
    a = R.aggregate(mixed_arm())
    e = a["episodes"][0]
    assert (a["trials"], a["trials_disrupted"], a["trials_not_applicable"], a["trials_without_recovery_record"]) == (10, 10, 0, 0)
    assert a["trial_outcomes"]["recovered"] == 6 and a["trial_outcomes"]["not_recovered"] == 3 and a["trial_outcomes"]["unmeasurable"] == 1
    assert (e["eligible_trials"], e["recovered"], e["not_recovered"], e["unmeasurable"], e["measurable_trials"]) == (10, 6, 3, 1, 9)
    assert e["not_recovered_censoring"] == {"horizon": 3} and e["unmeasurable_reasons"] == {"no_pre_disruption_stock_baseline": 1}
    assert e["recovery_rate_of_measurable"] == 0.6667 and e["recovery_rate_of_all_eligible"] == 0.6                      # 6/9 and 6/10: the unrecovered trials are in both
    d = e["recovered_days"]
    assert d["scope"] == "recovered trials only" and d["n"] == 6 and d["mean"] == 3.8333 and d["median"] == 3.5 and (d["min"], d["max"]) == (0, 9)   # (0+2+2+5+5+9)/6, (2+5)/2
    assert d["p25"] is None and d["p75"] is None and d["p90"] is None and "fewer than 10" in d["percentiles_note"]        # too few recovered trials for percentiles
    assert {k: v["recovered_within"] for k, v in e["recovery_by_day"].items()} == {"0": 1, "5": 5, "10": 6, "20": 6, "30": 6}
    assert e["recovery_by_day"]["5"]["share"] == 0.5556 and e["recovery_by_day"]["5"]["of_measurable"] == 9 and "ONLY" in e["note"]


def test_percentiles_appear_only_with_enough_recovered_trials():
    a = R.aggregate([recovers_after(k) for k in range(10)])["episodes"][0]["recovered_days"]                          # recovery days 0..9
    assert a["n"] == 10 and a["mean"] == 4.5 and a["median"] == 4.5 and (a["p25"], a["p75"], a["p90"]) == (2.25, 6.75, 8.1) and a["percentiles_note"] is None


def test_a_batch_in_which_no_trial_recovers_has_no_duration_statistics_not_zeros():
    a = R.aggregate([never_recovers() for _ in range(8)])
    e = a["episodes"][0]
    assert (e["eligible_trials"], e["recovered"], e["not_recovered"], e["measurable_trials"]) == (8, 0, 8, 8)
    assert e["recovery_rate_of_measurable"] == 0.0 and e["recovery_rate_of_all_eligible"] == 0.0
    d = e["recovered_days"]
    assert d["n"] == 0 and d["mean"] is None and d["median"] is None and d["min"] is None and d["max"] is None and d["p25"] is None
    assert all(v["share"] == 0.0 and v["recovered_within"] == 0 for v in e["recovery_by_day"].values())               # a rate of zero, not a missing one


# ---------------------------------------------------------------------------------------------------- 6-7: missing data
def test_missing_baseline_data_is_unmeasurable_not_a_computed_recovery():
    early = rep(series(), [D(12, 5)])                                                                            # fewer than 7 undisturbed days after the 10-day warm-up
    assert early["outcome"] == "unmeasurable" and ep(early)["reason"] == "no_pre_disruption_service_baseline" and ep(early)["recovery_days"] is None
    assert compute_resilience(series(), H, [D(12, 5)])["episodes"][0]["recovery_days"] is not None                  # PC-42 itself still computes one, against an ASSUMED 100 % reference
    no_stock = rep(series(with_inventory=False), [D(30, 10)])
    assert no_stock["outcome"] == "unmeasurable" and ep(no_stock)["reason"] == "no_pre_disruption_stock_baseline" and ep(no_stock)["recovery_days"] is None


def test_missing_disruption_or_daily_data_never_raises_and_never_produces_a_duration():
    assert R.report(None)["outcome"] == "unmeasurable" and R.report(None)["reason"] == "no_resilience_data" and R.report({})["episodes"] == []
    assert R.report({"version": 3, "applicable": True, "episodes": []})["reason"] == "no_episode_data"
    none = rep(series(), [])
    assert none["outcome"] == "not_applicable" and none["applicable"] is False and none["episodes"] == []         # no disruption: not a zero-day recovery
    old = compute_resilience(series(), H, [D(30, 10)])
    old["version"] = 2
    r = R.report(old, H)
    assert r["outcome"] == "unmeasurable" and ep(r)["reason"] == "recorded_under_resilience_version_2" and ep(r)["recovery_days"] is None
    a = R.aggregate([None, None, none, r])
    assert a["trials"] == 4 and a["trials_without_recovery_record"] == 2 and a["trials_not_applicable"] == 1 and a["trials_disrupted"] == 1 and a["trial_outcomes"]["unmeasurable"] == 1
    assert R.aggregate([])["episodes"] == [] and R.aggregate([None])["trials_without_recovery_record"] == 1


# ---------------------------------------------------------------------------------------------------- 8-9: both conditions, sustained rule
def test_recovery_requires_both_service_and_stock_and_says_which_one_was_binding():
    stock_lags = rep(series(served=span(30, 40, 50), inventory=span(30, 80, 300)), [D(30, 10)])                    # service normal from day 40, stock back only on day 80
    assert (ep(stock_lags)["recovery_days"], ep(stock_lags)["binding_condition"]) == (40, "stock")
    service_lags = rep(series(served={**span(30, 40, 50), **span(40, 50, 80)}, inventory=span(30, 45, 300)), [D(30, 10)])      # stock is back on day 45, service on day 50
    assert (ep(service_lags)["recovery_days"], ep(service_lags)["binding_condition"]) == (10, "service")
    stock_never = rep(series(inventory=span(35, H, 100)), [D(30, 20)])                                             # service fine, stock never rebuilt before the horizon
    assert stock_never["outcome"] == "not_recovered" and ep(stock_never)["censoring"] == "horizon" and ep(stock_never)["binding_condition"] == "stock"
    pc42 = compute_resilience(series(served=span(30, 40, 50), inventory=span(30, 80, 300)), H, [D(30, 10)])["episodes"][0]
    assert pc42["service_quiet_day"] == 40 and pc42["impact_end"] == 80                                           # PC-42's own numbers behind the "stock" label


def test_a_brief_improvement_is_not_a_recovery():
    """Good on day 40 only, bad on days 41-43, durably good from day 44: PC-42 needs 5 consecutive settled days, so recovery = 44 (4 days), not 0."""
    served = {**span(30, 40, 50), 40: 100, **span(41, 44, 60)}
    e = ep(rep(series(served=served), [D(30, 10)]))
    assert (e["outcome"], e["recovery_days"], e["days_to_confirm"]) == ("recovered", 4, 8)


# ---------------------------------------------------------------------------------------------------- 10: repeated disruptions, reported per episode
def test_multiple_episodes_are_reported_separately_never_merged():
    served = {**span(30, 40, 50), **span(40, 43, 80), **span(70, 80, 50)}          # episode 1 recovers on day 43 (3 days), episode 2 (70-79) recovers at once (day 80, 0 days)
    r = rep(series(served=served), [D(30, 10), D(70, 10)])
    a, b = ep(r, 0), ep(r, 1)
    assert (a["index"], a["start"], a["end"], a["outcome"], a["recovery_days"]) == (0, 30, 40, "recovered", 3)
    assert (b["index"], b["start"], b["end"], b["outcome"], b["recovery_days"]) == (1, 70, 80, "recovered", 0)
    assert a["observation_days"] == 30 and b["observation_days"] == 40                                           # until the next episode / the horizon
    assert r["outcome"] == "recovered" and compute_resilience(series(served=served), H, [D(30, 10), D(70, 10)])["recovery_days"] == 3      # PC-42's run value is the maximum
    mixed = rep(series(served=served), [D(30, 10), D(112, 5)])
    assert [e["outcome"] for e in mixed["episodes"]] == ["recovered", "not_recovered"] and mixed["outcome"] == "not_recovered"
    agg = R.aggregate([r, mixed, r, mixed])["episodes"]
    assert [e["index"] for e in agg] == [0, 1] and agg[0]["recovered"] == 4 and (agg[1]["recovered"], agg[1]["not_recovered"]) == (2, 2)
    assert agg[1]["not_recovered_censoring"] == {"horizon_too_close": 2} and agg[1]["schedule_consistent"] is False and agg[0]["schedule_consistent"] is True


# ---------------------------------------------------------------------------------------------------- 11: different recovery proportions across policies
def arm(n_recovered, k, n):
    return [recovers_after(k) for _ in range(n_recovered)] + [never_recovers() for _ in range(n - n_recovered)]


def test_a_recovered_only_mean_cannot_conceal_a_materially_different_recovery_rate():
    """Policy B looks 5x faster among its recovered trials (2 vs 10 days) but recovers in 5 of 30 trials against 30 of 30. The comparison must say that durations are not comparable."""
    a, b = arm(30, 10, 30), arm(5, 2, 30)
    sa, sb = R.aggregate(a)["episodes"][0], R.aggregate(b)["episodes"][0]
    assert sa["recovered_days"]["mean"] == 10.0 and sb["recovered_days"]["mean"] == 2.0                          # the misleading naive reading: B is faster
    assert sa["recovery_rate_of_measurable"] == 1.0 and sb["recovery_rate_of_measurable"] == 0.1667 and sb["not_recovered"] == 25
    c = R.compare(a, b)[0]
    assert (c["both_recovered"], c["only_first_recovered"], c["only_second_recovered"], c["neither_recovered"]) == (5, 25, 0, 0)
    assert c["rate_gap_abs"] == 0.8333 and c["duration_comparison_valid"] is False and "differ materially" in c["duration_comparison_note"]
    assert c["recovered_only_mean_first"] == 10.0 and c["recovered_only_mean_second"] == 2.0 and c["recovered_only_n_second"] == 5          # always shown with its n
    assert c["paired_days_difference_second_minus_first"] is None                                                  # only 5 pairs recovered in both arms
    assert c["exact_mcnemar_p"] is not None and c["exact_mcnemar_p"] < 1e-6 and c["inference_note"] is None      # 25 vs 0 discordant pairs: 2 / 2^25


def test_durations_are_compared_only_when_the_recovery_rates_are_close_and_enough_pairs_recovered():
    c = R.compare(arm(30, 10, 30), arm(30, 4, 30))[0]
    assert c["duration_comparison_valid"] is True and c["rate_gap_abs"] == 0.0 and c["both_recovered"] == 30
    assert c["paired_days_difference_second_minus_first"] == {"n": 30, "scope": "pairs in which BOTH arms recovered (conditional on recovery)", "mean": -6.0, "median": -6.0}
    assert c["exact_mcnemar_p"] is None and "fewer than 10 discordant" in c["inference_note"]                    # nobody differs in whether they recovered: no test
    few = R.compare(arm(3, 10, 6), arm(3, 4, 6))[0]
    assert few["duration_comparison_valid"] is False and "fewer than 10 trials recovered in both arms" in few["duration_comparison_note"]
    with pytest.raises(ValueError):
        R.compare(arm(3, 10, 6), arm(3, 4, 5))


def test_a_gap_of_exactly_ten_percentage_points_is_material_not_a_rounding_accident():
    """20/30 vs 17/30 recovered is exactly 0.10: material (a float subtraction of the rounded rates would say 0.0999... and wrongly allow a duration comparison); 20/30 vs 18/30 is 0.0667."""
    exact = R.compare(arm(20, 5, 30), arm(17, 5, 30))[0]
    assert exact["duration_comparison_valid"] is False and "differ materially" in exact["duration_comparison_note"] and exact["rate_gap_abs"] == 0.1
    close = R.compare(arm(20, 5, 30), arm(18, 5, 30))[0]
    assert close["duration_comparison_valid"] is True and close["rate_gap_abs"] == 0.0667 and close["both_recovered"] == 18


def test_a_small_number_of_discordant_pairs_gets_no_test():
    c = R.compare(arm(10, 3, 10), arm(7, 3, 10))[0]                                                                # 3 discordant pairs
    assert (c["only_first_recovered"], c["only_second_recovered"]) == (3, 0) and c["exact_mcnemar_p"] is None and "fewer than 10 discordant" in c["inference_note"]


# ---------------------------------------------------------------------------------------------------- 12: determinism
def test_aggregation_is_deterministic_and_independent_of_trial_order():
    xs = mixed_arm()
    assert R.aggregate(xs) == R.aggregate(list(xs)) == R.aggregate(list(reversed(xs)))
    assert R.compare(arm(30, 10, 30), arm(5, 2, 30)) == R.compare(arm(30, 10, 30), arm(5, 2, 30))


# ---------------------------------------------------------------------------------------------------- engines: PC-52 never disagrees with PC-42
NET = TEMPLATES["four_tier"]()
NODES = [NodeSpec.from_dict(n) for n in NET["nodes"]]
LANES = [LaneSpec.from_dict(l) for l in NET["lanes"]]
SCENARIOS = [("one", [Disruption("supplier_outage", 30, 20, "S1", 1.0)]), ("two", [Disruption("supplier_outage", 30, 15, "S1", 1.0), Disruption("supplier_outage", 75, 15, "S1", 1.0)]),
             ("late", [Disruption("supplier_outage", 90, 20, None, 1.0)]), ("none", [])]


@pytest.mark.parametrize("engine", ["agent", "legacy"])
@pytest.mark.parametrize("name,dis", SCENARIOS)
def test_the_engines_report_recovery_and_it_agrees_with_pc42_episode_by_episode(engine, name, dis):
    cls = AgentSimulation if engine == "agent" else Simulation
    m = cls(NODES, LANES, 110, 7, dis, {"engine": engine}).run()["metrics"]
    rec, res = m["recovery"], m["resilience"]
    assert rec["version"] == 1
    if not dis:
        assert rec["outcome"] == "not_applicable" and rec["episodes"] == [] and res["recovered"] is True and res["recovery_days"] == 0      # the PC-42 compatibility zero is NOT a recovery here
        return
    assert [e["start"] for e in rec["episodes"]] == [e["start"] for e in res["episodes"]]
    for a, b in zip(rec["episodes"], res["episodes"]):
        if a["outcome"] == "recovered":
            assert b["recovered"] is True and a["recovery_days"] == b["recovery_days"] == b["impact_end"] - b["end"]
        elif a["outcome"] == "not_recovered":
            assert b["recovered"] is False and a["recovery_days"] is None


def test_the_same_seed_gives_identical_recovery_blocks():
    dis = [Disruption("supplier_outage", 30, 20, "S1", 1.0)]
    a = AgentSimulation(NODES, LANES, 110, 7, dis, {"engine": "agent"}).run()["metrics"]["recovery"]
    b = AgentSimulation(NODES, LANES, 110, 7, dis, {"engine": "agent"}).run()["metrics"]["recovery"]
    assert a == b


# ---------------------------------------------------------------------------------------------------- 13: historical runs
def test_runs_and_trial_summaries_stored_before_pc52_still_summarise_and_are_never_fabricated():
    m = AgentSimulation(NODES, LANES, 110, 7, SCENARIOS[0][1], {"engine": "agent"}).run()
    metrics = m["metrics"]
    s = montecarlo.summarize(metrics, 110, m["timeseries"])
    assert s["recovery"] == metrics["recovery"]
    old_metrics = {k: v for k, v in metrics.items() if k != "recovery"}                                           # a run stored before PC-52 has the PC-42 block only
    derived = montecarlo.summarize(old_metrics, 110, m["timeseries"])["recovery"]
    assert derived == R.report(metrics["resilience"], 110) == metrics["recovery"]                                  # derived from the stored PC-42 block, nothing recomputed
    assert montecarlo.summarize({k: v for k, v in old_metrics.items() if k != "resilience"}, 110, m["timeseries"])["recovery"] is None
    old_trial = {k: v for k, v in s.items() if k != "recovery"}                                                    # a stored trial summary without the key
    a = R.aggregate([old_trial.get("recovery"), old_trial.get("recovery")])
    assert a["trials_without_recovery_record"] == 2 and a["episodes"] == [] and a["trial_outcomes"]["recovered"] == 0


def test_an_api_run_exposes_the_block_and_a_stored_older_run_keeps_its_shape(env):
    from test_run_snapshots import setup_net
    from supplymind.orm import Run
    c, Session = env
    n = setup_net(c)
    sc = c.post("/api/scenarios", json={"network_id": n["id"], "name": "r", "horizon": 60, "seed": 2, "disruptions": [{"type": "supplier_outage", "start": 25, "duration": 10, "target": None, "magnitude": 1.0, "ramp": 0}],
                                        "policy": {"engine": "agent"}}).json()
    run = c.post(f"/api/scenarios/{sc['id']}/run").json()
    assert run["metrics"]["recovery"]["version"] == 1 and run["metrics"]["recovery"]["episodes"][0]["start"] == 25
    with Session() as db:
        row = db.get(Run, run["id"])
        m = {k: v for k, v in dict(row.metrics).items() if k != "recovery"}
        row.metrics = m
        db.commit()
    assert "recovery" not in c.get(f"/api/runs/{run['id']}").json()["metrics"]


# ---------------------------------------------------------------------------------------------------- 14: trial level vs Monte-Carlo aggregate
def test_the_batch_aggregate_reconciles_to_the_stored_trial_values(net, env):
    c, Session = env[0], env[1]
    _, n = net
    dis = [{"type": "supplier_outage", "start": 30, "duration": 20, "target": None, "magnitude": 1.0, "ramp": 0}]
    b = batch(c, scenario(c, n["id"], horizon=100, dis=dis), mode="monte_carlo", trials=6, base_seed=11)
    montecarlo.run_all_trials(Session)
    g = c.get(f"/api/batches/{b['id']}").json()["results"]
    rec = g["resilience"]["recovery"]
    per = [t["result"]["treatment"]["recovery"] for t in trials(c, b["id"])]
    assert len(per) == 6 and all(p is not None and p["version"] == 1 for p in per)
    e = rec["episodes"][0]
    outs = [p["episodes"][0]["outcome"] for p in per]
    assert e["eligible_trials"] == 6 == e["recovered"] + e["not_recovered"] + e["unmeasurable"]                       # no trial lost
    assert (e["recovered"], e["not_recovered"], e["unmeasurable"]) == (outs.count("recovered"), outs.count("not_recovered"), outs.count("unmeasurable"))
    days = sorted(p["episodes"][0]["recovery_days"] for p in per if p["episodes"][0]["outcome"] == "recovered")
    assert e["recovered_days"]["n"] == len(days) and (e["recovered_days"]["mean"] is None if not days else e["recovered_days"]["mean"] == round(sum(days) / len(days), 4))
    assert rec == R.aggregate(per)                                                                                   # the API result is exactly the aggregation of the stored trials
    assert "RECOVERED-ONLY" in g["resilience"]["note"] and g["resilience"]["recovery_days"]["n"] >= len(days)


def test_a_batch_with_a_disruption_too_early_for_a_baseline_reports_every_trial_as_unmeasurable(net, env):
    c, Session = env[0], env[1]
    _, n = net
    b = batch(c, scenario(c, n["id"], horizon=40, dis=OUTAGE_ALL), mode="monte_carlo", trials=3, base_seed=1)      # OUTAGE_ALL starts on day 10
    montecarlo.run_all_trials(Session)
    e = c.get(f"/api/batches/{b['id']}").json()["results"]["resilience"]["recovery"]["episodes"][0]
    assert (e["eligible_trials"], e["unmeasurable"], e["recovered"], e["not_recovered"]) == (3, 3, 0, 0) and e["recovery_rate_of_measurable"] is None
    assert e["recovered_days"]["n"] == 0 and e["recovered_days"]["mean"] is None
