import os
os.environ.setdefault("SUPPLYMIND_WORKERS", "0")      # tests drive the job queue themselves (jobs.run_all)
"""Shared helpers for the network-designer backend tests (existing test files keep their own fixtures)."""
import copy
import json
import pathlib

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from supplymind import db as dbmod
from supplymind.engine import TEMPLATES, LaneSpec, NodeSpec
from supplymind.main import app

FROZEN_DOCS = pathlib.Path(__file__).resolve().parents[2] / "docs"      # the committed, digest-pinned result files; read at call time so a test can point it elsewhere


def frozen_json(name, require=()):
    """Load a frozen result file `docs/<name>`. These files are committed evidence (pinned by the digest tests), so this NEVER skips: a missing, empty, malformed or
    incomplete file is an explicit failure with a diagnostic. `require` lists the top-level keys the caller relies on; deeper validation stays in the tests."""
    path = FROZEN_DOCS / name
    where = f"docs/{name}"
    if not path.is_file():
        pytest.fail(f"required frozen artifact missing: {where} (it is pinned by digest tests and must be committed with the repository)", pytrace=False)
    raw = path.read_bytes()
    if not raw.strip():
        pytest.fail(f"required frozen artifact is empty: {where}", pytrace=False)
    try:
        data = json.loads(raw.decode("utf-8"))
    except ValueError as e:                                                                  # JSONDecodeError and UnicodeDecodeError are both ValueErrors
        pytest.fail(f"required frozen artifact is not valid JSON: {where}: {e}", pytrace=False)
    if require:
        if not isinstance(data, dict):
            pytest.fail(f"required frozen artifact is not a JSON object: {where}", pytrace=False)
        missing = [k for k in require if k not in data]
        if missing:
            pytest.fail(f"required frozen artifact lacks required top-level key(s) {missing}: {where}", pytrace=False)
    return data


def template_dicts():
    t = TEMPLATES["four_tier"]()
    return copy.deepcopy(t["nodes"]), copy.deepcopy(t["lanes"])


def specs(mod_nodes=None, mod_lanes=None):
    """Template nodes/lanes as specs after an optional in-place modification of the raw dicts."""
    nodes, lanes = template_dicts()
    if mod_nodes:
        mod_nodes(nodes)
    if mod_lanes:
        mod_lanes(lanes)
    return [NodeSpec.from_dict(n) for n in nodes], [LaneSpec.from_dict(l) for l in lanes]


@pytest.fixture()
def env():
    """(client, Session) on a fresh in-memory database created with the current schema."""
    eng = dbmod.make_engine("sqlite:///:memory:")
    dbmod.Base.metadata.create_all(eng)
    Session = sessionmaker(bind=eng, expire_on_commit=False)

    def override():
        s = Session()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[dbmod.get_db] = override
    yield TestClient(app), Session
    app.dependency_overrides.clear()


def network_body(name="N", mod_nodes=None, mod_lanes=None, **extra):
    nodes, lanes = template_dicts()
    if mod_nodes:
        mod_nodes(nodes)
    if mod_lanes:
        mod_lanes(lanes)
    return {"name": name, "description": "", "nodes": nodes, "lanes": lanes, **extra}
