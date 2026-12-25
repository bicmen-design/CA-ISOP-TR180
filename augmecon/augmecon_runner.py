"""Three-objective AUGMECON runner for one portable Türkiye benchmark instance.

Objectives are minimization of cost, carbon and makespan. Cost is the primary
objective in the epsilon grid; carbon and time are epsilon-constrained with
normalized slack augmentation to avoid weakly efficient points.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import sys
import time
from pathlib import Path

import gurobipy as gp
from gurobipy import GRB

import integrated_shopping_v05 as core
from instance_io import load_instance, validate_instance

FIELDS = ["point_id", "kind", "primary", "epsilon_carbon", "epsilon_time", "status",
          "status_code", "solutions", "runtime_s", "mip_gap", "best_bound",
          "cost", "carbon", "time", "packaging_carbon", "transport_carbon",
          "variables", "constraints", "solution_file"]


def status_name(code):
    return {GRB.OPTIMAL: "OPTIMAL", GRB.TIME_LIMIT: "TIME_LIMIT", GRB.INFEASIBLE: "INFEASIBLE",
            GRB.UNBOUNDED: "UNBOUNDED", GRB.INF_OR_UNBD: "INF_OR_UNBD",
            GRB.INTERRUPTED: "INTERRUPTED"}.get(code, str(code))


def scalar_values(v):
    return {"cost": float(v["cost"].getValue()), "carbon": float(v["carbon"].getValue()),
            "time": float(v["T"].X), "packaging_carbon": float(v["packaging_carbon"].getValue()),
            "transport_carbon": float(v["transport_carbon"].getValue())}


def expression_value(expr):
    """Return the incumbent value for either a Var or a linear expression."""
    return float(expr.X) if isinstance(expr, gp.Var) else float(expr.getValue())


def configure(m, args):
    m.Params.OutputFlag = 1 if args.log else 0
    m.Params.TimeLimit = args.seconds
    m.Params.MIPGap = args.mip_gap
    if args.threads > 0:
        m.Params.Threads = args.threads
    if args.seed is not None:
        m.Params.Seed = args.seed


def save_solution(path, d, v, meta):
    payload = {"meta": meta, "purchase": [], "parcels": [], "shipments": []}
    for i in d["I"]:
        for j in d["J"]:
            for r in d["R"][j]:
                qty = round(v["x"][i, j, r].X)
                if qty:
                    payload["purchase"].append({"item": i, "platform": j, "depot": r, "qty": qty})
    for j, r, k in v["JRP"]:
        if v["pack"][j, r, k].X < 0.5:
            continue
        box = next(b for b in d["B"] if v["box"][j, r, k, b].X > 0.5)
        shipment = next(l for l in d["L"] if v["assign"][j, r, k, l].X > 0.5)
        contents = {str(i): round(v["a"][i, j, r, k].X) for i in d["I"] if v["a"][i, j, r, k].X > 0.5}
        payload["parcels"].append({"platform": j, "depot": r, "parcel": k, "box": box,
                                   "shipment": shipment, "contents": contents,
                                   "weight_g": v["parcel_w"][j, r, k].X,
                                   "billable_g": v["billable"][j, r, k].X})
    for j, r, l in v["JRS"]:
        if v["shipment"][j, r, l].X < 0.5:
            continue
        service = next(h for h in d["H"] if v["svc"][j, r, l, h].X > 0.5)
        payload["shipments"].append({"platform": j, "depot": r, "shipment": l, "service": service})
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def solve_lexicographic(d, primary, args, solution_dir):
    m, v = core.build_model(d)
    configure(m, args)
    expr = {"cost": v["cost"], "carbon": v["carbon"], "time": v["T"]}
    m.setObjective(expr[primary], GRB.MINIMIZE)
    m.optimize()
    total_runtime = float(m.Runtime)
    if m.SolCount == 0:
        return {"point_id": f"anchor_{primary}", "kind": "anchor", "primary": primary,
                "epsilon_carbon": None, "epsilon_time": None, "status": status_name(m.Status),
                "status_code": m.Status, "solutions": 0, "runtime_s": total_runtime,
                "mip_gap": None, "best_bound": None, "cost": None, "carbon": None, "time": None,
                "packaging_carbon": None, "transport_carbon": None,
                "variables": m.NumVars, "constraints": m.NumConstrs, "solution_file": ""}
    values = scalar_values(v)
    point_id = f"anchor_{primary}"
    solution_file = solution_dir / f"{point_id}.json"
    save_solution(solution_file, d, v, {"point_id": point_id, "objective": primary, **values})
    return {"point_id": point_id, "kind": "anchor", "primary": primary,
            "epsilon_carbon": None, "epsilon_time": None, "status": status_name(m.Status),
            "status_code": m.Status, "solutions": m.SolCount, "runtime_s": total_runtime,
            "mip_gap": float(m.MIPGap), "best_bound": float(m.ObjBound), **values,
            "variables": m.NumVars, "constraints": m.NumConstrs,
            "solution_file": str(solution_file.name)}


def linspace(lo, hi, count):
    if count <= 1 or abs(hi - lo) <= 1e-12:
        return [lo]
    return [lo + (hi - lo) * i / (count - 1) for i in range(count)]


def select_time_levels(d, lo, hi, requested):
    candidates = sorted({float(v) for v in d["days"].values() if lo - 1e-9 <= v <= hi + 1e-9})
    if not candidates:
        return [lo, hi] if hi > lo else [lo]
    if requested <= 0 or len(candidates) <= requested:
        return candidates
    indexes = sorted({round(i * (len(candidates) - 1) / (requested - 1)) for i in range(requested)})
    return [candidates[i] for i in indexes]


def solve_grid_point(d, eps_carbon, eps_time, ranges, args, solution_dir, index):
    m, v = core.build_model(d)
    configure(m, args)
    slack_c = m.addVar(lb=0.0, name="aug_slack_carbon")
    slack_t = m.addVar(lb=0.0, name="aug_slack_time")
    m.addConstr(v["carbon"] + slack_c == eps_carbon, name="epsilon_carbon")
    m.addConstr(v["T"] + slack_t == eps_time, name="epsilon_time")
    range_c = max(ranges["carbon"], 1e-9)
    range_t = max(ranges["time"], 1e-9)
    augmented = v["cost"] - args.rho * (slack_c / range_c + slack_t / range_t)
    m.setObjective(augmented, GRB.MINIMIZE)
    m.optimize()
    point_id = f"grid_{index:04d}"
    row = {"point_id": point_id, "kind": "grid", "primary": "cost",
           "epsilon_carbon": eps_carbon, "epsilon_time": eps_time,
           "status": status_name(m.Status), "status_code": m.Status,
           "solutions": m.SolCount, "runtime_s": float(m.Runtime),
           "mip_gap": float(m.MIPGap) if m.SolCount else None,
           "best_bound": float(m.ObjBound) if m.SolCount else None,
           "cost": None, "carbon": None, "time": None,
           "packaging_carbon": None, "transport_carbon": None,
           "variables": m.NumVars, "constraints": m.NumConstrs, "solution_file": ""}
    if m.SolCount:
        row.update(scalar_values(v))
        solution_file = solution_dir / f"{point_id}.json"
        save_solution(solution_file, d, v, row)
        row["solution_file"] = solution_file.name
    return row


def write_rows(path, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def append_row(path, row):
    exists = path.exists()
    with path.open("a", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS, extrasaction="ignore")
        if not exists:
            writer.writeheader()
        writer.writerow(row)


def read_existing(path):
    if not path.exists():
        return []
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def nondominated(rows, tol=1e-7):
    feasible = [r for r in rows if r.get("cost") not in (None, "")]
    for r in feasible:
        for key in ("cost", "carbon", "time"):
            r[key] = float(r[key])
    unique = []
    for row in sorted(feasible, key=lambda r: (r["cost"], r["carbon"], r["time"])):
        vector = (row["cost"], row["carbon"], row["time"])
        if any(all(abs(a - b) <= tol for a, b in zip(vector, (u["cost"], u["carbon"], u["time"]))) for u in unique):
            continue
        unique.append(row)
    return [r for r in unique if not any(
        all(s[k] <= r[k] + tol for k in ("cost", "carbon", "time")) and
        any(s[k] < r[k] - tol for k in ("cost", "carbon", "time"))
        for s in unique if s is not r)]


def run(instance, output_root, args):
    instance = Path(instance).resolve()
    d, config = load_instance(instance)
    validate_instance(d)
    configured_budget = config.get("time_budget", {})
    if args.seconds is None:
        args.seconds = float(configured_budget.get("subproblem_seconds", 300))
    if args.instance_seconds is None:
        args.instance_seconds = float(configured_budget.get("instance_seconds", args.seconds * 12))
    started = time.monotonic()

    def apply_remaining_budget():
        remaining = args.instance_seconds - (time.monotonic() - started)
        if remaining <= 0:
            return False
        args.seconds = min(args.subproblem_cap, remaining)
        return True

    args.subproblem_cap = args.seconds
    signature_payload = {"instance": instance.name, "carbon_levels": args.carbon_levels,
                         "time_levels": args.time_levels, "rho": args.rho,
                         "seconds": args.seconds, "instance_seconds": args.instance_seconds,
                         "mip_gap": args.mip_gap}
    signature = hashlib.sha256(json.dumps(signature_payload, sort_keys=True).encode()).hexdigest()[:12]
    run_name = args.run_name or f"aug_c{args.carbon_levels}_t{args.time_levels}_{signature}"
    out = Path(output_root).resolve() / instance.name / run_name
    solution_dir = out / "solutions"
    out.mkdir(parents=True, exist_ok=True)
    run_config_path = out / "run_config.json"
    if run_config_path.exists():
        old = json.loads(run_config_path.read_text(encoding="utf-8"))
        if old.get("signature") != signature:
            raise ValueError("Run directory exists with different settings; choose another --run-name")
    run_config_path.write_text(json.dumps({"signature": signature, **signature_payload,
                                            "instance_config": config}, ensure_ascii=False, indent=2), encoding="utf-8")

    anchors_path = out / "payoff_table.csv"
    if not args.resume:
        write_rows(anchors_path, [])
    anchors = read_existing(anchors_path) if args.resume else []
    completed_anchors = {row.get("primary") for row in anchors}
    for primary in ("cost", "carbon", "time"):
        if primary in completed_anchors:
            continue
        if not apply_remaining_budget():
            break
        row = solve_lexicographic(d, primary, args, solution_dir)
        append_row(anchors_path, row)
        anchors.append(row)
        print(instance.name, row["point_id"], row["status"], row["cost"],
              row["carbon"], row["time"], flush=True)
    if any(r.get("cost") in (None, "") for r in anchors):
        raise RuntimeError("At least one payoff anchor has no feasible solution")
    numeric_anchors = [{**r, **{k: float(r[k]) for k in ("cost", "carbon", "time")}} for r in anchors]
    bounds = {k: (min(r[k] for r in numeric_anchors), max(r[k] for r in numeric_anchors))
              for k in ("cost", "carbon", "time")}
    (out / "objective_bounds.json").write_text(json.dumps(bounds, indent=2), encoding="utf-8")
    if args.anchors_only:
        print(f"Anchors written to {out}")
        return out

    carbon_levels = linspace(bounds["carbon"][0], bounds["carbon"][1], args.carbon_levels)
    time_levels = select_time_levels(d, bounds["time"][0], bounds["time"][1], args.time_levels)
    grid = [(c, t) for t in time_levels for c in carbon_levels]
    checkpoint = out / "augmecon_all.csv"
    existing = read_existing(checkpoint) if args.resume else []
    done = {(round(float(r["epsilon_carbon"]), 9), round(float(r["epsilon_time"]), 9))
            for r in existing if r.get("epsilon_carbon") not in (None, "")}
    next_index = 1 + max([int(r["point_id"].split("_")[-1]) for r in existing if r["point_id"].startswith("grid_")] or [0])
    ranges = {k: bounds[k][1] - bounds[k][0] for k in bounds}
    for eps_c, eps_t in grid:
        key = (round(eps_c, 9), round(eps_t, 9))
        if key in done:
            continue
        if not apply_remaining_budget():
            print(instance.name, "INSTANCE_TIME_LIMIT", flush=True)
            break
        row = solve_grid_point(d, eps_c, eps_t, ranges, args, solution_dir, next_index)
        append_row(checkpoint, row)
        print(instance.name, row["point_id"], row["status"], row["cost"], row["carbon"], row["time"], flush=True)
        next_index += 1

    all_rows = read_existing(checkpoint) + anchors
    frontier = nondominated(all_rows)
    write_rows(out / "pareto_front.csv", frontier)
    summary = {"instance": instance.name, "grid_points": len(grid), "completed_grid_points": len(read_existing(checkpoint)),
               "pareto_points": len(frontier), "bounds": bounds, "output": str(out)}
    (out / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))
    return out


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("instance", help="Problem-set folder containing instance.json")
    parser.add_argument("--output-root", default="results")
    parser.add_argument("--carbon-levels", type=int, default=3)
    parser.add_argument("--time-levels", type=int, default=3)
    parser.add_argument("--seconds", type=float, default=None, help="Per-subproblem limit; defaults to instance metadata")
    parser.add_argument("--instance-seconds", type=float, default=None, help="Whole-instance wall-clock budget")
    parser.add_argument("--mip-gap", type=float, default=0.001)
    parser.add_argument("--rho", type=float, default=1e-4)
    parser.add_argument("--threads", type=int, default=0)
    parser.add_argument("--seed", type=int, default=11)
    parser.add_argument("--fix-abs-tol", type=float, default=1e-6)
    parser.add_argument("--fix-rel-tol", type=float, default=1e-7)
    parser.add_argument("--run-name", default=None)
    parser.add_argument("--anchors-only", action="store_true")
    parser.add_argument("--no-resume", dest="resume", action="store_false")
    parser.add_argument("--log", action="store_true")
    parser.set_defaults(resume=True)
    return parser.parse_args()


if __name__ == "__main__":
    arguments = parse_args()
    run(arguments.instance, arguments.output_root, arguments)
