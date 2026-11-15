"""Immutable topology snapshots for simulation runs.

A run must keep the exact network and scenario configuration it was executed with, so later edits to the network can
never change how historical runs are shown, compared or traced. The snapshot is written once, when the run is
created, and nothing in the API mutates it.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from .engine import LaneSpec, NodeSpec
from .orm import Network, Run, Scenario

SNAPSHOT_VERSION = 1


def normalized_nodes(raw: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Stored nodes are sparse (defaults are applied by NodeSpec); snapshots always carry every simulation field.
    Canvas layout (x, y) is not a NodeSpec field and is therefore never part of a snapshot."""
    return [NodeSpec.from_dict(n).to_dict() for n in raw]


def normalized_lanes(raw: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [LaneSpec.from_dict(l).to_dict() for l in raw]


def _canon(v: Any) -> Any:
    """Numbers that are equal must hash equally: 10 and 10.0 are the same capacity (the API stores floats, templates use ints)."""
    if isinstance(v, bool):
        return v
    if isinstance(v, float) and v.is_integer():
        return int(v)
    if isinstance(v, dict):
        return {k: _canon(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_canon(x) for x in v]
    return v


def snapshot_hash(snapshot: dict[str, Any] | None) -> str | None:
    """The topology hash of a stored snapshot, computed from the snapshot's own (immutable) nodes and lanes. Used instead of the
    stored `hash` string so that runs written before numbers were canonicalised stay comparable with newer ones."""
    return topology_hash(snapshot["nodes"], snapshot["lanes"]) if snapshot else None


def topology_hash(nodes: list[dict[str, Any]], lanes: list[dict[str, Any]]) -> str:
    """Fingerprint of everything that can change a simulation's outcome. Display-only data (node names, layout) is
    excluded, so renaming or moving a node does not make runs 'different'."""
    canon = _canon({
        "nodes": sorted(({k: v for k, v in n.items() if k != "name"} for n in nodes), key=lambda n: n["key"]),
        "lanes": sorted(lanes, key=lambda l: (l["source"], l["target"])),
    })
    return hashlib.sha256(json.dumps(canon, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:32]


def _policy_version(policy: dict[str, Any] | None) -> dict[str, Any] | None:
    from .engine.agent_policy import DECISION_POLICY_VERSIONS
    p = policy or {}
    if p.get("engine") != "agent":
        return None
    name = p.get("decision_policy", "shared")
    return {"decision_policy": name, "version": DECISION_POLICY_VERSIONS.get(name), "selection_profile": p.get("selection_profile"), "sourcing": p.get("sourcing")}


def build_snapshot(net: Network, scenario: Scenario, *, reconstructed: bool = False) -> dict[str, Any]:
    nodes, lanes = normalized_nodes(net.nodes), normalized_lanes(net.lanes)
    return {
        "version": SNAPSHOT_VERSION,
        "network_id": net.id,
        "name": net.name,
        "hash": topology_hash(nodes, lanes),
        "nodes": nodes,
        "lanes": lanes,
        "scenario": {"id": scenario.id, "name": scenario.name, "horizon": scenario.horizon, "seed": scenario.seed,
                     "disruptions": scenario.disruptions, "policy": scenario.policy},
        # PC-10: which decision-policy family (and version) the agent engine will apply to this scenario. Absent in snapshots written before PC-10, which
        # means the `shared` policy 1.0.0 they ran with; never recomputed for stored runs.
        "policy_version": _policy_version(scenario.policy),
        # True for runs that existed before snapshots: rebuilt from the network as it was when the migration ran
        "reconstructed": reconstructed,
        "captured_at": datetime.now(timezone.utc).isoformat(),
    }


def backfill_snapshots(db: Session) -> int:
    """Freeze history that predates snapshots. Returns how many runs were updated. Idempotent."""
    rows = db.execute(select(Run.id, Run.scenario_id).where(Run.network_snapshot.is_(None))).all()
    done = 0
    for run_id, scenario_id in rows:
        sc = db.get(Scenario, scenario_id)
        net = db.get(Network, sc.network_id) if sc else None
        if sc is None or net is None:
            continue
        db.execute(update(Run).where(Run.id == run_id).values(network_snapshot=build_snapshot(net, sc, reconstructed=True)))
        done += 1
    db.commit()
    return done
