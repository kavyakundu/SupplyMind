"""2026-11-16: the agent engine is the default for NEW scenarios; legacy stays selectable and stored scenarios keep their engine.
PC-36: the legacy engine warns about parallel nodes. Evidence for both decisions: docs/LEGACY_ENGINE_INVESTIGATION.md."""
import pytest

from conftest import template_dicts
from supplymind.engine import DEFAULT_ENGINE, LaneSpec, NodeSpec, legacy_engine_warnings
from supplymind.engine.models import LEGACY_PARALLEL_CODE
from supplymind.orm import Scenario
from test_legacy_engine_investigation import dense
from test_run_snapshots import setup_net


def post_scenario(c, nid, **body):
    return c.post("/api/scenarios", json={"network_id": nid, "name": "s", "horizon": 40, "seed": 3, **body})


def run(c, sid):
    r = c.post(f"/api/scenarios/{sid}/run")
    assert r.status_code == 201, r.text
    return r.json()


# ================================= default selection =====================================================
def test_the_default_engine_constant_is_the_agent_engine():
    assert DEFAULT_ENGINE == "agent"


def test_a_new_scenario_without_a_policy_uses_the_agent_engine_and_stores_it_explicitly(env):
    c, _ = env
    n = setup_net(c)
    sc = post_scenario(c, n["id"]).json()
    assert sc["policy"] == {"engine": "agent"} and sc["engine"] == "agent" and sc["warnings"] == []
    r = run(c, sc["id"])
    assert r["metrics"]["engine"] == "agent" and "agents" in r["metrics"]
    assert r["network"]["scenario"]["policy"] == {"engine": "agent"}                    # frozen in the run's snapshot
    assert c.get(f"/api/runs/{r['id']}/decisions").json()["total"] > 0                  # agent runs have a decision trace


def test_a_new_scenario_with_other_policy_keys_but_no_engine_is_an_agent_scenario_and_keeps_its_keys(env):
    c, _ = env
    n = setup_net(c)
    sc = post_scenario(c, n["id"], policy={"smoothing_days": 5, "rerouting": False}).json()
    assert sc["policy"] == {"engine": "agent", "smoothing_days": 5, "rerouting": False} and sc["engine"] == "agent"
    assert run(c, sc["id"])["metrics"]["policy"]["smoothing_days"] == 5


def test_an_explicit_agent_policy_is_unchanged(env):
    c, _ = env
    n = setup_net(c)
    sc = post_scenario(c, n["id"], policy={"engine": "agent", "outage_signalling": "silent"}).json()
    assert sc["policy"] == {"engine": "agent", "outage_signalling": "silent"}


@pytest.mark.parametrize("bad", [None, "quantum", "", "Agent"])
def test_an_invalid_or_null_engine_is_still_rejected(env, bad):
    c, _ = env
    n = setup_net(c)
    r = post_scenario(c, n["id"], policy={"engine": bad})
    assert r.status_code == 422 and "policy.engine" in str(r.json())


# ================================= explicit legacy selection ================================================
def test_explicit_legacy_selection_runs_the_legacy_engine(env):
    c, _ = env
    n = setup_net(c)
    sc = post_scenario(c, n["id"], policy={"engine": "legacy"}).json()
    assert sc["policy"] == {"engine": "legacy"} and sc["engine"] == "legacy"
    m = run(c, sc["id"])["metrics"]
    assert "engine" not in m and "agents" not in m and "information" not in m           # legacy metrics shape
    assert m["accounting"]["supported"] is True and m["conservation"]


def test_explicit_legacy_keeps_its_own_options(env):
    c, _ = env
    n = setup_net(c)
    sc = post_scenario(c, n["id"], policy={"engine": "legacy", "rerouting": False}).json()
    assert sc["policy"] == {"engine": "legacy", "rerouting": False}


def test_legacy_and_default_agent_results_differ_so_the_selection_really_matters(env):
    c, _ = env
    n = setup_net(c)
    dis = [{"type": "supplier_outage", "start": 10, "duration": 15, "target": "S1"}]
    a = run(c, post_scenario(c, n["id"], disruptions=dis).json()["id"])
    b = run(c, post_scenario(c, n["id"], disruptions=dis, policy={"engine": "legacy"}).json()["id"])
    assert a["metrics"]["engine"] == "agent" and "engine" not in b["metrics"] and a["metrics"] != b["metrics"]


# ================================= existing scenarios keep their engine ====================================
def store_old_scenario(Session, nid, policy):
    """A scenario exactly as stored before 2026-11-16: no `engine` key (and possibly no policy at all)."""
    with Session() as db:
        s = Scenario(network_id=nid, name="old", horizon=40, seed=3, disruptions=[], policy=policy)
        db.add(s)
        db.commit()
        return s.id


@pytest.mark.parametrize("policy", [{}, {"rerouting": False}, {"rerouting": True}])
def test_a_scenario_stored_without_an_engine_still_runs_on_the_legacy_engine(env, policy):
    c, Session = env
    n = setup_net(c)
    sid = store_old_scenario(Session, n["id"], policy)
    got = c.get(f"/api/scenarios/{sid}").json()
    assert got["policy"] == policy and got["engine"] == "legacy"                        # stored policy is NOT rewritten
    r = run(c, sid)
    assert "engine" not in r["metrics"] and r["network"]["scenario"]["policy"] == policy
    with Session() as db:
        assert db.get(Scenario, sid).policy == policy                                    # still untouched after running


def test_rerunning_an_old_scenario_gives_the_same_result_as_before_the_default_changed(env):
    """The legacy result for the stored scenario equals an explicit legacy scenario with the same inputs."""
    c, Session = env
    n = setup_net(c)
    old = run(c, store_old_scenario(Session, n["id"], {}))
    explicit = run(c, post_scenario(c, n["id"], policy={"engine": "legacy"}).json()["id"])
    assert old["metrics"] == explicit["metrics"] and old["timeseries"] == explicit["timeseries"]


def test_old_and_new_scenarios_coexist_in_listings(env):
    c, Session = env
    n = setup_net(c)
    store_old_scenario(Session, n["id"], {})
    post_scenario(c, n["id"])
    assert sorted(s["engine"] for s in c.get("/api/scenarios", params={"network_id": n["id"]}).json()) == ["agent", "legacy"]


# ================================= PC-36: the legacy warning ================================================
def specs(nodes_lanes):
    nodes, lanes = nodes_lanes
    return [NodeSpec.from_dict(x) for x in nodes], [LaneSpec.from_dict(x) for x in lanes]


def test_the_template_has_parallel_suppliers_and_nothing_else_to_warn_about():
    w = legacy_engine_warnings(*specs(template_dicts()))
    assert [x["tier"] for x in w] == ["supplier"] and w[0]["nodes"] == ["S1", "S2"] and w[0]["buyers"] == ["M1"]
    assert w[0]["code"] == LEGACY_PARALLEL_CODE


def test_the_warning_explains_the_single_source_capacity_blind_limitation():
    msg = legacy_engine_warnings(*specs(template_dicts()))[0]["message"]
    for phrase in ("S1, S2", "M1", "single best-ranked source", "lowest node key", "ignores its capacity", "agent engine"):
        assert phrase in msg


def test_a_chain_without_parallel_nodes_has_no_warning():
    nodes = [dict(key="S", name="s", type="supplier"), dict(key="M", name="m", type="manufacturer"), dict(key="R", name="r", type="retailer", demand_mean=5)]
    lanes = [dict(source="S", target="M"), dict(source="M", target="R")]
    assert legacy_engine_warnings(*specs((nodes, lanes))) == []


def test_separate_chains_that_never_share_a_buyer_are_not_parallel_sources():
    """Two suppliers, but each feeds its own manufacturer: no buyer chooses between them, so nothing is herded."""
    nodes = [dict(key="S1", name="a", type="supplier"), dict(key="S2", name="b", type="supplier"),
             dict(key="M1", name="m", type="manufacturer"), dict(key="M2", name="n", type="manufacturer"),
             dict(key="R1", name="r", type="retailer", demand_mean=5)]
    lanes = [dict(source="S1", target="M1"), dict(source="S2", target="M2"), dict(source="M1", target="R1"), dict(source="M2", target="R1")]
    w = legacy_engine_warnings(*specs((nodes, lanes)))
    assert [x["tier"] for x in w] == ["manufacturer"]                                     # R1 chooses between M1 and M2 only


def test_the_dense_network_warns_for_every_tier_that_has_parallel_choices_and_truncates_long_lists():
    n, l = dense()
    w = legacy_engine_warnings(n, l)
    assert [x["tier"] for x in w] == ["supplier", "manufacturer", "warehouse", "distributor"]
    assert len(w[0]["nodes"]) == 4 and w[3]["nodes"] == [f"D{i}" for i in range(6)]
    big = legacy_engine_warnings(*dense(n_ret=30, n_dist=12, n_wh=3, n_man=2, n_sup=4))
    assert "and 6 more" in big[3]["message"]                                              # 12 distributors, 6 shown


def test_the_warning_does_not_depend_on_lane_direction_or_order():
    nodes, lanes = template_dicts()
    a = legacy_engine_warnings(*specs((nodes, lanes)))
    b = legacy_engine_warnings(*specs((list(reversed(nodes)), list(reversed(lanes)))))
    assert a == b


def test_network_responses_carry_the_warning_for_the_designer(env):
    c, _ = env
    n = setup_net(c)
    assert [w["tier"] for w in n["legacy_engine_warnings"]] == ["supplier"]
    assert c.get(f"/api/networks/{n['id']}").json()["legacy_engine_warnings"] == n["legacy_engine_warnings"]
    lanes = [l for l in n["lanes"] if l["source"] != "S2"]                                 # drop the backup supplier's lane
    nodes = [x for x in n["nodes"] if x["key"] != "S2"]
    solo = c.post("/api/networks", json={"name": "solo", "nodes": nodes, "lanes": lanes}).json()
    assert solo["legacy_engine_warnings"] == []


def test_selecting_legacy_on_a_parallel_network_warns_but_still_works(env):
    c, _ = env
    n = setup_net(c)
    sc = post_scenario(c, n["id"], policy={"engine": "legacy"})
    assert sc.status_code == 201 and sc.json()["warnings"][0]["tier"] == "supplier"        # warned, not blocked
    r = c.post(f"/api/scenarios/{sc.json()['id']}/run")
    assert r.status_code == 201 and r.json()["warnings"][0]["code"] == LEGACY_PARALLEL_CODE
    assert c.get(f"/api/scenarios/{sc.json()['id']}").json()["warnings"] == sc.json()["warnings"]


def test_the_agent_engine_never_gets_the_legacy_warning(env):
    c, _ = env
    n = setup_net(c)
    sc = post_scenario(c, n["id"], policy={"engine": "agent"}).json()
    r = run(c, sc["id"])
    assert sc["warnings"] == [] and "warnings" not in r


def test_old_scenarios_on_parallel_networks_also_carry_the_warning(env):
    c, Session = env
    n = setup_net(c)
    sid = store_old_scenario(Session, n["id"], {})
    assert c.get(f"/api/scenarios/{sid}").json()["warnings"][0]["tier"] == "supplier"
    assert run(c, sid)["warnings"][0]["tier"] == "supplier"
