"""PC-51: supplier concentration under rejection. Pure metric definitions are checked with hand-calculated EXACT values; engine runs are reconciled against the PC-49
ledger (`metrics.sourcing.flows`) by an independent recomputation. See docs/METRICS_METHODOLOGY.md section 11."""
import pytest

from supplymind import benchmark as B
from supplymind import montecarlo
from supplymind.engine import AgentSimulation, Disruption, LaneSpec, NodeSpec, Simulation
from supplymind.engine import concentration as C


def row(ordered, accepted, rejected=0, ignored=0, received=None):
    """A ledger row of one (seller, buyer) pair: the units that reached the seller are accepted + rejected + ignored."""
    return {"ordered": ordered, "order_received": accepted + rejected + ignored, "accepted": accepted, "rejected": rejected, "ignored": ignored,
            "received": accepted if received is None else received}


# ------------------------------------------------------------------------------------------------ 1-3: share statistics, exact
def test_equal_allocation_over_four_suppliers():
    s = C.share_stats({"A": 25, "B": 25, "C": 25, "D": 25})
    assert s == {"status": "ok", "total": 100, "active": 4, "hhi": 0.25, "top1": 0.25, "top2": 0.5, "effective_suppliers": 4.0,
                 "shares": {"A": 0.25, "B": 0.25, "C": 0.25, "D": 0.25}}


def test_allocation_entirely_from_one_supplier():
    s = C.share_stats({"A": 80, "B": 0, "C": 0})
    assert (s["hhi"], s["top1"], s["top2"], s["active"], s["effective_suppliers"], s["total"]) == (1.0, 1.0, 1.0, 1, 1.0, 80)
    assert s["shares"] == {"A": 1.0}                                            # a supplier with zero units has no share entry and is not "active"


def test_unequal_allocation_50_30_20():
    s = C.share_stats({"A": 50, "B": 30, "C": 20})
    assert s["hhi"] == 0.38 and s["top1"] == 0.5 and s["top2"] == 0.8 and s["active"] == 3                  # .25 + .09 + .04
    assert s["effective_suppliers"] == 2.632 and s["shares"] == {"A": 0.5, "B": 0.3, "C": 0.2}                # 1 / .38


# ------------------------------------------------------------------------------------------------ 4-5: rejection, exact
def test_rejection_by_a_non_dominant_supplier_increases_concentration():
    """Requested 50 / 50 (HHI .5). A rejects 30 of its 50 and nobody else absorbs it: accepted A 20, B 50 -> shares 2/7, 5/7 -> HHI 29/49 = .5918."""
    b = C.buyer_block({"A": row(50, 20, rejected=30), "B": row(50, 50)}, available=2)
    assert b["requested"]["hhi"] == 0.5 and b["accepted"]["hhi"] == 0.5918
    assert b["shift"] == {"hhi": 0.0918, "top1": 0.2143, "active": 0}                                         # top1: 5/7 - 1/2
    assert b["exposure"] == {"order_received": 100, "rejected": 30, "ignored": 0, "rejection_rate": 0.3, "ignored_rate": 0.0, "unserved_rate": 0.3}
    assert b["by_supplier"]["A"]["rejection_rate"] == 0.6 and b["by_supplier"]["A"]["share_shift"] == -0.2143


def test_rejection_does_not_increase_concentration_when_the_volume_is_redistributed_to_a_third_supplier():
    """A rejects 20 of 50 and the buyer re-sends those 20 to a so far unused C, which accepts: requested 50/50/20 (HHI 54/144 = .375), accepted 30/50/20 (.38)."""
    b = C.buyer_block({"A": row(50, 30, rejected=20), "B": row(50, 50), "C": row(20, 20)}, available=3)
    assert b["requested"]["hhi"] == 0.375 and b["accepted"]["hhi"] == 0.38
    assert b["shift"]["hhi"] == 0.005 and b["shift"]["active"] == 0                                           # essentially unchanged, still three active suppliers
    assert b["exposure"]["rejection_rate"] == 0.1667 and b["accepted"]["effective_suppliers"] == 2.632
    assert [b["by_supplier"][k]["share_shift"] for k in "ABC"] == [-0.1167, 0.0833, 0.0333]                    # accepted .3/.5/.2 minus requested .4167/.4167/.1667


def test_several_suppliers_rejecting_equally_leave_concentration_unchanged_and_unequally_raise_it():
    eq = C.buyer_block({"A": row(40, 20, rejected=20), "B": row(40, 20, rejected=20), "C": row(40, 20, rejected=20)}, 3)
    assert eq["requested"]["hhi"] == eq["accepted"]["hhi"] == 0.3333 and eq["shift"]["hhi"] == 0.0 and eq["exposure"]["rejection_rate"] == 0.5
    uneq = C.buyer_block({"A": row(40, 20, rejected=20), "B": row(40, 30, rejected=10), "C": row(40, 40)}, 3)       # accepted 20/30/40 -> 29/81
    assert uneq["accepted"]["hhi"] == 0.358 and uneq["shift"]["hhi"] == 0.0247 and uneq["exposure"]["rejected"] == 30 and uneq["exposure"]["rejection_rate"] == 0.25


def test_rejection_by_the_dominant_supplier_lowers_concentration_of_what_is_accepted():
    b = C.buyer_block({"A": row(90, 30, rejected=60), "B": row(10, 10)}, 2)                                    # requested 90/10 (.82), accepted 30/10 (.625)
    assert b["requested"]["hhi"] == 0.82 and b["accepted"]["hhi"] == 0.625 and b["shift"]["hhi"] == -0.195


# ------------------------------------------------------------------------------------------------ 6: rejected and ignored never count as allocation
def test_rejected_and_ignored_units_do_not_inflate_the_accepted_shares():
    b = C.buyer_block({"A": row(100, 50, rejected=25, ignored=25), "B": row(50, 50)}, 2)
    assert b["requested"]["total"] == 150 and b["accepted"]["total"] == 100 and b["received"]["total"] == 100              # 50 rejected + ignored are in no allocation
    assert b["accepted"]["shares"] == {"A": 0.5, "B": 0.5} and b["accepted"]["hhi"] == 0.5
    assert b["requested"]["shares"] == {"A": 0.6667, "B": 0.3333}                                             # the buyer asked A for more: rejection is a seller-side effect
    assert b["exposure"] == {"order_received": 150, "rejected": 25, "ignored": 25, "rejection_rate": 0.1667, "ignored_rate": 0.1667, "unserved_rate": 0.3333}


def test_received_differs_from_accepted_when_goods_are_still_on_the_way():
    b = C.buyer_block({"A": row(50, 50, received=20), "B": row(50, 50, received=50)}, 2)                      # A's goods are slower: 30 units in transit at the horizon
    assert b["accepted"]["hhi"] == 0.5 and b["received"]["shares"] == {"A": 0.2857, "B": 0.7143} and b["received"]["hhi"] == 0.5918


# ------------------------------------------------------------------------------------------------ 7: zero volume, no choice
def test_zero_volume_buyers_have_no_statistics_not_zeros():
    z = C.buyer_block({"A": row(0, 0), "B": row(0, 0)}, 2)
    for basis in ("requested", "accepted", "received"):
        assert z[basis] == {"status": "no_volume", "total": 0, "active": 0, "hhi": None, "top1": None, "top2": None, "effective_suppliers": None, "shares": {}}
    assert z["shift"] == {"hhi": None, "top1": None, "active": None} and z["exposure"]["rejection_rate"] is None and z["exposure"]["order_received"] == 0
    sysb = C.system_block({"M": z}, {"M": {"A": row(0, 0), "B": row(0, 0)}})
    assert sysb["requested"]["buyers_included"] == 0 and sysb["requested"]["buyer_weighted"]["hhi"] is None and sysb["shift"]["buyer_weighted_hhi"] is None


def test_the_system_aggregate_includes_only_buyers_with_a_choice_and_volume_and_pools_two_different_ways():
    rows = {"M1": {"A": row(100, 100), "B": row(0, 0)}, "M2": {"A": row(0, 0), "B": row(300, 300)}, "M3": {"A": row(500, 500)}, "M4": {"A": row(0, 0), "B": row(0, 0)}}
    buyers = {"M1": C.buyer_block(rows["M1"], 2), "M2": C.buyer_block(rows["M2"], 2), "M3": C.buyer_block(rows["M3"], 1), "M4": C.buyer_block(rows["M4"], 2)}
    s = C.system_block(buyers, rows)
    acc = s["accepted"]
    assert s["buyers"] == 4 and s["buyers_with_choice"] == 3 and acc["buyers_included"] == 2 and acc["units"] == 400            # M3 has no choice, M4 no volume
    assert acc["buyer_weighted"]["hhi"] == 1.0                                                                  # each included buyer buys from one supplier
    assert acc["pooled"]["hhi"] == 0.625 and acc["pooled"]["shares"] == {"A": 0.25, "B": 0.75}                    # but the tier as a whole is spread .25 / .75


# ------------------------------------------------------------------------------------------------ time resolution: before and after a rejection event
def test_windows_distinguish_concentration_before_and_after_a_rejection_event():
    daily = {"A": {"requested": [1] * 60, "accepted": [1] * 30 + [0] * 30, "rejected": [0] * 30 + [1] * 30, "received": [1] * 30 + [0] * 30},
             "B": {"requested": [1] * 60, "accepted": [1] * 60, "rejected": [0] * 60, "received": [1] * 60}}
    w = C.window_blocks(daily, 60, 30)
    assert [x["days"] for x in w] == [[0, 29], [30, 59]]
    before, after = w[0], w[1]
    assert before["rejection_window"] is False and before["rejected"] == 0 and before["rejection_rate_answered"] == 0.0
    assert before["requested"]["hhi"] == before["accepted"]["hhi"] == 0.5 and before["shift_hhi"] == 0.0
    assert after["rejection_window"] is True and after["rejected"] == 30 and after["rejection_rate_answered"] == 0.5                      # 30 rejected / (30 accepted + 30 rejected)
    assert after["requested"]["hhi"] == 0.5 and after["accepted"]["hhi"] == 1.0 and after["accepted"]["active"] == 1 and after["shift_hhi"] == 0.5


# ------------------------------------------------------------------------------------------------ 8: legacy / missing data
def test_runs_without_the_ledger_or_the_concentration_block_still_summarise_with_none():
    r = AgentSimulation(*tiny(), 30, 1, [], {"engine": "agent"}).run()
    s = montecarlo.summarize(r["metrics"], 30, r["timeseries"])
    assert s["conc_hhi_accepted"] is not None and s["rejection_rate"] is not None
    stored_before_pc51 = {**r["metrics"], "sourcing": {k: v for k, v in r["metrics"]["sourcing"].items() if k != "concentration"}}
    old = montecarlo.summarize(stored_before_pc51, 30, r["timeseries"])
    no_pc49 = montecarlo.summarize({k: v for k, v in r["metrics"].items() if k != "sourcing"}, 30, r["timeseries"])
    for o in (old, no_pc49):
        assert all(o[k] is None for k in ("conc_hhi_requested", "conc_hhi_accepted", "conc_hhi_received", "conc_shift_hhi", "conc_top1_accepted", "conc_top2_accepted",
                                          "conc_active_accepted", "rejection_rate", "unserved_rate"))
    nodes, lanes = tiny()
    legacy = Simulation(nodes, lanes, 30, 1, [], {"engine": "legacy"}).run()
    assert "sourcing" not in legacy["metrics"] and montecarlo.summarize(legacy["metrics"], 30, legacy["timeseries"])["conc_hhi_accepted"] is None
    assert C.tier_block({}, {}, None, 10)["system"]["buyers"] == 0


# ------------------------------------------------------------------------------------------------ engine scenarios (small, controlled networks)
def net(cap1=500, cap2=500, p1=10.0, p2=10.0, demand=40):
    nodes = [dict(key="S1", name="S1", type="supplier", capacity=cap1, reliability=1.0, advertised_reliability=1.0, unit_cost=p1),
             dict(key="S2", name="S2", type="supplier", capacity=cap2, reliability=1.0, advertised_reliability=1.0, unit_cost=p2),
             dict(key="M1", name="M1", type="manufacturer", capacity=300, initial_inventory=200, reorder_point=200, order_up_to=500, storage_capacity=3000),
             dict(key="R1", name="R1", type="retailer", demand_mean=demand, initial_inventory=100, reorder_point=60, order_up_to=150, storage_capacity=800, unit_price=30)]
    lanes = [dict(source="S1", target="M1", lead_time=2, unit_cost=0.5, capacity=cap1), dict(source="S2", target="M1", lead_time=2, unit_cost=0.5, capacity=cap2),
             dict(source="M1", target="R1", lead_time=1, unit_cost=0.3)]
    return [NodeSpec.from_dict(n) for n in nodes], [LaneSpec.from_dict(l) for l in lanes]


def tiny():
    return net()


def run(network, policy=None, dis=None, horizon=60, seed=1):
    nodes, lanes = network
    return AgentSimulation(nodes, lanes, horizon, seed, [Disruption.from_dict(d) for d in (dis or [])], {"engine": "agent", **(policy or {})}).run()


def buyer(res, b="M1", tier="supplier"):
    return res["metrics"]["sourcing"]["concentration"]["tiers"][tier]["buyers"][b]


def test_engine_a_small_cheap_supplier_that_rejects_concentrates_the_buyers_accepted_allocation():
    """S1 is the preferred supplier but can only supply 15 units a day; S2 absorbs the rest. Rejection genuinely increases concentration (on S2)."""
    r = run(net(cap1=15))
    b = buyer(r)
    assert b["exposure"]["rejected"] > 0 and b["exposure"]["ignored"] == 0
    assert b["requested"]["shares"]["S1"] > b["accepted"]["shares"]["S1"] > 0 and b["accepted"]["shares"]["S2"] > b["requested"]["shares"]["S2"]
    assert b["accepted"]["hhi"] > b["requested"]["hhi"] + 0.1 and b["shift"]["hhi"] > 0.1 and b["accepted"]["active"] == b["requested"]["active"] == 2


def test_engine_symmetric_rejection_by_both_suppliers_does_not_change_concentration():
    r = run(net(cap1=15, cap2=15), {"sourcing": "diversified"})
    b = buyer(r)
    assert b["exposure"]["rejected"] > 0 and b["exposure"]["rejection_rate"] > 0.1
    assert abs(b["shift"]["hhi"]) <= 0.001 and abs(b["accepted"]["shares"]["S1"] - 0.5) <= 0.01                       # both reject alike: accepted stays 50 / 50


def test_engine_diversified_sourcing_keeps_concentration_close_to_what_was_requested():
    shared = buyer(run(net(cap1=15)))
    div = buyer(run(net(cap1=15), {"sourcing": "diversified"}))
    assert div["accepted"]["hhi"] < shared["accepted"]["hhi"] - 0.3                                                   # spread orders: lower concentration than the shared rule
    assert div["shift"]["hhi"] < shared["shift"]["hhi"] and div["exposure"]["rejection_rate"] < shared["exposure"]["rejection_rate"] + 1e-9


def test_engine_all_orders_to_one_supplier_and_equal_allocation():
    one = buyer(run(net(), {"sourcing": "single"}))
    assert one["accepted"]["hhi"] == 1.0 and one["accepted"]["active"] == 1 and one["accepted"]["top1"] == 1.0 and one["exposure"]["rejection_rate"] == 0.0
    eq = buyer(run(net(), {"sourcing": "diversified"}))
    assert eq["accepted"]["active"] == 2 and abs(eq["accepted"]["shares"]["S1"] - 0.5) <= 0.03 and eq["accepted"]["hhi"] <= 0.505


def test_engine_a_failed_supplier_shows_up_in_the_windows_as_a_rejection_window():
    dis = [{"type": "supplier_outage", "start": 30, "duration": 20, "target": "S1", "magnitude": 1.0, "ramp": 0}]
    t = run(net(), {"sourcing": "diversified"}, dis=dis, horizon=90)["metrics"]["sourcing"]["concentration"]["tiers"]["supplier"]
    w = t["windows"]
    assert [x["days"] for x in w] == [[0, 29], [30, 59], [60, 89]]
    assert w[0]["rejected"] == 0 and w[0]["rejection_window"] is False and w[1]["rejection_window"] is True and w[1]["rejected"] > 0
    assert w[1]["accepted"]["shares"].get("S1", 0.0) < w[0]["accepted"]["shares"]["S1"] and w[1]["accepted"]["hhi"] > w[0]["accepted"]["hhi"]       # dependence rose during the outage


# ------------------------------------------------------------------------------------------------ 9: reconciliation with the ledger, independent recomputation
def hhi_of(units):
    t = sum(units.values())
    return None if not t else round(sum((v / t) ** 2 for v in units.values()), 4)


@pytest.mark.parametrize("name,dis", [("healthy", []), ("outage", [B.OUTAGE_S1]), ("combined", B.COMBINED)])
@pytest.mark.parametrize("policy", [{}, {"sourcing": "diversified"}, {"selection_profile": "cost"}])
def test_every_reported_number_reconciles_to_the_ledger(name, dis, policy):
    net_ = B.benchmark_network()
    nodes, lanes = [NodeSpec.from_dict(n) for n in net_["nodes"]], [LaneSpec.from_dict(l) for l in net_["lanes"]]
    r = AgentSimulation(nodes, lanes, B.HORIZON, 1000, [Disruption.from_dict(d) for d in dis], {"engine": "agent", **policy}).run()
    src = r["metrics"]["sourcing"]
    pairs, conc = src["flows"]["by_pair"], src["concentration"]
    types = {n["key"]: n["type"] for n in net_["nodes"]}
    assert conc["version"] == 1 and set(conc["tiers"]) == {types[k.split(">")[0]] for k in pairs}
    for tier, tb in conc["tiers"].items():
        for bname, b in tb["buyers"].items():
            mine = {k.split(">")[0]: v for k, v in pairs.items() if k.endswith(">" + bname) and types[k.split(">")[0]] == tier}
            for basis, f in (("requested", "ordered"), ("accepted", "accepted"), ("received", "received")):
                units = {s: v[f] for s, v in mine.items() if v[f] > 0}
                assert b[basis]["total"] == sum(units.values()) and b[basis]["active"] == len(units), (tier, bname, basis)
                assert b[basis]["hhi"] == hhi_of(units)
                assert b[basis]["shares"] == {s: round(u / sum(units.values()), 4) for s, u in sorted(units.items())}
            rec, rej, ign = (sum(v[k] for v in mine.values()) for k in ("order_received", "rejected", "ignored"))
            assert (b["exposure"]["order_received"], b["exposure"]["rejected"], b["exposure"]["ignored"]) == (rec, rej, ign)
            assert b["exposure"]["rejection_rate"] == (round(rej / rec, 4) if rec else None)
            for s, v in b["by_supplier"].items():
                assert (v["requested"], v["accepted"], v["rejected"], v["ignored"], v["received"]) == (mine[s]["ordered"], mine[s]["accepted"], mine[s]["rejected"], mine[s]["ignored"], mine[s]["received"])
    sup = conc["tiers"]["supplier"]
    by_sup = src["flows"]["by_supplier"]
    for s, d in sup["daily_units"].items():                                                                          # per-day records add up to the cumulative ledger
        assert (sum(d["requested"]), sum(d["accepted"]), sum(d["rejected"]), sum(d["received"])) == (by_sup[s]["ordered"], by_sup[s]["accepted"], by_sup[s]["rejected"], by_sup[s]["received"])
    for f in ("requested", "accepted", "received"):                                                                  # the windows partition the days: nothing lost or counted twice
        assert sum(w[f]["total"] for w in sup["windows"]) == sum(sum(d[f]) for d in sup["daily_units"].values())
    assert sum(w["rejected"] for w in sup["windows"]) == sum(sum(d["rejected"]) for d in sup["daily_units"].values())
    sysb = sup["system"]
    elig = [b for b in sup["buyers"].values() if b["has_choice"] and b["accepted"]["status"] == "ok"]
    assert sysb["accepted"]["units"] == sum(b["accepted"]["total"] for b in elig) and sysb["accepted"]["buyers_included"] == len(elig)
    assert sum(sysb["accepted"]["pooled"]["shares"].values()) == pytest.approx(1.0, abs=2e-4)


def test_concentration_is_deterministic_and_changes_no_simulation_outcome(monkeypatch):
    a, b = run(net(cap1=15)), run(net(cap1=15))
    assert a["metrics"]["sourcing"]["concentration"] == b["metrics"]["sourcing"]["concentration"] and a["metrics"] == b["metrics"]
    monkeypatch.setattr(AgentSimulation, "_concentration", lambda self: None)                                          # reading the ledger changes nothing that ran
    c = run(net(cap1=15))
    strip = lambda m: {**m, "sourcing": {k: v for k, v in m["sourcing"].items() if k != "concentration"}}
    assert strip(a["metrics"]) == strip(c["metrics"]) and a["timeseries"] == c["timeseries"] and a["events"] == c["events"]


def test_api_runs_expose_the_block_and_a_stored_older_run_keeps_its_shape(env):
    from test_run_snapshots import setup_net
    from supplymind.orm import Run
    c, Session = env
    n = setup_net(c)
    sc = c.post("/api/scenarios", json={"network_id": n["id"], "name": "c", "horizon": 30, "seed": 2, "policy": {"engine": "agent"}}).json()
    run_ = c.post(f"/api/scenarios/{sc['id']}/run").json()
    assert run_["metrics"]["sourcing"]["concentration"]["version"] == 1 and run_["metrics"]["sourcing"]["version"] == 2
    with Session() as db:
        row = db.get(Run, run_["id"])
        m = dict(row.metrics)
        m["sourcing"] = {k: v for k, v in m["sourcing"].items() if k != "concentration"}
        row.metrics = m
        db.commit()
    assert "concentration" not in c.get(f"/api/runs/{run_['id']}").json()["metrics"]["sourcing"]
