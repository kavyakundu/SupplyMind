"""Run the PC-10 policy experiments (docs/AGENT_POLICY_METHODOLOGY.md). From backend/:  python tools/run_policy_experiments.py --split validation --out ../docs/policy_experiments_v1.0.0.json"""
import argparse
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from supplymind import policy_experiments as PE  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--split", choices=["development", "validation"], default="validation")
ap.add_argument("--trials", type=int, default=30)
ap.add_argument("--only", default="")
ap.add_argument("--policies", default="")
ap.add_argument("--out", default="")
a = ap.parse_args()
res = PE.run(a.split, a.trials, [x for x in a.only.split(",") if x] or None, [x for x in a.policies.split(",") if x] or None, log=lambda s: print(s, flush=True))
if a.out:
    pathlib.Path(a.out).write_text(json.dumps(res, indent=1, sort_keys=True), encoding="utf-8")
print(PE.markdown(res))
