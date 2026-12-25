"""Run AUGMECON sequentially for selected catalog instances."""
from __future__ import annotations

import argparse
import csv
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def parse_ints(text):
    return {int(x.strip()) for x in text.split(",") if x.strip()}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--sizes", default="5,10,20")
    p.add_argument("--platforms", default="3,5,10")
    p.add_argument("--depots", default="1,2")
    p.add_argument("--seeds", default="11,23,37,53,71")
    p.add_argument("--carbon-levels", type=int, default=3)
    p.add_argument("--time-levels", type=int, default=3)
    p.add_argument("--seconds", type=float, default=None,
                   help="Optional per-subproblem override; catalog limits are used by default")
    p.add_argument("--mip-gap", type=float, default=0.001)
    p.add_argument("--threads", type=int, default=0)
    p.add_argument("--output-root", default="results")
    p.add_argument("--anchors-only", action="store_true")
    p.add_argument("--log", action="store_true")
    args = p.parse_args()
    sizes, platforms = parse_ints(args.sizes), parse_ints(args.platforms)
    depots, seeds = parse_ints(args.depots), parse_ints(args.seeds)
    problem_root = ROOT / "problem_sets_fixed_180"
    with (problem_root / "catalog.csv").open(encoding="utf-8-sig", newline="") as handle:
        catalog = list(csv.DictReader(handle))
    selected = [r for r in catalog if int(r["n_products"]) in sizes
                and int(r["n_platforms"]) in platforms
                and int(r["depots_per_platform"]) in depots
                and int(r["seed"]) in seeds]
    if not selected:
        raise SystemExit("No catalog entries match --sizes and --seeds")
    for row in selected:
        cmd = [sys.executable, str(ROOT / "augmecon_runner.py"),
               str(problem_root / row["instance"]),
               "--output-root", args.output_root,
               "--carbon-levels", str(args.carbon_levels),
               "--time-levels", str(args.time_levels),
               "--mip-gap", str(args.mip_gap),
               "--threads", str(args.threads), "--seed", str(row["seed"])]
        if args.seconds is not None:
            cmd.extend(["--seconds", str(args.seconds)])
        if args.anchors_only:
            cmd.append("--anchors-only")
        if args.log:
            cmd.append("--log")
        print("RUN", row["instance"], flush=True)
        completed = subprocess.run(cmd, cwd=ROOT)
        if completed.returncode != 0:
            print("FAILED", row["instance"], "returncode", completed.returncode, flush=True)


if __name__ == "__main__":
    main()
