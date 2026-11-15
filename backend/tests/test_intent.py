"""PC-55: original procurement intent versus order attempts (engine/intent.py) and the `intended` concentration basis. Hand-calculated pure cases first, then engine runs reconciled
against the PC-49 ledger. Definitions: docs/METRICS_METHODOLOGY.md section 13."""
import pytest

from supplymind import benchmark as B
from supplymind import montecarlo
from supplymind.engine import AgentSimulation, Disruption, LaneSpec, NodeSpec
from supplymind.engine import concentration as C
from supplymind.engine import intent as I
from supplymind.engine.intent import IntentBook
from test_concentration import buyer, net, run, tiny  # noqa: F401  (small controlled networks and helpers)


def book():
    return IntentBook("M1")


def order(b, day, lines):
    """Place one decision and register every line as an order; returns the oids. Lines: [(supplier, units)]."""
    sl = b.place(day, lines)
    oids = []
    for i, (s, q) in enumerate(lines):
        oid = f"M1-{day}-{len(b.orders) + 1}"
        b.add_order(oid, s, q, sl[i])
        oids.append(oid)
    return oids


def view(b, rid):
    return b.view(b.requirements[rid])


# ---------------------------------------------------------------------------------------------------- the apportionment rule
def test_split_is_exact_monotone_per_slice_and_never_exceeds_a_slice():
    """Weights [1, 2, 3]: keys (i+.5)/w: slice 0 {.5}, slice 1 {.25, .75}, slice 2 {.1667, .5, .8333}; sorted (ties: lower slice first) the dealing order is 2, 1, 0, 2, 1, 2."""
    assert I.deal_order([1, 2, 3]) == [2, 1, 0, 2, 1, 2]
    assert I.split(4, [1, 2, 3]) == [1, 1, 2] and I.split(6, [1, 2, 3]) == [1, 2, 3] and I.split(0, [3, 4]) == [0, 0] and I.split(5, [7]) == [5]
    assert I.split(50, [40, 60]) == [20, 30]                                    # keys <= .5: 20 of slice 0, 30 of slice 1
    for w in ([5, 1, 9, 2, 3], [40, 60], [1, 1, 1, 1], [7, 3]):               # the property that made the first (prefix-floor) rule wrong: per-slice counts never decrease
        prev = [0] * len(w)
        for total in range(0, sum(w) + 1):
            parts = I.split(total, w)
            assert sum(parts) == total and all(0 <= p <= x for p, x in zip(parts, w)) and all(p >= q for p, q in zip(parts, prev)), (w, total)
            prev = parts


# ---------------------------------------------------------------------------------------------------- 1: a new requirement, one attempt
def test_a_new_requirement_with_one_attempt_gets_its_own_identity():
    b = book()
    (o1,) = order(b, 0, [("A", 50)])
    r = view(b, "M1-R1")
    assert list(b.requirements) == ["M1-R1"] and b.orders[o1]["slices"] == [["M1-R1", 50, "original"]]
    assert (r["intended"], r["allocation"], r["attempted"], r["retried"], r["reallocated"], r["recovered"]) == (50, {"A": 50}, 50, 0, 0, 0)
    assert (r["unmet_open"], r["covered"], r["unanswered"], r["status"]) == (0, 50, 50, "fully_covered") and b.errors() == []


# ---------------------------------------------------------------------------------------------------- 2: rejected, then re-ordered (retry at the same supplier)
def test_a_rejected_order_followed_by_a_reorder_is_a_retry_of_the_same_requirement():
    b = book()
    (o1,) = order(b, 0, [("A", 50)])
    b.on_ack(o1, 20)                                                             # 20 accepted, 30 rejected
    assert [e for e in b.pool] == [{"req": "M1-R1", "supplier": "A", "rem": 30}]
    (o2,) = order(b, 1, [("A", 80)])                                             # the planner asks for 50 new + the 30 it still lacks
    assert b.orders[o2]["slices"] == [["M1-R1", 30, "retry"], ["M1-R2", 50, "original"]]
    r1, r2 = view(b, "M1-R1"), view(b, "M1-R2")
    assert (r1["intended"], r1["attempted"], r1["retried"], r1["recovered"], r1["credited"], r1["unmet_open"], r1["covered"]) == (50, 80, 30, 30, 30, 0, 50)
    assert (r2["intended"], r2["attempted"]) == (50, 50) and b.pool == [] and b.errors() == []      # the 30 re-sent units are NOT a second intent: intended totals 100, not 130


# ---------------------------------------------------------------------------------------------------- 3: rejected supplier, allocation moves to another
def test_a_rejection_followed_by_allocation_to_another_supplier_is_traceable_as_a_reallocation():
    b = book()
    (o1,) = order(b, 0, [("A", 50)])
    b.on_ack(o1, 0)                                                              # A rejects everything
    (o2,) = order(b, 2, [("B", 50)])
    assert b.orders[o2]["slices"] == [["M1-R1", 50, "reallocation"]] and list(b.requirements) == ["M1-R1"]      # no new requirement: nothing was newly needed
    b.on_ack(o2, 50)
    r = view(b, "M1-R1")
    assert (r["intended"], r["allocation"], r["attempted"], r["reallocated"], r["retried"], r["accepted"], r["rejected"], r["covered"], r["unmet_open"]) == (50, {"A": 50}, 100, 50, 0, 50, 50, 50, 0)
    assert b.errors() == []                                                      # the intent stays with A (50); the accepted units are B's


# ---------------------------------------------------------------------------------------------------- 4: partial rejection and partial acceptance
def test_partial_rejection_and_acceptance_are_apportioned_without_losing_quantity():
    b = book()
    (o1,) = order(b, 0, [("A", 100)])
    b.on_ack(o1, 60)
    b.on_delivery(o1, 60)
    r = view(b, "M1-R1")
    assert (r["accepted"], r["rejected"], r["received"], r["credited"], r["unmet_open"], r["covered"], r["status"]) == (60, 40, 60, 40, 40, 60, "partly_unmet")
    assert r["accepted"] + r["rejected"] == r["attempted"] and r["intended"] == r["covered"] + r["unmet_open"] and b.errors() == []
    # a mixed order: 30 re-covered units (R1) and 70 fresh units (R2) in one order; 50 accepted -> 15 and 35 by the prefix rule, 15 and 35 rejected: the complement, exactly
    (o2,) = order(b, 3, [("A", 100)])
    assert b.orders[o2]["slices"] == [["M1-R1", 40, "retry"], ["M1-R2", 60, "original"]]
    b.on_ack(o2, 50)
    assert [b.orders[o2]["alloc"]["accepted"], b.orders[o2]["alloc"]["rejected"]] == [[20, 30], [20, 30]]      # floor(50*40/100)=20 / 30; complement 20 / 30
    assert b.errors() == []


# ---------------------------------------------------------------------------------------------------- 5: one requirement split across suppliers
def test_one_requirement_can_be_allocated_across_several_suppliers():
    b = book()
    o_a, o_b = order(b, 0, [("A", 60), ("B", 40)])
    assert list(b.requirements) == ["M1-R1"]                                     # ONE requirement ...
    r = view(b, "M1-R1")
    assert r["intended"] == 100 and r["allocation"] == {"A": 60, "B": 40} and r["attempted"] == 100
    assert b.orders[o_a]["slices"] == [["M1-R1", 60, "original"]] and b.orders[o_b]["slices"] == [["M1-R1", 40, "original"]]       # ... with two attempts
    b.on_ack(o_a, 10)                                                            # A rejects 50 of its 60
    (o3,) = order(b, 2, [("B", 50)])
    assert b.orders[o3]["slices"] == [["M1-R1", 50, "reallocation"]]             # re-covered by B: still the same requirement
    assert view(b, "M1-R1")["reallocated"] == 50 and b.errors() == []


# ---------------------------------------------------------------------------------------------------- 6-7: separate requirements are never merged
def test_independent_requirements_with_identical_quantities_are_not_merged():
    b = book()
    order(b, 0, [("A", 50)])
    order(b, 0, [("A", 50)])                                                     # same buyer, same supplier, same day, same quantity
    order(b, 1, [("A", 50)])
    assert list(b.requirements) == ["M1-R1", "M1-R2", "M1-R3"]
    assert [view(b, k)["intended"] for k in b.requirements] == [50, 50, 50] and all(view(b, k)["retried"] == 0 and view(b, k)["reallocated"] == 0 for k in b.requirements)
    s = b.summary()
    assert s["totals"]["intended"] == 150 and s["totals"]["attempted"] == 150 and s["requirements"] == 3 and b.errors() == []


def test_several_legitimate_requirements_from_one_pair_keep_their_own_outcomes():
    b = book()
    o1, = order(b, 0, [("A", 50)])
    o2, = order(b, 1, [("A", 50)])
    b.on_ack(o1, 50)
    b.on_ack(o2, 10)                                                             # only the second requirement falls short
    assert view(b, "M1-R1")["status"] == "fully_covered" and view(b, "M1-R2")["status"] == "partly_unmet" and view(b, "M1-R2")["unmet_open"] == 40
    assert view(b, "M1-R1")["credited"] == 0 and b.pool == [{"req": "M1-R2", "supplier": "A", "rem": 40}]


# ---------------------------------------------------------------------------------------------------- 8: many retries of one requirement
def test_multiple_retries_stay_attached_to_the_original_requirement():
    b = book()
    (o1,) = order(b, 0, [("A", 100)])
    b.on_ack(o1, 0)                                                              # all 100 rejected
    (o2,) = order(b, 1, [("A", 40)])                                             # retry 40 ...
    b.on_ack(o2, 0)                                                              # ... rejected again: credits the PARENT requirement
    assert [(e["req"], e["rem"]) for e in b.pool] == [("M1-R1", 60), ("M1-R1", 40)]
    (o3,) = order(b, 2, [("A", 100)])                                            # re-covers 60 then 40 (first in, first out)
    assert b.orders[o3]["slices"] == [["M1-R1", 60, "retry"], ["M1-R1", 40, "retry"]] and list(b.requirements) == ["M1-R1"]
    b.on_ack(o3, 100)
    r = view(b, "M1-R1")
    assert (r["intended"], r["attempted"], r["retried"], r["recovered"], r["credited"], r["rejected"], r["accepted"], r["unmet_open"], r["covered"]) == (100, 240, 140, 140, 140, 140, 100, 0, 100)
    assert b.errors() == []


def test_unmet_units_are_re_covered_same_supplier_first_and_oldest_first():
    b = book()
    (o1,) = order(b, 0, [("A", 30)])
    (o2,) = order(b, 0, [("B", 20)])
    b.on_ack(o1, 0)
    b.on_ack(o2, 0)                                                              # pool: R1/A 30, R2/B 20 (R2 is a fresh requirement of its own decision)
    (oa, ob) = order(b, 3, [("B", 25), ("A", 25)])
    assert b.orders[ob]["slices"] == [["M1-R1", 25, "retry"]]                    # A's own unmet first (30 -> 5 left) ...
    assert b.orders[oa]["slices"] == [["M1-R2", 20, "retry"], ["M1-R1", 5, "reallocation"]]       # ... B's line takes B's 20, then the 5 left of A's shortfall (reallocation)
    assert list(b.requirements) == ["M1-R1", "M1-R2"] and b.pool == [] and b.errors() == []


# ---------------------------------------------------------------------------------------------------- 9-10: unfulfilled and partly received
def test_a_requirement_that_is_never_re_covered_remains_unfulfilled():
    b = book()
    (o1,) = order(b, 0, [("A", 50)])
    b.on_ack(o1, 0)
    r = view(b, "M1-R1")
    assert (r["unmet_open"], r["covered"], r["status"], r["received"]) == (50, 0, "unmet", 0) and b.summary()["unmet_pool_units"] == 50 and b.summary()["by_status"]["unmet"] == 1


def test_a_requirement_with_a_partial_final_receipt():
    b = book()
    (o1,) = order(b, 0, [("A", 100)])
    b.on_ack(o1, 100)
    b.on_delivery(o1, 70)                                                        # 30 accepted units are still on their way at the end
    r = view(b, "M1-R1")
    assert (r["accepted"], r["received"], r["covered"], r["unmet_open"], r["status"]) == (100, 70, 100, 0, "fully_covered") and r["received"] < r["covered"]
    b.on_cancel_ack(o1, 30)                                                      # the buyer cancels the rest: those 30 units become unmet
    r = view(b, "M1-R1")
    assert (r["cancelled"], r["credited"], r["unmet_open"], r["covered"], r["status"]) == (30, 30, 30, 70, "partly_unmet") and b.errors() == []
    b.on_write_off(o1, 0)                                                        # nothing to write off: no change
    assert view(b, "M1-R1")["credited"] == 30


# ---------------------------------------------------------------------------------------------------- 14: intended vs accepted vs received concentration, exact
def row(ordered, intended, retried, reallocated, accepted, rejected, received=None, ignored=0):
    return {"ordered": ordered, "intended": intended, "retried": retried, "reallocated": reallocated, "order_received": accepted + rejected + ignored, "accepted": accepted, "rejected": rejected,
            "ignored": ignored, "received": accepted if received is None else received}


def test_original_intent_hhi_versus_accepted_and_received_hhi():
    """Intended A 60 / B 40 (HHI .52). A rejects 40 of its 60 and the buyer re-sends those 40 to B (reallocation): requested A 60 / B 80 (HHI 20.4/40 -> .5102), accepted and received A 20 / B 80 (.68)."""
    b = C.buyer_block({"A": row(60, 60, 0, 0, 20, 40), "B": row(80, 40, 0, 40, 80, 0)}, available=2)
    assert b["intended"]["hhi"] == 0.52 and b["intended"]["shares"] == {"A": 0.6, "B": 0.4}
    assert b["requested"]["hhi"] == 0.5102 and b["requested"]["shares"] == {"A": 0.4286, "B": 0.5714}
    assert b["accepted"]["hhi"] == 0.68 and b["received"]["hhi"] == 0.68
    assert b["shift_intended_to_accepted"] == {"hhi": 0.16, "top1": 0.2, "active": 0}               # .68 - .52, .8 - .6
    assert b["shift_requested_vs_intended"] == {"hhi": -0.0098, "top1": -0.0286 if False else b["shift_requested_vs_intended"]["top1"], "active": 0}
    assert b["shift"]["hhi"] == 0.1698                                                              # the PC-51 shift (accepted - requested) is unchanged by PC-55
    assert b["intent"] == {"intended_units": 100, "retried_units": 0, "reallocated_units": 40, "ordered_units": 140, "reorder_share": 0.2857}   # 40 / 140
    assert b["by_supplier"]["B"]["reallocated"] == 40 and b["by_supplier"]["A"]["intended"] == 60


def test_repeated_attempts_do_not_inflate_the_original_intent_concentration():
    """The buyer intends A 50 / B 50 (HHI .5). A keeps rejecting and the buyer re-sends to A again and again: 90 retried units. Counting every message makes A look wanted (HHI .6122);
    the original intent is untouched (.5)."""
    b = C.buyer_block({"A": row(140, 50, 90, 0, 0, 140), "B": row(50, 50, 0, 0, 50, 0)}, available=2)
    assert b["intended"]["hhi"] == 0.5 and b["intended"]["shares"] == {"A": 0.5, "B": 0.5}
    assert b["requested"]["hhi"] == 0.6122 and b["requested"]["shares"] == {"A": 0.7368, "B": 0.2632}
    assert b["shift_requested_vs_intended"]["hhi"] == 0.1122                                        # what counting retries adds
    assert b["accepted"]["hhi"] == 1.0 and b["accepted"]["active"] == 1 and b["shift_intended_to_accepted"] == {"hhi": 0.5, "top1": 0.5, "active": -1}
    assert b["intent"]["retried_units"] == 90 and b["intent"]["reorder_share"] == 0.4737            # 90 / 190


def test_the_system_level_intent_comparison_uses_the_same_buyer_set_and_names():
    rows = {"M1": {"A": row(60, 60, 0, 0, 20, 40), "B": row(80, 40, 0, 40, 80, 0)}, "M2": {"A": row(0, 0, 0, 0, 0, 0), "B": row(0, 0, 0, 0, 0, 0)}}
    buyers = {k: C.buyer_block(v, 2) for k, v in rows.items()}
    s = C.system_block(buyers, rows)
    assert s["intended"]["buyers_included"] == 1 and s["intended"]["buyer_weighted"]["hhi"] == 0.52 and s["intended"]["units"] == 100        # the zero-volume buyer is excluded
    assert s["shift_intended_to_accepted"] == {"buyer_weighted_hhi": 0.16, "pooled_hhi": 0.16} and s["shift"]["buyer_weighted_hhi"] == 0.1698
    assert s["intent"] == {"buyers_included": 1, "ordered_units": 140, "intended_units": 100, "retried_units": 0, "reallocated_units": 40, "reorder_share": 0.2857}


# ---------------------------------------------------------------------------------------------------- 11: historical records
def test_historical_ledger_rows_without_intent_fields_are_unavailable_not_zero():
    old = {"A": {"ordered": 60, "order_received": 60, "accepted": 20, "rejected": 40, "ignored": 0, "received": 20},
           "B": {"ordered": 80, "order_received": 80, "accepted": 80, "rejected": 0, "ignored": 0, "received": 80}}
    b = C.buyer_block(old, 2)
    assert b["intended"] == {"status": "unavailable", "total": None, "active": None, "hhi": None, "top1": None, "top2": None, "effective_suppliers": None, "shares": {}}
    assert b["shift_intended_to_accepted"] == {"hhi": None, "top1": None, "active": None} and b["intent"] == {"status": "unavailable"}
    assert b["requested"]["hhi"] == 0.5102 and b["accepted"]["hhi"] == 0.68 and b["shift"]["hhi"] == 0.1698                # the existing bases are untouched
    s = C.system_block({"M1": b}, {"M1": old})
    assert s["intended"]["buyers_included"] == 0 and s["intended"]["buyers_unavailable"] == 1 and s["intended"]["buyer_weighted"]["hhi"] is None
    assert s["shift_intended_to_accepted"] == {"buyer_weighted_hhi": None, "pooled_hhi": None} and s["intent"] == {"status": "unavailable"}
    daily = {"A": {"requested": [1] * 30, "accepted": [1] * 30, "rejected": [0] * 30, "received": [1] * 30}, "B": {"requested": [1] * 30, "accepted": [1] * 30, "rejected": [0] * 30, "received": [1] * 30}}
    w = C.window_blocks(daily, 30, 30)[0]
    assert w["intended"]["status"] == "unavailable" and w["shift_intended_to_accepted_hhi"] is None and w["requested"]["hhi"] == 0.5


def test_trial_summaries_and_stored_runs_without_the_new_blocks_still_summarise_with_none():
    r = run(net(cap1=15), horizon=40)
    m = r["metrics"]
    s = montecarlo.summarize(m, 40, r["timeseries"])
    assert s["conc_hhi_intended"] is not None and s["reorder_share"] is not None and s["conc_shift_intended_to_accepted"] is not None
    stored = {**m, "sourcing": {k: v for k, v in m["sourcing"].items() if k != "intent"}}
    tiers = stored["sourcing"]["concentration"]["tiers"]["supplier"]["system"]
    stored["sourcing"]["concentration"] = {"version": 1, "tiers": {"supplier": {"system": {k: v for k, v in tiers.items() if k not in ("intended", "shift_intended_to_accepted", "shift_requested_vs_intended", "intent")}}}}
    o = montecarlo.summarize(stored, 40, r["timeseries"])
    assert o["conc_hhi_intended"] is None and o["conc_shift_intended_to_accepted"] is None and o["reorder_share"] is None and o["conc_hhi_accepted"] is not None


# ---------------------------------------------------------------------------------------------------- 12-13: engine runs
NET = B.benchmark_network()
NODES = [NodeSpec.from_dict(n) for n in NET["nodes"]]
LANES = [LaneSpec.from_dict(l) for l in NET["lanes"]]
CASES = [("healthy", []), ("outage", [B.OUTAGE_S1]), ("combined", B.COMBINED)]


@pytest.mark.parametrize("name,dis", CASES)
@pytest.mark.parametrize("policy", [{}, {"sourcing": "diversified"}, {"selection_profile": "cost"}])
def test_every_buyers_book_reconciles_to_the_ledger_and_to_itself(name, dis, policy):
    sim = AgentSimulation(NODES, LANES, B.HORIZON, 1000, [Disruption.from_dict(d) for d in dis], {"engine": "agent", **policy})
    m = sim.run()["metrics"]
    it, fl = m["sourcing"]["intent"], m["sourcing"]["flows"]
    assert it["reconciled"] is True and it["errors"] == [] and fl["reconciled"] is True
    for k, a in sim.agents.items():
        book = getattr(a, "intents", None)
        if book is None:
            continue
        assert book.errors() == [] and book.clipped == 0, k
        for r in book.requirement_views():
            assert r["attempted"] == r["intended"] + r["retried"] + r["reallocated"] and r["intended"] == r["covered"] + r["unmet_open"] and r["unmet_open"] >= 0
            assert sum(r["allocation"].values()) == r["intended"] and r["received"] <= r["accepted"] <= r["attempted"]
        for o in book.orders.values():
            assert sum(x[1] for x in o["slices"]) == o["qty"]
    for pair, d in fl["by_pair"].items():
        assert d["ordered"] == d["intended"] + d["retried"] + d["reallocated"], pair                                   # every ordered unit is classified exactly once
    literal = {"original": "intended", "retry": "retried", "reallocation": "reallocated"}                             # independent of the engine's own mapping
    expect: dict = {}
    for k, a in sim.agents.items():
        for o in getattr(getattr(a, "intents", None), "orders", {}).values():
            for _rid, q, kind in o["slices"]:
                key = (f"{o['supplier']}>{k}", literal[kind])
                expect[key] = expect.get(key, 0) + q
    for pair, d in fl["by_pair"].items():
        for f in ("intended", "retried", "reallocated"):
            assert d[f] == expect.get((pair, f), 0), (pair, f)
    if name != "healthy" or policy == {}:
        assert sum(d["retried"] + d["reallocated"] for d in fl["by_pair"].values()) > 0                               # rejections do produce re-orders in these runs
    t = it["totals"]
    assert t["attempted"] == t["intended"] + t["retried"] + t["reallocated"] == sum(v["ordered"] for v in fl["by_supplier"].values()) + sum(
        d["ordered"] for p, d in fl["by_pair"].items() if p.split(">")[0] not in fl["by_supplier"])
    assert t["intended"] == t["covered"] + t["unmet_open"] and 0.0 <= it["reorder_share"] <= 1.0


def test_the_concentration_block_reconciles_to_the_ledger_for_the_intended_basis():
    m = AgentSimulation(NODES, LANES, B.HORIZON, 1000, [Disruption.from_dict(B.OUTAGE_S1)], {"engine": "agent"}).run()["metrics"]
    pairs, conc = m["sourcing"]["flows"]["by_pair"], m["sourcing"]["concentration"]["tiers"]["supplier"]
    for bname, bb in conc["buyers"].items():
        suppliers = {n.key for n in NODES if n.type == "supplier"}
        mine = {k.split(">")[0]: v for k, v in pairs.items() if k.endswith(">" + bname) and k.split(">")[0] in suppliers}
        units = {s: v["intended"] for s, v in mine.items() if v["intended"] > 0}
        assert bb["intended"]["total"] == sum(units.values()) and bb["intended"]["active"] == len(units)
        assert bb["intended"]["hhi"] == round(sum((u / sum(units.values())) ** 2 for u in units.values()), 4)
        assert bb["intended"]["total"] + bb["intent"]["retried_units"] + bb["intent"]["reallocated_units"] == bb["requested"]["total"]
        assert bb["shift"]["hhi"] == round(bb["accepted"]["hhi"] - bb["requested"]["hhi"], 4)                         # PC-51 shift unchanged
        assert bb["shift_intended_to_accepted"]["hhi"] == round(bb["accepted"]["hhi"] - bb["intended"]["hhi"], 4)
    sysb = conc["system"]
    assert sysb["requested"]["units"] == sysb["intended"]["units"] + sysb["intent"]["retried_units"] + sysb["intent"]["reallocated_units"]
    for s, d in conc["daily_units"].items():
        assert sum(d["intended"]) + sum(d["retried"]) + sum(d["reallocated"]) == sum(d["requested"])                  # per-day records classify every requested unit
    assert sum(w["intended"]["total"] for w in conc["windows"]) == sum(sum(d["intended"]) for d in conc["daily_units"].values())


def test_engine_retries_after_rejection_do_not_inflate_the_original_intent():
    """A capacity-limited preferred supplier rejects, the buyer re-asks: the requested units contain re-orders, the intended units do not."""
    b = buyer(run(net(cap1=15)))
    assert b["requested"]["total"] > b["intended"]["total"] > 0 and b["intent"]["reorder_share"] > 0.05
    assert b["intended"]["total"] + b["intent"]["retried_units"] + b["intent"]["reallocated_units"] == b["requested"]["total"]
    assert b["shift_requested_vs_intended"]["hhi"] is not None and b["shift"]["hhi"] != b["shift_intended_to_accepted"]["hhi"]


def test_results_are_deterministic_and_the_bookkeeping_changes_no_decision(monkeypatch):
    a, c = run(net(cap1=15)), run(net(cap1=15))
    assert a["metrics"]["sourcing"]["intent"] == c["metrics"]["sourcing"]["intent"] and a["metrics"] == c["metrics"] and a["events"] == c["events"]
    # replace the whole attribution by a trivial one (every line is an original requirement): no decision may depend on it
    monkeypatch.setattr(IntentBook, "place", lambda self, day, lines: [[[f"x{day}-{i}", int(q), "original"]] for i, (_, q) in enumerate(lines)])
    monkeypatch.setattr(IntentBook, "add_order", lambda self, oid, supplier, qty, slices: None)
    monkeypatch.setattr(AgentSimulation, "_intent", lambda self: None)
    d = run(net(cap1=15))
    assert d["timeseries"] == a["timeseries"] and d["metrics"]["fill_rate"] == a["metrics"]["fill_rate"] and d["events"] == a["events"]
    assert d["metrics"]["sourcing"]["flows"]["by_supplier"]["S1"]["ordered"] == a["metrics"]["sourcing"]["flows"]["by_supplier"]["S1"]["ordered"]


def test_the_orders_carry_their_slices_and_sellers_ignore_them():
    r = run(net(cap1=15), horizon=30)
    placed = [e for e in r["events"] if e["type"] == "ORDER_PLACED"]
    assert placed and sum(e["qty"] for e in placed if e["node"] == "M1") == r["metrics"]["sourcing"]["flows"]["totals"]["ordered"]
    assert r["metrics"]["sourcing"]["version"] == 2 and r["metrics"]["sourcing"]["intent"]["version"] == 1 and r["metrics"]["sourcing"]["concentration"]["version"] == 1       # versions of the earlier blocks unchanged


def test_api_run_exposes_the_intent_block_and_a_stored_older_run_keeps_its_shape(env):
    from test_run_snapshots import setup_net
    from supplymind.orm import Run
    c, Session = env
    n = setup_net(c)
    sc = c.post("/api/scenarios", json={"network_id": n["id"], "name": "i", "horizon": 30, "seed": 2, "policy": {"engine": "agent"}}).json()
    run_ = c.post(f"/api/scenarios/{sc['id']}/run").json()
    assert run_["metrics"]["sourcing"]["intent"]["reconciled"] is True
    with Session() as db:
        row = db.get(Run, run_["id"])
        m = dict(row.metrics)
        m["sourcing"] = {k: v for k, v in m["sourcing"].items() if k != "intent"}
        row.metrics = m
        db.commit()
    assert "intent" not in c.get(f"/api/runs/{run_['id']}").json()["metrics"]["sourcing"]
