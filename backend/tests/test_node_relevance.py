"""Proves node_relevance.RELEVANT against both engines, so the designer never shows a field that does nothing
(and never hides one that does)."""
import json

import pytest

from conftest import network_body
from node_relevance import COMMON, RELEVANT, TUNABLE
from supplymind.schemas import NodeIn

ENGINES = {"legacy": {"engine": "legacy"}, "agent": {"engine": "agent", "learning": "advertised"}}    # advertised: makes catalogue claims matter
SCENARIOS = [                                                  # a field "matters" if it changes the outcome of ANY of these
    [{"type": "supplier_outage", "start": 5, "duration": 40, "target": t} for t in ("S1", "S2")],     # severe: forces stock-outs
    [{"type": "supplier_outage", "start": 10, "duration": 15, "target": "S1"}],                       # mild
    [],                                                                                               # calm
]


def perturbed(field, v, node):
    if field == "reliability":
        return 0.6 if v > 0.6 else 1.0
    if field == "advertised_reliability":
        return 0.5
    if field == "service_level_z":
        return 0.3
    if field == "storage_capacity":
        return max(node["initial_inventory"], 1) if v else 100000
    if field == "reorder_point":
        return 0 if v else 50                       # "never reorder" is the most visible change; irrelevant types get a value instead
    if isinstance(v, int):
        return 50 if v == 0 else max(1, v // 3)
    return 5.0 if v == 0 else v * 3


def outcome(c, mod, engine):
    made = c.post("/api/networks", json=network_body("n", mod_nodes=mod))
    assert made.status_code == 201, made.text
    nid = made.json()["id"]
    out = []
    for dis in SCENARIOS:
        sc = c.post("/api/scenarios", json={"network_id": nid, "name": "s", "horizon": 60, "seed": 4,
                                            "disruptions": dis, "policy": ENGINES[engine]})
        assert sc.status_code == 201, sc.text
        r = c.post(f"/api/scenarios/{sc.json()['id']}/run").json()
        out.append({"m": r["metrics"], "t": r["timeseries"]})
    return json.dumps(out, sort_keys=True)


def change(ntype, field):
    def mod(nodes):
        for n in nodes:
            if n["type"] == ntype:
                v = n.get(field, NodeIn.model_fields[field].default)
                n[field] = perturbed(field, v, {"initial_inventory": n.get("initial_inventory", 0), "order_up_to": n.get("order_up_to", 0)})
                n["order_up_to"] = max(n.get("order_up_to", 0), n.get("reorder_point", 0))
    return mod


CASES = [(t, f) for t in RELEVANT for f in TUNABLE]


@pytest.mark.parametrize("ntype,field", CASES, ids=[f"{t}.{f}" for t, f in CASES])
def test_field_relevance_matches_engine_behaviour(env, ntype, field):
    c, _ = env
    base = {e: outcome(c, None, e) for e in ENGINES}
    changed = {e: outcome(c, change(ntype, field), e) != base[e] for e in ENGINES}
    scope = RELEVANT[ntype].get(field)
    if scope is None:
        assert not any(changed.values()), f"{ntype}.{field} is listed as irrelevant but changes {changed}"
    elif scope == "both":
        assert all(changed.values()), f"{ntype}.{field} is listed for both engines but changes {changed}"
    elif scope == "agent":
        assert changed["agent"] and not changed["legacy"], f"{ntype}.{field} is listed as agent-only but changes {changed}"
    else:
        assert changed["legacy"] and not changed["agent"], f"{ntype}.{field} is listed as legacy-only but changes {changed}"


def test_table_covers_every_node_field_exactly():
    fields = set(NodeIn.model_fields)
    assert fields == set(COMMON) | set(TUNABLE)
    for t, rel in RELEVANT.items():
        assert set(rel) <= set(TUNABLE), t
