"""Safeguards for the frozen result artifacts (docs/*.json).

Every test that reads a frozen benchmark / study result must FAIL EXPLICITLY when the file is missing, empty, malformed, not a JSON object or incomplete: these files are
committed, digest-pinned evidence, so a skip (or a vacuous pass) would silently drop the only content, schema, seed and acceptance check of that file. The helper is
`conftest.frozen_json`; this module tests it directly, then drives the 13 real test functions (18 collected items) against a temporary, doctored docs directory.
The only legitimately optional input is a superseded benchmark DRAFT file (none exists): its loop must pass when there is none and must still catch a bad one.
Each test names the defect it is meant to catch."""
import ast
import importlib
import json
import pathlib
import re

import pytest

import conftest
from conftest import frozen_json

TESTS = pathlib.Path(__file__).resolve().parent
REAL_DOCS = conftest.FROZEN_DOCS

# (module, test function, arguments of the call, the artifact it requires): the 13 functions / 18 items that used to skip or pass vacuously
V1, V11, V12 = "ms_benchmark_{}_v1.0.0.json", "ms_benchmark_{}_v1.1.0.json", "ms_benchmark_{}_v1.2.0.json"
CASES = [
    ("test_agent_policy", "test_the_committed_validation_results_belong_to_this_policy_set_and_are_complete", lambda m: (), "policy_experiments_v1.0.0.json"),
    ("test_agent_policy", "test_the_development_results_use_only_development_seeds", lambda m: (), "policy_experiments_development.json"),
    ("test_benchmark", "test_the_committed_results_belong_to_this_exact_definition_and_are_complete", lambda m: (), "benchmark_results_v1.0.0.json"),
    ("test_benchmark", "test_the_results_produced_with_the_previous_resilience_definition_are_kept_as_they_were", lambda m: (), "benchmark_results_v1.0.0.metrics-v2.json"),
    ("test_ms_benchmark", "test_committed_results_belong_to_this_definition_and_are_complete_and_consistent", lambda m: ("development", V1.format("development"), m.M.DEVELOPMENT_SEEDS), V1.format("development")),
    ("test_ms_benchmark", "test_committed_results_belong_to_this_definition_and_are_complete_and_consistent", lambda m: ("validation", V1.format("validation"), m.M.VALIDATION_SEEDS), V1.format("validation")),
    ("test_ms_benchmark", "test_validation_results_were_not_produced_from_development_seeds", lambda m: (), V1.format("validation")),
    ("test_ms_benchmark", "test_superseded_development_drafts_are_kept", lambda m: (), "ms_benchmark_development_draft5-superseded.json"),
    ("test_ms_benchmark_v11", "test_committed_results_belong_to_this_definition_and_are_complete_and_consistent", lambda m: ("development", V11.format("development"), m.M.DEVELOPMENT_SEEDS), V11.format("development")),
    ("test_ms_benchmark_v11", "test_committed_results_belong_to_this_definition_and_are_complete_and_consistent", lambda m: ("validation", V11.format("validation"), m.M.VALIDATION_SEEDS), V11.format("validation")),
    ("test_ms_benchmark_v11", "test_validation_results_were_not_produced_from_development_seeds_and_drafts_are_kept", lambda m: (), V11.format("validation")),
    ("test_ms_benchmark_v12", "test_committed_results_belong_to_this_definition_and_are_complete_and_consistent", lambda m: m.RESULTS[0], V12.format("development")),
    ("test_ms_benchmark_v12", "test_committed_results_belong_to_this_definition_and_are_complete_and_consistent", lambda m: m.RESULTS[1], V12.format("validation")),
    ("test_ms_benchmark_v12", "test_there_is_no_fill_rate_ceiling_in_the_disrupted_experiments", lambda m: m.RESULTS[0], V12.format("development")),
    ("test_ms_benchmark_v12", "test_there_is_no_fill_rate_ceiling_in_the_disrupted_experiments", lambda m: m.RESULTS[1], V12.format("validation")),
    ("test_ms_benchmark_v12", "test_no_policy_is_universally_superior", lambda m: m.RESULTS[0], V12.format("development")),
    ("test_ms_benchmark_v12", "test_no_policy_is_universally_superior", lambda m: m.RESULTS[1], V12.format("validation")),
    ("test_ms_benchmark_v12", "test_validation_results_were_not_produced_from_development_seeds_and_drafts_are_kept", lambda m: (), V12.format("validation")),
]
IDS = [f"{c[0]}::{c[1]}[{c[3]}]" for c in CASES]
GUARDED_FILES = ["test_agent_policy.py", "test_benchmark.py", "test_ms_benchmark.py", "test_ms_benchmark_v11.py", "test_ms_benchmark_v12.py"]


def call(case):
    mod = importlib.import_module(case[0])
    return getattr(mod, case[1])(*case[2](mod))


def point_at(monkeypatch, directory):
    monkeypatch.setattr(conftest, "FROZEN_DOCS", directory)


def doctor(case, directory, monkeypatch):
    """Swap the docs directory everywhere the real test could look: the helper's and the test module's own `DOCS` (so a re-introduced `if (DOCS / ...).exists():` cannot see the real file)."""
    point_at(monkeypatch, directory)
    mod = importlib.import_module(case[0])
    if hasattr(mod, "DOCS"):
        monkeypatch.setattr(mod, "DOCS", directory)


# ------------------------------------------------------------------------------------------------ the helper itself
def test_the_helper_returns_exactly_what_a_plain_parse_returns(tmp_path, monkeypatch):
    """Catches a helper that alters the data or rejects a valid file: a valid object with and without required keys comes back equal to json.loads."""
    point_at(monkeypatch, tmp_path)
    (tmp_path / "ok.json").write_bytes(b'{"split": "development", "seeds": [1, 2], "x": {"y": 3}}\r\n')       # CRLF is fine (frozen files are CRLF on Windows)
    want = {"split": "development", "seeds": [1, 2], "x": {"y": 3}}
    assert frozen_json("ok.json") == want and frozen_json("ok.json", require=("split", "seeds")) == want


@pytest.mark.parametrize("content,pattern", [
    (None, r"required frozen artifact missing: docs/bad\.json"),
    (b"", r"required frozen artifact is empty: docs/bad\.json"),
    (b"  \r\n\t ", r"required frozen artifact is empty: docs/bad\.json"),
    (b'{"split": "dev', r"required frozen artifact is not valid JSON: docs/bad\.json: .*line 1"),
    (b'\xff\xfe\x00{', r"required frozen artifact is not valid JSON: docs/bad\.json"),
    (b"[1, 2]", r"required frozen artifact is not a JSON object: docs/bad\.json"),
    (b"{}", r"required frozen artifact lacks required top-level key\(s\) \['split', 'seeds'\]: docs/bad\.json"),
    (b'{"split": 1}', r"required frozen artifact lacks required top-level key\(s\) \['seeds'\]: docs/bad\.json"),
], ids=["missing", "empty", "blank", "truncated-json", "invalid-utf8", "not-an-object", "all-keys-missing", "one-key-missing"])
def test_the_helper_fails_explicitly_with_a_useful_diagnostic(tmp_path, monkeypatch, content, pattern):
    """Catches a skip, a bare KeyError / FileNotFoundError, or a diagnostic that does not name the file and the problem."""
    point_at(monkeypatch, tmp_path)
    if content is not None:
        (tmp_path / "bad.json").write_bytes(content)
    with pytest.raises(pytest.fail.Exception, match=pattern):
        frozen_json("bad.json", require=("split", "seeds"))


def test_the_helper_reads_the_directory_at_call_time(tmp_path, monkeypatch):
    """Catches a directory bound at import (which would make every doctored-directory test below meaningless): after pointing elsewhere a file that exists in the real docs is missing."""
    assert conftest.FROZEN_DOCS == pathlib.Path(__file__).resolve().parents[2] / "docs" and (REAL_DOCS / "benchmark_results_v1.0.0.json").is_file()
    point_at(monkeypatch, tmp_path)
    with pytest.raises(pytest.fail.Exception, match="required frozen artifact missing: docs/benchmark_results_v1.0.0.json"):
        frozen_json("benchmark_results_v1.0.0.json")
    monkeypatch.undo()
    assert isinstance(frozen_json("benchmark_results_v1.0.0.json", require=("benchmark", "engines")), dict)


@pytest.mark.parametrize("name", sorted({c[3] for c in CASES}))
def test_every_real_artifact_loads_and_equals_a_plain_parse(name):
    """The valid case: the committed artifacts come back through the helper exactly as a plain json.loads of their bytes returns them."""
    assert frozen_json(name) == json.loads((REAL_DOCS / name).read_bytes().decode("utf-8"))


# ------------------------------------------------------------------------------------------------ the 18 real items against doctored directories
def test_the_matrix_covers_the_thirteen_functions_and_eighteen_items_and_every_function_exists():
    """Catches the matrix silently shrinking (or a renamed test escaping it): 13 distinct functions, 18 items, 11 artifacts, every function importable."""
    assert len(CASES) == 18 and len({(c[0], c[1]) for c in CASES}) == 13 and len({c[3] for c in CASES}) == 11
    for mod, fn, _, _ in CASES:
        assert callable(getattr(importlib.import_module(mod), fn)), (mod, fn)


@pytest.mark.parametrize("case", CASES, ids=IDS)
def test_a_missing_mandatory_artifact_is_an_explicit_failure(case, tmp_path, monkeypatch):
    """Catches the old behaviour (skip, or a vacuous pass): with an empty docs directory the real test function must fail and name the missing file."""
    doctor(case, tmp_path, monkeypatch)
    with pytest.raises(pytest.fail.Exception, match=re.escape(f"required frozen artifact missing: docs/{case[3]}")):
        call(case)


@pytest.mark.parametrize("kind,content,pattern", [
    ("empty", b"", "is empty"),
    ("truncated", b'{"split": "development", "seeds": [', "is not valid JSON"),
    ("not-an-object", b"[]", "is not a JSON object"),
    ("incomplete", b"{}", r"lacks required top-level key\(s\)"),
])
@pytest.mark.parametrize("case", CASES, ids=IDS)
def test_an_empty_malformed_or_incomplete_artifact_is_an_explicit_failure(case, kind, content, pattern, tmp_path, monkeypatch):
    """Catches a bare KeyError / JSONDecodeError traceback or a pass: each damaged form must fail with a diagnostic that names the file."""
    doctor(case, tmp_path, monkeypatch)
    (tmp_path / case[3]).write_bytes(content)
    with pytest.raises(pytest.fail.Exception) as e:
        call(case)
    assert f"docs/{case[3]}" in str(e.value) and re.search(pattern, str(e.value)), (kind, str(e.value))


# ------------------------------------------------------------------------------------------------ the one legitimately optional input: superseded drafts
DRAFT_CASES = [("test_ms_benchmark_v11", "ms_benchmark_validation_v1.1.0.json", "ms_benchmark_development_v1.1.0-draft1.json"),
               ("test_ms_benchmark_v12", "ms_benchmark_validation_v1.2.0.json", "ms_benchmark_development_v1.2.0-draft1.json")]
DRAFT_TEST = "test_validation_results_were_not_produced_from_development_seeds_and_drafts_are_kept"


def draft_env(mod, validation, tmp_path, monkeypatch, seeds=(999_999,)):
    m = importlib.import_module(mod)
    point_at(monkeypatch, tmp_path)
    monkeypatch.setattr(m, "DOCS", tmp_path)                        # the optional-draft loop globs this directory
    (tmp_path / validation).write_text(json.dumps({"seeds": list(seeds)}), encoding="utf-8")
    return m


@pytest.mark.parametrize("mod,validation,draft", DRAFT_CASES)
def test_with_no_draft_the_optional_loop_passes_and_a_good_draft_passes(mod, validation, draft, tmp_path, monkeypatch):
    """Legitimate optional behaviour preserved: no draft file is required (none exists today), and a draft with a DIFFERENT definition hash is accepted."""
    m = draft_env(mod, validation, tmp_path, monkeypatch)
    getattr(m, DRAFT_TEST)()
    (tmp_path / draft).write_text(json.dumps({"benchmark": {"definition_hash": "0000000000000000"}}), encoding="utf-8")
    getattr(m, DRAFT_TEST)()


@pytest.mark.parametrize("mod,validation,draft", DRAFT_CASES)
def test_a_draft_that_carries_the_current_definition_hash_is_still_caught(mod, validation, draft, tmp_path, monkeypatch):
    """The optional loop is not decoration: a 'superseded' draft with the CURRENT hash is a real defect and must fail the assertion."""
    m = draft_env(mod, validation, tmp_path, monkeypatch)
    (tmp_path / draft).write_text(json.dumps({"benchmark": {"definition_hash": m.M.definition_hash()}}), encoding="utf-8")
    with pytest.raises(AssertionError):
        getattr(m, DRAFT_TEST)()


@pytest.mark.parametrize("mod,validation,draft", DRAFT_CASES)
def test_a_malformed_draft_fails_explicitly_and_overlapping_validation_seeds_are_still_caught(mod, validation, draft, tmp_path, monkeypatch):
    """A draft that exists but is not valid JSON is an explicit failure (not silently ignored); and the retained seed-separation assertion still fires when the validation file
    reuses a development seed."""
    m = draft_env(mod, validation, tmp_path, monkeypatch)
    (tmp_path / draft).write_bytes(b'{"benchmark": ')
    with pytest.raises(pytest.fail.Exception, match="is not valid JSON"):
        getattr(m, DRAFT_TEST)()
    (tmp_path / draft).unlink()
    (tmp_path / validation).write_text(json.dumps({"seeds": [m.M.DEVELOPMENT_SEEDS[0]]}), encoding="utf-8")
    with pytest.raises(AssertionError):
        getattr(m, DRAFT_TEST)()


# ------------------------------------------------------------------------------------------------ no skip may creep back in
@pytest.mark.parametrize("filename", GUARDED_FILES)
def test_the_frozen_artifact_test_files_contain_no_skip_construct(filename):
    """Regression guard: none of the five files may call pytest.skip / importorskip / xfail or use skip / skipif / xfail marks again; a missing frozen file must never turn a test into
    a skip."""
    tree = ast.parse((TESTS / filename).read_text(encoding="utf-8"))
    banned = {"pytest.skip", "pytest.importorskip", "pytest.xfail", "pytest.mark.skip", "pytest.mark.skipif", "pytest.mark.xfail"}
    offenders = sorted({(n.lineno, ast.unparse(n.func if isinstance(n, ast.Call) else n)) for n in ast.walk(tree)
                        if (isinstance(n, ast.Call) and ast.unparse(n.func) in banned) or (isinstance(n, ast.Attribute) and ast.unparse(n) in banned)})
    assert not offenders, f"{filename}: {offenders}"
