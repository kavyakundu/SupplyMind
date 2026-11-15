"""The frontend tests run against fixtures generated from this API. If the API's response SHAPE changes, these
tests fail until `python tests/frontend_fixtures.py` is re-run and the frontend tests are re-checked."""
import json
import math

import pytest

from frontend_fixtures import OUT_DIR, build_fixtures


def shape(x):
    """Structural signature: dict keys, list element shapes (merged), scalar kinds. Values are ignored."""
    if isinstance(x, dict):
        return {"__dict__": {k: shape(v) for k, v in sorted(x.items())}}
    if isinstance(x, list):
        merged = None
        for item in x:
            merged = merge(merged, shape(item))
        return {"__list__": merged}
    if x is None:
        return {"__kinds__": ["null"]}
    if isinstance(x, bool):
        return {"__kinds__": ["bool"]}
    if isinstance(x, (int, float)):
        return {"__kinds__": ["number"]}
    return {"__kinds__": ["string"]}


def merge(a, b):
    if a is None:
        return b
    if b is None:
        return a
    if "__dict__" in a and "__dict__" in b:
        keys = set(a["__dict__"]) | set(b["__dict__"])
        return {"__dict__": {k: merge(a["__dict__"].get(k), b["__dict__"].get(k)) for k in sorted(keys)}}
    if "__list__" in a and "__list__" in b:
        return {"__list__": merge(a["__list__"], b["__list__"])}
    if "__kinds__" in a and "__kinds__" in b:
        return {"__kinds__": sorted(set(a["__kinds__"]) | set(b["__kinds__"]))}
    return a if "__dict__" in a else b


def compatible(a, b, path="$"):
    """Return a list of differences between two shapes (key sets must match; null is a wildcard kind)."""
    if a is None or b is None:
        return []
    if "__dict__" in a and "__dict__" in b:
        ka, kb = set(a["__dict__"]), set(b["__dict__"])
        # keys that only appear in some list items are legitimately optional: only compare keys present on both sides
        out = [f"{path}: key sets differ {sorted(ka ^ kb)}"] if (ka ^ kb) else []
        for k in ka & kb:
            out += compatible(a["__dict__"][k], b["__dict__"][k], f"{path}.{k}")
        return out
    if "__list__" in a and "__list__" in b:
        return compatible(a["__list__"], b["__list__"], path + "[]")
    if "__kinds__" in a and "__kinds__" in b:
        ka, kb = set(a["__kinds__"]), set(b["__kinds__"])
        return [] if (ka & kb or "null" in ka or "null" in kb) else [f"{path}: kinds {sorted(ka)} vs {sorted(kb)}"]
    return [f"{path}: structure differs"]


@pytest.fixture(scope="module")
def fresh():
    return build_fixtures()


def test_fixture_files_exist_for_every_generated_fixture(fresh):
    missing = [k for k in fresh if not (OUT_DIR / f"{k}.json").exists()]
    assert not missing, f"run `python tests/frontend_fixtures.py` (missing {missing})"


def test_committed_fixtures_match_the_current_api_shape(fresh):
    problems = []
    for k, v in fresh.items():
        committed = json.loads((OUT_DIR / f"{k}.json").read_text(encoding="utf-8"))
        problems += [f"{k}{p[1:]}" for p in compatible(shape(committed), shape(v))]
    assert not problems, "API contract drifted from frontend fixtures:\n" + "\n".join(problems[:20])


def test_fixture_generation_is_deterministic(fresh):
    assert build_fixtures() == fresh


def same(a, b, path="$"):
    """Deep equality where floats match to a tight relative tolerance (libm results can differ in the last digit
    between Windows and Linux); everything else, including every string, must match exactly."""
    if isinstance(a, bool) or isinstance(b, bool) or a is None or b is None:
        return [] if a == b else [f"{path}: {a!r} != {b!r}"]
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return [] if math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-9) else [f"{path}: {a!r} != {b!r}"]
    if isinstance(a, dict) and isinstance(b, dict):
        out = [f"{path}: keys differ {sorted(set(a) ^ set(b))}"] if set(a) != set(b) else []
        for k in set(a) & set(b):
            out += same(a[k], b[k], f"{path}.{k}")
        return out
    if isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            return [f"{path}: length {len(a)} != {len(b)}"]
        return [d for i, (x, y) in enumerate(zip(a, b)) for d in same(x, y, f"{path}[{i}]")]
    return [] if a == b else [f"{path}: {str(a)[:60]!r} != {str(b)[:60]!r}"]


def test_committed_fixture_values_are_current_too(fresh):
    """Values (not just shapes) are reproducible, so stale fixtures are detected: regenerate when this fails."""
    for k, v in fresh.items():
        committed = json.loads((OUT_DIR / f"{k}.json").read_text(encoding="utf-8"))
        diffs = same(committed, v)
        assert not diffs, f"fixture {k}.json is stale: run `python tests/frontend_fixtures.py`\n" + "\n".join(diffs[:5])


def test_fixtures_contain_what_the_frontend_tests_rely_on(fresh):
    assert fresh["runs"]["outage"]["metrics"]["engine"] == "agent" and "engine" not in fresh["runs"]["legacy"]["metrics"]
    assert fresh["decisions"]["S1"][0]["kind"] in {"ship", "order_accepted", "went_down", "order_rejected", "recovered", "hiccup"}
    kinds = {d["kind"] for d in fresh["decisions"]["S1"]}
    assert "went_down" in kinds and any(d["kind"] == "detected_outage" for d in fresh["decisions"]["M1"])
    assert "LOGISTICS" in fresh["decisions"] and fresh["compare_horizon_422"]["detail"]["errors"]
    assert fresh["compare_seed_warning"]["warnings"] and not fresh["compare_ok"]["warnings"]
    assert len(fresh["decisions"]["M1"]) > 5
