"""Run the PC-43 multi-supplier benchmark experiments (docs/MULTI_SUPPLIER_BENCHMARK.md). From backend/."""
import argparse
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from supplymind import ms_experiments as X  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--split", choices=["development", "validation"], default="validation")
ap.add_argument("--trials", type=int, default=30)
ap.add_argument("--only", default="")
ap.add_argument("--policies", default="")
ap.add_argument("--no-legacy", action="store_true")
ap.add_argument("--phases", type=int, default=10, help="seeds for the supplementary order-share phases (0 = skip)")
ap.add_argument("--benchmark", choices=["v1.0", "v1.1", "v1.2"], default="v1.0")
ap.add_argument("--out", default="")
a = ap.parse_args()
from supplymind import benchmark_ms, benchmark_ms11, benchmark_ms12  # noqa: E402

bm = {"v1.0": benchmark_ms, "v1.1": benchmark_ms11, "v1.2": benchmark_ms12}[a.benchmark]
res = X.run(a.split, a.trials, [x for x in a.only.split(",") if x] or None, [x for x in a.policies.split(",") if x] or None, not a.no_legacy, a.phases, log=lambda s: print(s, flush=True), bm=bm)
if a.out:
    pathlib.Path(a.out).write_text(json.dumps(res, indent=1, sort_keys=True), encoding="utf-8")
print(X.markdown(res))
