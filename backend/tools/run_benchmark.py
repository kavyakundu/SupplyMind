"""Run the PC-09 resilience benchmark (docs/BENCHMARK_NETWORK.md). From backend/:  python tools/run_benchmark.py --out ../docs/benchmark_results_v1.0.0.json"""
import argparse
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from supplymind import benchmark_run  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--engines", default="agent,legacy")
ap.add_argument("--trials", type=int, default=30)
ap.add_argument("--only", default="", help="comma-separated experiment ids, e.g. A,B,C")
ap.add_argument("--no-sweep", action="store_true")
ap.add_argument("--out", default="")
a = ap.parse_args()
result = benchmark_run.run(tuple(a.engines.split(",")), a.trials, [x for x in a.only.split(",") if x] or None, not a.no_sweep, log=lambda s: print(s, flush=True))
if a.out:
    pathlib.Path(a.out).write_text(json.dumps(result, indent=1, sort_keys=True), encoding="utf-8")
print(benchmark_run.markdown(result))
