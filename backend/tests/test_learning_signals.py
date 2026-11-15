"""PC-12 Stage A engine changes: the opt-in `learned_lead` argument, the read-only reliability-observation diagnostics, and proof that the default behaviour is unchanged.

Hand-built scenarios drive the REAL production methods of a buyer (`_on_ack`, `_on_delivery`, `check_timeouts`, `_lead_est`) and expected values are written by hand
(reliability update rel <- (rel n + x) / (n + 1): 0.85 with n = 4, one success -> 0.88 (n = 5), then one failure -> 0.88 x 5 / 6 = 0.733333); the default behaviour is compared with values stored
by the OLD code in the committed development result file. Each test names the defect it is meant to catch.
"""
import json
import pathlib

import pytest

from supplymind import benchmark_ms12 as bm
from supplymind.engine import AgentSimulation, LaneSpec, NodeSpec
from supplymind.engine.agents import OpenOrder
from supplymind.engine.messages import Message

DOCS = pathlib.Path(__file__).resolve().parents[2] / "docs"
NET = bm.network(None)
NODES = [NodeSpec.from_dict(n) for n in NET["nodes"]]
LANES = [LaneSpec.from_dict(l) for l in NET["lanes"]]


def make(horizon=120, seed=15950, policy=None, **kw):
    return AgentSimulation(NODES, LANES, horizon, seed, [], {"engine": "agent", **(policy or {})}, **kw)


def register(buyer, oid, supplier, qty, placed, *, acked, accepted=None, promised=None, deadline=15):
    """An open order of `buyer` registered the way `procure` registers it (open order + the PC-55 book)."""
    slices = buyer.intents.place(placed, [(supplier, qty)])
    buyer.intents.add_order(oid, supplier, qty, slices[0])
    o = OpenOrder(oid, supplier, qty, placed, deadline)
    o.acked, o.accepted, o.promised_delivery = acked, accepted, promised
    buyer.open_orders[oid] = o
    return o


def deliver(buyer, day, oid, qty, seller="S1"):
    buyer._on_delivery(day, Message("DELIVERY", "LOGISTICS", buyer.key, day - 1, day, {"oid": oid, "qty": qty, "seller": seller, "sid": f"x{day}"}, 1))


# ------------------------------------------------------------------ the diagnostics (hand-built scenarios on a real buyer) -------------------------------------------------------------
def test_a_partial_on_time_delivery_followed_by_an_overdue_remainder_gives_two_observations():
    """The reachable double observation (found by code reading): 40 of 100 units arrive on time (success), the rest is never delivered and the order goes overdue (failure). Catches the
    diagnostics missing either observation, and pins the existing belief arithmetic: rel 0.85 -> 0.88 -> 0.733333."""
    sim = make(40, learning_diagnostics=True)
    m = sim.agents["M1"]
    register(m, "T-1", "S1", 100, 10, acked=True, accepted=100, promised=20)
    deliver(m, 19, "T-1", 40)
    assert m.obs_log["T-1"]["obs"] == ["delivery_on_time"] and m.cards["S1"].rel == pytest.approx(0.88, abs=1e-12) and m.cards["S1"].n == 5
    m.check_timeouts(24)                                       # 24 > promised 20 + grace 2 and 40 < 100 received
    rec = m.obs_log["T-1"]
    assert rec["obs"] == ["delivery_on_time", "overdue"] and rec["skipped"] == 0
    assert m.cards["S1"].rel == pytest.approx(0.88 * 5 / 6, abs=1e-12) and m.cards["S1"].n == 6
    assert rec["detail"]["overdue"] == {"accepted": 100, "received": 40, "promised": 20}


def test_an_order_flagged_overdue_that_is_then_delivered_gives_one_observation_and_one_skipped():
    """Catches the existing guard being miscounted: overdue first (failure), the delivery afterwards must NOT add a success -> one observation, one skipped; rel moves once (0.85 x 4 / 5 = 0.68)."""
    sim = make(40, learning_diagnostics=True)
    m = sim.agents["M1"]
    register(m, "T-2", "S1", 50, 10, acked=True, accepted=50, promised=20)
    m.check_timeouts(24)
    deliver(m, 25, "T-2", 50)
    rec = m.obs_log["T-2"]
    assert rec["obs"] == ["overdue"] and rec["skipped"] == 1
    assert m.cards["S1"].rel == pytest.approx(0.85 * 4 / 5, abs=1e-12) and m.cards["S1"].n == 5


def test_an_ack_timeout_a_rejection_and_a_plain_delivery_are_single_observations():
    """Catches an observation recorded in the wrong place or twice: ack timeout (no ack by day 15, checked on day 16) -> ['ack_timeout']; rejection 'unavailable' -> ['reject_unavailable'];
    a full on-time delivery -> ['delivery_on_time'] and a full LATE delivery -> ['delivery_late']; none of them 'multiple'."""
    sim = make(40, learning_diagnostics=True)
    m = sim.agents["M1"]
    register(m, "T-3", "S2", 30, 10, acked=False, deadline=15)
    m.check_timeouts(16)
    register(m, "T-4", "S3", 30, 10, acked=False)
    m._on_ack(12, {"oid": "T-4", "status": "rejected", "accepted": 0, "reason": "unavailable", "promised_delivery": None})
    register(m, "T-5", "S4", 30, 10, acked=True, accepted=30, promised=20)
    deliver(m, 19, "T-5", 30, "S4")
    register(m, "T-6", "S4", 30, 10, acked=True, accepted=30, promised=20)
    deliver(m, 22, "T-6", 30, "S4")
    assert {k: v["obs"] for k, v in m.obs_log.items()} == {"T-3": ["ack_timeout"], "T-4": ["reject_unavailable"], "T-5": ["delivery_on_time"], "T-6": ["delivery_late"]}
    d = sim._learning_diagnostics()
    assert d["orders_with_an_observation"] == 4 and d["orders_with_multiple_observations"] == 0 and d["multiple_sequences"] == {} and d["skipped_second_observations"] == 0


def test_a_rejection_for_capacity_is_not_a_reliability_observation():
    """Catches a diagnostic recorded for a signal that v1 does not turn into a reliability observation: a partial or capacity rejection changes fill and hints only."""
    sim = make(40, learning_diagnostics=True)
    m = sim.agents["M1"]
    register(m, "T-7", "S1", 100, 10, acked=False)
    m._on_ack(12, {"oid": "T-7", "status": "rejected", "accepted": 0, "reason": "capacity", "promised_delivery": None})
    assert "T-7" not in m.obs_log and m.cards["S1"].rel == 0.85 and m.cards["S1"].n == 4.0 and m.cards["S1"].rejects == 1


def test_the_aggregation_counts_orders_sequences_and_skipped_observations_across_buyers():
    """Catches a wrong aggregation: M1 has the partial-then-overdue order, M2 a plain on-time delivery and an overdue-then-delivered order -> 3 orders with an observation, 1 multiple
    ('delivery_on_time > overdue'), 1 skipped, observations delivery_on_time 2 and overdue 2."""
    sim = make(40, learning_diagnostics=True)
    m1, m2 = sim.agents["M1"], sim.agents["M2"]
    register(m1, "A-1", "S1", 100, 10, acked=True, accepted=100, promised=20)
    deliver(m1, 19, "A-1", 40)
    m1.check_timeouts(24)
    register(m2, "B-1", "S2", 30, 10, acked=True, accepted=30, promised=20)
    deliver(m2, 19, "B-1", 30, "S2")
    register(m2, "B-2", "S3", 50, 10, acked=True, accepted=50, promised=20)
    m2.check_timeouts(24)
    deliver(m2, 25, "B-2", 50, "S3")
    d = sim._learning_diagnostics()
    assert (d["orders_with_an_observation"], d["orders_with_multiple_observations"], d["skipped_second_observations"]) == (3, 1, 1)
    assert d["multiple_sequences"] == {"delivery_on_time > overdue": 1} and d["observations_by_kind"] == {"delivery_on_time": 2, "overdue": 2}
    assert len(d["examples"]) == 1 and d["examples"][0]["order"] == "A-1" and d["examples"][0]["buyer"] == "M1"


def test_without_the_diagnostics_nothing_is_recorded_and_no_metric_appears():
    """Catches recording or output leaking into the default path."""
    sim = make(40)
    m = sim.agents["M1"]
    register(m, "T-1", "S1", 100, 10, acked=True, accepted=100, promised=20)
    deliver(m, 19, "T-1", 40)
    m.check_timeouts(24)
    assert m.obs_log == {} and m.diag is False and m.cards["S1"].rel == pytest.approx(0.88 * 5 / 6, abs=1e-12)          # v1 arithmetic is the same with or without the records
    assert "learning_diagnostics" not in make(40).run()["metrics"]                                                           # and a finished default run has no such metric


# ------------------------------------------------------------------ the learned-lead option ---------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("mode,score,sizing,promise", [("both", 9.0, 9.0, 9.0), ("score", 9.0, 5.0, 5.0), ("sizing", 5.0, 9.0, 5.0), ("none", 5.0, 5.0, 5.0)])
def test_the_learned_lead_is_used_only_where_the_option_allows_it(mode, score, sizing, promise):
    """Catches the channels being mixed up or the option ignored (hand table; catalogue lead of S1 -> M1 is the lane's lead time + order_delay 1 = 4 + 1 = 5, learned lead 9):
    both -> 9 / 9 / 9 (score / sizing / delivery promise), score -> 9 / 5 / 5, sizing -> 5 / 9 / 5, none -> 5 / 5 / 5."""
    sim = make(40, learned_lead=mode)
    m = sim.agents["M1"]
    c = next(c for c in m.suppliers if c.partner == "S1")
    assert c.lead_time == 4 and m.policy["order_delay"] == 1
    m.cards["S1"].n_lead, m.cards["S1"].lead = 3, 9.0
    assert (m._lead_est(c, "score"), m._lead_est(c, "sizing"), m._lead_est(c, "promise")) == (score, sizing, promise)


def test_a_buyer_that_has_learned_nothing_or_trusts_the_catalogue_always_uses_the_catalogue_lead():
    """Catches the learned lead leaking in: without any observed delivery (n_lead = 0), and in advertised mode even with a learned lead, every use returns 5."""
    sim = make(40, learned_lead="both")
    m = sim.agents["M1"]
    c = next(c for c in m.suppliers if c.partner == "S1")
    assert [m._lead_est(c, u) for u in ("score", "sizing", "promise")] == [5.0, 5.0, 5.0]
    adv = make(40, policy={"learning": "advertised"}, learned_lead="both")
    ma = adv.agents["M1"]
    ma.cards["S1"].n_lead, ma.cards["S1"].lead = 3, 9.0
    assert [ma._lead_est(c, u) for u in ("score", "sizing", "promise")] == [5.0, 5.0, 5.0]


def test_an_unknown_learned_lead_value_is_refused():
    """Catches a silently ignored typo in the option."""
    with pytest.raises(ValueError):
        make(40, learned_lead="sizng")


# ------------------------------------------------------------------ the default behaviour is unchanged ------------------------------------------------------------------------------------
def _dev_pair(policy, key):
    dev = json.loads((DOCS / "ms_benchmark_development_v1.2.0.json").read_text(encoding="utf-8"))
    return dev["experiments"]["G"]["policies"][key]["per_trial"], [bm.POLICIES.get(policy, {}), bm.EXTRA_POLICIES.get(policy, {})]


@pytest.mark.parametrize("key", ["shared", "shared_advertised"])
def test_the_default_simulation_reproduces_the_values_stored_by_the_old_code(key):
    """Catches any change of the existing behaviour (the strongest check available): experiment G, seeds 7000 and 7001, 120 days, the default `shared` policy and the existing `advertised` arm
    reproduce the `fill_rate` and `operating_profit` stored in the committed development result file (digest-pinned elsewhere) EXACTLY, with the new options at their defaults."""
    dev = json.loads((DOCS / "ms_benchmark_development_v1.2.0.json").read_text(encoding="utf-8"))
    stored = dev["experiments"]["G"]["policies"][key]["per_trial"]
    pol = {**bm.POLICIES.get(key, {}), **bm.EXTRA_POLICIES.get(key, {})}
    for i, seed in enumerate((7000, 7001)):
        m = make(bm.HORIZON, seed, pol).run()["metrics"]
        assert m["fill_rate"] == stored["fill_rate"][i] and m["operating_profit"] == stored["operating_profit"][i], (key, seed)


def test_recording_the_diagnostics_changes_no_event_decision_series_or_metric():
    """Catches a diagnostic that alters behaviour: the same run with and without the records (and with `learned_lead` given explicitly as 'both') has identical events, decisions, daily series and
    metrics (apart from the added key)."""
    base = make(120, 15950).run()
    on = make(120, 15950, learning_diagnostics=True, learned_lead="both").run()
    assert on["events"] == base["events"] and on["decisions"] == base["decisions"] and on["timeseries"] == base["timeseries"]
    extra = on["metrics"].pop("learning_diagnostics")
    assert on["metrics"] == base["metrics"] and extra["version"] == 1 and extra["orders_with_an_observation"] > 0
    assert make(120, 15950).run()["metrics"] == base["metrics"]                                    # determinism


def test_the_ablation_arms_change_the_channel_they_should_and_the_default_path_exercises_the_learned_lead():
    """Catches an option that does nothing (vacuous) or leaks: in a real 120-day run the decision traces of 'sizing' show the CATALOGUE lead (lane lead + 1) for every alternative in every decision
    (>= 100 traces examined), while the default run shows a learned lead that differs from the catalogue in at least one trace; and 'none' / 'sizing' / 'both' produce different decision logs."""
    lanes = {(l.source, l.target): l.lead_time for l in LANES}

    def traces(res):
        for d in res["decisions"]:
            det = d.get("detail")
            if d["kind"] == "order" and det:
                for alt in det["alternatives"]:
                    if alt.get("lead_estimate") is not None and (alt["supplier"], d["agent"]) in lanes:
                        yield alt["lead_estimate"], lanes[(alt["supplier"], d["agent"])] + 1
    res = {m: make(120, 15950, learned_lead=m).run() for m in ("both", "sizing", "none")}
    sized = list(traces(res["sizing"]))
    assert len(sized) >= 100 and all(abs(a - b) < 1e-9 for a, b in sized)
    assert any(abs(a - b) > 1e-9 for a, b in traces(res["both"]))
    assert len({tuple(d["reason"] for d in r["decisions"]) for r in res.values()}) == 3
