"""PC-59: attribution conventions for procurement intent (engine/intent.py `IntentBook(convention=...)`): reference (PC-55), pending_aware, fifo_any, proportional.
Hand-calculated pure cases for every convention, then engine runs: exact reconciliation under every convention, determinism, and invariance of every decision and event.
The expected values below are worked out by hand (comments); the reconciliation checks recompute from the raw slices with the LITERAL kind names, not with the helpers under test."""
import pytest

from supplymind import benchmark as B
from supplymind.engine import AgentSimulation, Disruption, LaneSpec, NodeSpec
from supplymind.engine import concentration as C
from supplymind.engine.intent import CONVENTIONS, IntentBook
from test_concentration import net, run  # noqa: F401

ALTERNATIVES = ("pending_aware", "fifo_any", "proportional")


def book(conv="reference"):
    return IntentBook("M1", conv)


def order(b, day, lines, cap=None):
    """Place one decision and register each line as an order; returns the oids. Lines: [(supplier, units)]."""
    sl = b.place(day, lines, recovery_cap=cap)
    oids = []
    for i, (s, q) in enumerate(lines):
        oid = f"M1-{day}-{len(b.orders) + 1}"
        b.add_order(oid, s, q, sl[i])
        oids.append(oid)
    return oids


def slices(b, oid):
    return b.orders[oid]["slices"]


def view(b, rid):
    return b.view(b.requirements[rid])


def test_the_four_conventions_exist_and_unknown_ones_are_refused():
    assert CONVENTIONS == ("reference", "pending_aware", "fifo_any", "proportional")
    with pytest.raises(ValueError):
        IntentBook("M1", "guess")
    with pytest.raises(ValueError):
        sim(conventions=("nope",))


# ---------------------------------------------------------------------------------------------------- 1, 3, 4: pending orders, late acknowledgements, outstanding quantities
@pytest.mark.parametrize("conv", CONVENTIONS)
def test_a_pending_order_followed_by_another_decision_is_fresh_and_a_late_ack_does_not_change_it(conv):
    """O1 [A 50] is unanswered when the next decision [A 40] is taken (the planner counts O1 as inbound, so 40 is a new need): both are fresh. The ACK of O1 (20 accepted, 30 rejected)
    arrives only afterwards: it credits R1 but must not re-classify the already placed O2."""
    b = book(conv)
    (o1,) = order(b, 0, [("A", 50)])
    (o2,) = order(b, 1, [("A", 40)])                                             # placed while O1 is pending
    assert slices(b, o1) == [["M1-R1", 50, "original"]] and slices(b, o2) == [["M1-R2", 40, "original"]]
    assert b.pool == [] and view(b, "M1-R1")["unanswered"] == 50 and view(b, "M1-R1")["unmet_open"] == 0          # pending is NOT a shortfall
    b.on_ack(o1, 20)                                                             # delayed acknowledgement, after the second order
    assert slices(b, o2) == [["M1-R2", 40, "original"]]                          # unchanged
    r1, r2 = view(b, "M1-R1"), view(b, "M1-R2")
    assert (r1["accepted"], r1["rejected"], r1["credited"], r1["unmet_open"], r1["covered"], r1["unanswered"]) == (20, 30, 30, 30, 20, 0)
    assert (r2["accepted"], r2["rejected"], r2["credited"], r2["unanswered"], r2["status"]) == (0, 0, 0, 40, "fully_covered")      # R2 is still outstanding, not failed
    assert [(e["req"], e["supplier"], e["rem"]) for e in b.pool] == [("M1-R1", "A", 30)] and b.errors() == []


@pytest.mark.parametrize("conv", CONVENTIONS)
def test_partial_acceptance_while_other_quantities_remain_outstanding(conv):
    b = book(conv)
    o1, o2 = order(b, 0, [("A", 100), ("B", 60)])                                # ONE decision allocated over two suppliers
    b.on_ack(o1, 70)                                                             # A accepts 70 of 100; B has not answered
    r1, r2 = view(b, "M1-R1"), view(b, "M1-R1")                                  # one requirement (one decision, two suppliers)
    assert list(b.requirements) == ["M1-R1"] and r1["intended"] == 160 and r1["allocation"] == {"A": 100, "B": 60}
    assert (r1["accepted"], r1["rejected"], r1["credited"], r1["unanswered"], r1["unmet_open"], r1["covered"]) == (70, 30, 30, 60, 30, 130)      # 60 outstanding, 30 confirmed short
    assert b.pool == [{"req": "M1-R1", "supplier": "A", "rem": 30}] and b.errors() == []
    b.on_ack(o2, 0)                                                              # B now rejects everything
    r1 = view(b, "M1-R1")
    assert (r1["credited"], r1["unmet_open"], r1["unanswered"], r1["covered"]) == (90, 90, 0, 70)


# ---------------------------------------------------------------------------------------------------- 5, 6: coverage by the same or another supplier
@pytest.mark.parametrize("conv", ("reference", "fifo_any", "proportional"))
def test_rejection_followed_by_same_supplier_coverage(conv):
    b = book(conv)
    (o1,) = order(b, 0, [("A", 50)])
    b.on_ack(o1, 20)
    (o2,) = order(b, 2, [("A", 100)])
    assert slices(b, o2) == [["M1-R1", 30, "retry"], ["M1-R2", 70, "original"]]
    r1 = view(b, "M1-R1")
    assert (r1["intended"], r1["attempted"], r1["retried"], r1["recovered"], r1["unmet_open"]) == (50, 80, 30, 30, 0) and b.errors() == []


def test_pending_aware_covers_only_what_the_buyers_own_plan_attributes_to_the_shortfall():
    b = book("pending_aware")
    (o1,) = order(b, 0, [("A", 50)])
    b.on_ack(o1, 20)                                                             # 30 confirmed unmet
    (o2,) = order(b, 2, [("A", 100)], cap=10)                                    # the plan says 10 of the 100 units are due to the shortfall (planner: u / smoothing_days)
    assert slices(b, o2) == [["M1-R1", 10, "retry"], ["M1-R2", 90, "original"]]
    r1 = view(b, "M1-R1")
    assert (r1["credited"], r1["recovered"], r1["unmet_open"], r1["covered"], r1["status"]) == (30, 10, 20, 30, "partly_unmet")      # 20 are still unmet and stay in the pool
    assert b.pool == [{"req": "M1-R1", "supplier": "A", "rem": 20}]
    (o3,) = order(b, 3, [("A", 100)], cap=7)                                     # the next day's plan attributes 7 of the remaining 20
    assert slices(b, o3) == [["M1-R1", 7, "retry"], ["M1-R3", 93, "original"]] and b.pool == [{"req": "M1-R1", "supplier": "A", "rem": 13}]
    assert b.errors() == []


def test_pending_aware_without_information_or_with_a_large_cap_equals_the_reference_and_a_zero_cap_covers_nothing():
    def play(conv, cap):
        b = book(conv)
        (o1,) = order(b, 0, [("A", 50)])
        b.on_ack(o1, 20)
        (o2,) = order(b, 2, [("A", 100)], cap=cap)
        return slices(b, o2)
    ref = play("reference", None)
    assert play("pending_aware", None) == ref == [["M1-R1", 30, "retry"], ["M1-R2", 70, "original"]]
    assert play("pending_aware", 500) == ref                                     # a cap above the pool changes nothing
    assert play("pending_aware", 0) == [["M1-R2", 100, "original"]]              # nothing is attributed to the shortfall: all fresh, the pool stays


@pytest.mark.parametrize("conv", ("reference", "fifo_any", "proportional"))
def test_rejection_followed_by_coverage_from_a_different_supplier_is_a_reallocation(conv):
    b = book(conv)
    (o1,) = order(b, 0, [("A", 50)])
    b.on_ack(o1, 20)
    (o2,) = order(b, 2, [("B", 100)])
    assert slices(b, o2) == [["M1-R1", 30, "reallocation"], ["M1-R2", 70, "original"]]
    r1 = view(b, "M1-R1")
    assert (r1["allocation"], r1["reallocated"], r1["retried"], r1["unmet_open"]) == ({"A": 50}, 30, 0, 0) and b.errors() == []          # the intent stays with A


# ---------------------------------------------------------------------------------------------------- 7, 8: supplier-agnostic FIFO and proportional allocation
def two_entry_pool(conv):
    """Pool of two confirmed shortfalls: R1 at A (30, the older) and R2 at B (20, the newer)."""
    b = book(conv)
    (o1,) = order(b, 0, [("A", 30)])
    (o2,) = order(b, 0, [("B", 20)])
    b.on_ack(o1, 0)
    b.on_ack(o2, 0)
    assert [(e["req"], e["supplier"], e["rem"]) for e in b.pool] == [("M1-R1", "A", 30), ("M1-R2", "B", 20)]
    return b


def test_reference_prefers_the_same_supplier_and_supplier_agnostic_fifo_does_not():
    """Decision [B 25, A 25]. Reference: pass 1 B takes B's own 20 (R2, retry), A takes A's own 25 (R1, retry); pass 2: B's last 5 take what is left of R1 (reallocation).
    fifo_any: line B (first) takes the OLDEST units whatever their supplier: R1/A 25 (reallocation); line A takes the 5 left of R1 (retry) and R2/B 20 (reallocation)."""
    r = two_entry_pool("reference")
    (ob, oa) = order(r, 3, [("B", 25), ("A", 25)])
    assert slices(r, ob) == [["M1-R2", 20, "retry"], ["M1-R1", 5, "reallocation"]] and slices(r, oa) == [["M1-R1", 25, "retry"]]
    f = two_entry_pool("fifo_any")
    (fb, fa) = order(f, 3, [("B", 25), ("A", 25)])
    assert slices(f, fb) == [["M1-R1", 25, "reallocation"]] and slices(f, fa) == [["M1-R1", 5, "retry"], ["M1-R2", 20, "reallocation"]]
    for x, retried, realloc in ((r, 45, 5), (f, 5, 45)):                         # the same 50 units are re-covered; only the retry / reallocation split differs
        t = x.summary()["totals"]
        assert (t["retried"], t["reallocated"], t["recovered"], t["intended"]) == (retried, realloc, 50, 50) and x.pool == [] and x.errors() == []


def test_proportional_attribution_spreads_the_recovery_over_lines_and_entries_in_proportion():
    """Pool R1/A 3 (older) and R2/A 1; decision [A 2, B 2] (Q = 4, all of it recovery). Dealing orders: lines [2,2] -> 0,1,0,1; entries [3,1]: keys R1 {.167,.5,.833}, R2 {.5}
    -> 0,0,1,0. Unit pairs (line, entry): (0,0) (1,0) (0,1) (1,0): line A takes R1 1 and R2 1 (both at supplier A: retries), line B takes R1 2 (reallocation)."""
    b = book("proportional")
    (o1,) = order(b, 0, [("A", 3)])
    (o2,) = order(b, 0, [("A", 1)])
    b.on_ack(o1, 0)
    b.on_ack(o2, 0)
    (oa, ob) = order(b, 2, [("A", 2), ("B", 2)])
    assert slices(b, oa) == [["M1-R1", 1, "retry"], ["M1-R2", 1, "retry"]] and slices(b, ob) == [["M1-R1", 2, "reallocation"]]
    t = b.summary()["totals"]
    assert (t["retried"], t["reallocated"], t["intended"], t["unmet_open"]) == (2, 2, 4, 0) and b.errors() == []
    # the reference gives the same totals with a different composition: A takes R1 2 (retry); B takes the last R1 1 and R2 1 (reallocations, oldest first)
    r = book("reference")
    (p1,) = order(r, 0, [("A", 3)])
    (p2,) = order(r, 0, [("A", 1)])
    r.on_ack(p1, 0)
    r.on_ack(p2, 0)
    (ra, rb) = order(r, 2, [("A", 2), ("B", 2)])
    assert slices(r, ra) == [["M1-R1", 2, "retry"]] and slices(r, rb) == [["M1-R1", 1, "reallocation"], ["M1-R2", 1, "reallocation"]]


def test_proportional_allocation_over_entries_matches_an_independent_calculation():
    """Pool entries of 30 and 50 units, one line of 60: the first 60 of the merged key list of the two entries (keys (i + .5) / w): entry 1 owns 23, entry 2 owns 37
    (at key .75 both have a key; the lower entry goes first, so entry 1 gets the 23rd)."""
    b = book("proportional")
    (o1,) = order(b, 0, [("A", 30)])
    (o2,) = order(b, 0, [("A", 50)])
    b.on_ack(o1, 0)
    b.on_ack(o2, 0)
    (o3,) = order(b, 2, [("A", 60)])
    assert slices(b, o3) == [["M1-R1", 23, "retry"], ["M1-R2", 37, "retry"]]
    keys = sorted(((i + 0.5) / w, j) for j, w in enumerate((30, 50)) for i in range(w))[:60]                  # restating the documented rule, independent of `deal_order`
    assert [sum(1 for _, j in keys if j == e) for e in (0, 1)] == [23, 37]
    assert [(e["req"], e["rem"]) for e in b.pool] == [("M1-R1", 7), ("M1-R2", 13)] and b.errors() == []


# ---------------------------------------------------------------------------------------------------- 9: cancellation and write-off
@pytest.mark.parametrize("conv", ("reference", "fifo_any"))
def test_cancelled_and_written_off_units_enter_the_pool_as_confirmed_shortfalls_oldest_first(conv):
    b = book(conv)
    (o1,) = order(b, 0, [("A", 100)])
    b.on_ack(o1, 100)                                                            # fully accepted ...
    (o2,) = order(b, 1, [("A", 50)])                                             # an order to a silent supplier, placed BEFORE anything is known to be unmet (so it is fresh)
    b.on_cancel_ack(o1, 30)                                                      # ... 30 units of o1 are then cancelled and the cancellation acknowledged
    b.on_write_off(o2, 50)                                                       # ... and o2 is written off after its cancel was never acknowledged
    assert [(e["req"], e["rem"]) for e in b.pool] == [("M1-R1", 30), ("M1-R2", 50)] and view(b, "M1-R2")["credited"] == 50 and view(b, "M1-R2")["rejected"] == 0   # not "rejected"
    (o3,) = order(b, 4, [("A", 60)])
    assert slices(b, o3) == [["M1-R1", 30, "retry"], ["M1-R2", 30, "retry"]] and b.pool == [{"req": "M1-R2", "supplier": "A", "rem": 20}] and b.errors() == []


def test_an_unanswered_order_is_never_treated_as_rejected():
    b = book("pending_aware")
    (o1,) = order(b, 0, [("A", 50)])
    for day in range(1, 6):                                                      # many days pass without an answer: nothing enters the pool
        (_,) = order(b, day, [("A", 10)], cap=999)
    assert b.pool == [] and all(view(b, r)["unmet_open"] == 0 for r in b.requirements) and view(b, "M1-R1")["unanswered"] == 50


# ---------------------------------------------------------------------------------------------------- 10, 11: independent requirements are never merged
@pytest.mark.parametrize("conv", CONVENTIONS)
def test_multiple_outstanding_orders_of_independent_requirements_and_identical_quantities(conv):
    b = book(conv)
    (o1,) = order(b, 0, [("A", 50)])
    (o2,) = order(b, 0, [("B", 40)])                                             # two decisions of the same day
    (o3,) = order(b, 1, [("A", 50)])                                             # identical quantity, same buyer and supplier as o1, no shortfall anywhere
    assert list(b.requirements) == ["M1-R1", "M1-R2", "M1-R3"] and [view(b, k)["intended"] for k in b.requirements] == [50, 40, 50] and b.pool == []
    b.on_ack(o2, 0)                                                              # only the second requirement falls short
    (o4,) = order(b, 3, [("A", 60)])
    cover = {"reference": 40, "fifo_any": 40, "proportional": 40, "pending_aware": 40}[conv]
    assert slices(b, o4) == [["M1-R2", cover, "reallocation"], ["M1-R4", 60 - cover, "original"]]                  # R1 and R3 (outstanding, identical to each other) are untouched
    assert view(b, "M1-R1")["recovered"] == 0 and view(b, "M1-R3")["recovered"] == 0 and view(b, "M1-R2")["unmet_open"] == 0 and b.errors() == []


# ---------------------------------------------------------------------------------------------------- 15: materially different HHI values
def intended_hhi(b):
    return C.share_stats(b.summary()["intended_by_supplier"])["hhi"]


def test_conventions_can_give_materially_different_intended_concentration_for_the_same_events():
    """R1: [A 60], fully rejected. Next decision [B 60, A 60] (a 50/50 split). Intended units by supplier after it:
      reference     the pool (A 60) is re-covered by the A line (retry): fresh B 60 only        -> A 60 (R1) + B 60            HHI .5
      fifo_any      the first line (B) takes the oldest units (reallocation): fresh A 60 only    -> A 60 + A 60 = 120, B 0     HHI 1.0
      proportional  30 / 30 over the two lines: fresh B 30, A 30                                 -> A 90, B 30                 HHI .625
      pending_aware the plan attributes 20 units to the shortfall: A line retries 20, fresh A 40 + B 60 -> A 100, B 60        HHI .5312 (exactly .53125: Python rounds half to even)"""
    out = {}
    for conv, cap in (("reference", None), ("fifo_any", None), ("proportional", None), ("pending_aware", 20)):
        b = book(conv)
        (o1,) = order(b, 0, [("A", 60)])
        b.on_ack(o1, 0)
        order(b, 2, [("B", 60), ("A", 60)], cap=cap)
        out[conv] = (intended_hhi(b), dict(b.summary()["intended_by_supplier"]), b.errors())
    assert out["reference"][:2] == (0.5, {"A": 60, "B": 60}) and out["fifo_any"][:2] == (1.0, {"A": 120}) and out["proportional"][:2] == (0.625, {"A": 90, "B": 30})
    assert out["pending_aware"][:2] == (0.5312, {"A": 100, "B": 60}) and all(v[2] == [] for v in out.values())
    assert max(v[0] for v in out.values()) - min(v[0] for v in out.values()) == pytest.approx(0.5, abs=1e-9)           # a spread of 0.5 HHI points from the convention alone


@pytest.mark.parametrize("conv", CONVENTIONS)
def test_every_convention_preserves_the_exact_integer_accounting(conv):
    """A longer scripted history with partial acceptance, repeated rejection, cancellation and write-off."""
    b = book(conv)
    (o1,) = order(b, 0, [("A", 60), ("B", 40)] and [("A", 60)])
    (o2,) = order(b, 0, [("B", 40)])
    b.on_ack(o1, 25)
    b.on_ack(o2, 0)
    for day, lines, cap in ((2, [("A", 45), ("B", 30)], 18), (3, [("B", 50)], 12), (4, [("A", 30), ("B", 30)], 30)):
        oids = order(b, day, lines, cap=cap)
        for k, oid in enumerate(oids):
            b.on_ack(oid, [0, 10][(day + k) % 2])
    b.on_cancel_ack(o1, 5)
    b.on_write_off(o2, 0)
    for oid, o in b.orders.items():
        assert sum(x[1] for x in o["slices"]) == o["qty"]                         # every order is attributed exactly once
    assert b.errors() == [] and b.clipped == 0
    t = b.summary()["totals"]
    assert t["attempted"] == t["intended"] + t["retried"] + t["reallocated"] == sum(o["qty"] for o in b.orders.values())
    assert t["intended"] == t["covered"] + t["unmet_open"] and t["recovered"] == t["retried"] + t["reallocated"] and t["unmet_open"] == sum(e["rem"] for e in b.pool)
    for r in b.requirement_views():
        assert r["accepted"] + r["rejected"] <= r["attempted"] and r["received"] <= r["accepted"] and r["unmet_open"] >= 0 and sum(r["allocation"].values()) == r["intended"]


# ---------------------------------------------------------------------------------------------------- engine runs: reconciliation, determinism, invariance
NET = B.benchmark_network()
NODES = [NodeSpec.from_dict(n) for n in NET["nodes"]]
LANES = [LaneSpec.from_dict(l) for l in NET["lanes"]]
LITERAL = {"original": "intended", "retry": "retried", "reallocation": "reallocated"}


def sim(dis=(), policy=None, conventions=CONVENTIONS, seed=1000, horizon=B.HORIZON):
    return AgentSimulation(NODES, LANES, horizon, seed, [Disruption.from_dict(d) for d in dis], {"engine": "agent", **(policy or {})}, intent_conventions=conventions)


@pytest.mark.parametrize("dis", [[], [B.OUTAGE_S1], B.COMBINED])
@pytest.mark.parametrize("policy", [{}, {"sourcing": "diversified"}, {"selection_profile": "cost"}])
def test_every_convention_reconciles_exactly_to_the_ledger_in_every_scenario(dis, policy):
    s = sim(dis, policy)
    m = s.run()["metrics"]["sourcing"]
    sens, flows = m["intent_sensitivity"], m["flows"]
    assert sens["reconciled"] is True and sens["errors"] == [] and flows["reconciled"] is True and m["intent"]["reconciled"] is True
    suppliers = {n.key for n in NODES if n.type == "supplier"}
    ref_blocks = sens["conventions"]["reference"]["supplier_tier"]["buyers"]
    for conv in CONVENTIONS:
        books = {k: (a.intents if conv == "reference" else a.alt_intents[conv]) for k, a in s.agents.items() if hasattr(a, "intents")}
        got = sens["conventions"][conv]["supplier_tier"]["buyers"]
        for k, bk in books.items():
            assert bk.errors() == [] and bk.clipped == 0, (conv, k)
            per: dict = {}
            for o in bk.orders.values():
                assert sum(x[1] for x in o["slices"]) == o["qty"]                                                   # slices sum to the order
                if o["supplier"] in suppliers:
                    for _rid, q, kind in o["slices"]:
                        per[(o["supplier"], LITERAL[kind])] = per.get((o["supplier"], LITERAL[kind]), 0) + q
            if k not in got:
                continue
            for sup, row in got[k]["by_supplier"].items():                                                           # the reported per-supplier numbers = the raw slices
                assert (row["intended"], row["retried"], row["reallocated"]) == (per.get((sup, "intended"), 0), per.get((sup, "retried"), 0), per.get((sup, "reallocated"), 0)), (conv, k, sup)
                assert row["intended"] + row["retried"] + row["reallocated"] == row["requested"] == flows["by_pair"][f"{sup}>{k}"]["ordered"]            # ledger identity
                ref = ref_blocks[k]["by_supplier"][sup]
                assert (row["requested"], row["accepted"], row["received"], row["rejected"]) == (ref["requested"], ref["accepted"], ref["received"], ref["rejected"])   # invariant bases
            for basis in ("requested", "accepted", "received"):
                assert got[k][basis] == ref_blocks[k][basis], (conv, k, basis)
            assert got[k]["shift"] == ref_blocks[k]["shift"]                                                         # the PC-51 shift is invariant
    ref_totals = m["intent"]["totals"]
    assert sens["conventions"]["reference"]["totals"]["intended"] + sens["conventions"]["reference"]["totals"]["retried"] + sens["conventions"]["reference"]["totals"]["reallocated"] > 0
    assert (m["concentration"]["tiers"]["supplier"]["system"]["intended"] == sens["conventions"]["reference"]["supplier_tier"]["system"]["intended"])          # the reference book IS the production book
    assert ref_totals["intended"] >= sens["conventions"]["reference"]["totals"]["intended"] - 0                       # (all tiers vs supplier tier: the production total includes the other tiers)


def test_the_conventions_agree_where_they_must_and_differ_where_the_attribution_matters():
    m = sim([B.OUTAGE_S1], {"sourcing": "diversified"}).run()["metrics"]["sourcing"]["intent_sensitivity"]["conventions"]
    sys_ = {c: v["supplier_tier"]["system"] for c, v in m.items()}
    for c in ALTERNATIVES:
        for basis in ("requested", "accepted", "received"):
            assert sys_[c][basis] == sys_["reference"][basis]                                                         # invariant by construction
        assert sys_[c]["shift"] == sys_["reference"]["shift"]
    tot = {c: v["totals"] for c, v in m.items()}
    assert tot["reference"]["intended"] == tot["fifo_any"]["intended"] == tot["proportional"]["intended"]            # the same amount is re-covered ...
    assert tot["reference"]["retried"] != tot["fifo_any"]["retried"] or tot["reference"]["reallocated"] != tot["fifo_any"]["reallocated"]      # ... with a different retry / reallocation split


def test_results_are_deterministic_under_every_convention():
    a = sim([B.OUTAGE_S1]).run()["metrics"]["sourcing"]["intent_sensitivity"]
    b = sim([B.OUTAGE_S1]).run()["metrics"]["sourcing"]["intent_sensitivity"]
    assert a == b


@pytest.mark.parametrize("policy", [{}, {"sourcing": "diversified"}])
def test_the_alternative_books_change_no_decision_event_or_outcome(policy):
    plain = sim([B.OUTAGE_S1], policy, conventions=None).run()
    full = sim([B.OUTAGE_S1], policy).run()
    assert full["events"] == plain["events"] and full["timeseries"] == plain["timeseries"] and full["decisions"] == plain["decisions"]
    strip = lambda m: {**m, "sourcing": {k: v for k, v in m["sourcing"].items() if k != "intent_sensitivity"}}
    assert strip(full["metrics"]) == plain["metrics"] and "intent_sensitivity" not in plain["metrics"]["sourcing"]


def test_pending_aware_attribution_follows_the_planner_arithmetic():
    """The default planner is base-stock with smoothing_days = 3: the order is f + gap / 3. Counting u confirmed-unmet units as inbound lowers the gap by u, so the part of the
    order due to the shortfall is u / 3, or the whole order when the counterfactual gap is not positive. Properties of `Buyer._shortfall_part` on a real buyer state."""
    nodes, lanes = net(cap1=15)
    s = AgentSimulation(nodes, lanes, 60, 1, [], {"engine": "agent"})
    m1 = s.agents["M1"]
    day, real = 0, 0.0
    for day in range(60):                                                                # step to a day on which the buyer is actually ordering
        s.step(day)
        real, _ = m1.plan(day + 1, 3.0)
        if day >= 8 and real > 0:
            break
    day += 1
    assert real > 0 and m1.bom == 1.0
    assert m1._shortfall_part(day, 3.0, real, 0) == 0                                    # nothing unmet: nothing attributed
    prev = 0
    for u in (3, 30, 60, 90, 300, 3000):
        got = m1._shortfall_part(day, 3.0, real, u)
        assert prev <= got <= round(real) and (got == round(real) or abs(got - u / 3.0) <= 1.0), (u, real, got)       # u / 3 (rounded) or, once the gap is covered, the whole order
        prev = got
    assert "position" not in m1.__dict__                                                  # the temporarily shadowed position is always removed again
    assert m1.plan(day, 3.0)[0] == real                                                   # and the buyer's own plan is unchanged
