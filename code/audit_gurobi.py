"""Independent Gurobi audit of exported NSGA-II solutions (needs gurobipy + licence).

Fixes every decision of the original MIP (integrated_shopping_v05.build_model) to the exported solution
(contents of each parcel, box type, parcel->shipment, shipment service), lets the auxiliary variables follow,
and compares the MIP objective values with the exported (cost, carbon, days).

  python audit_gurobi.py results/solutions/tr_n40_m10_r1_k10_l5_s53_s1001.json
  python audit_gurobi.py results/solutions/*.json --csv results/audit.csv
  python audit_gurobi.py --better-than-augmecon        # only runs whose carbon beats the AUGMECON reference
  python audit_gurobi.py --better-than-augmecon --certify 900 --csv denetim.csv

PASS = the solution is feasible for the original model and its objective values match.
This certifies the solution, not optimality.

--certify S: for the best audited solution of every instance, Gurobi then minimises carbon on the free model for
S seconds, warm-started from that solution, and reports its incumbent and its best bound. The bound, together with
the aggregated-capacity lower bound in the reference file, shows how far the solution can be from the optimum.
"""
import argparse, csv, glob, json, os, sys
from collections import Counter

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
from instance_io import load_instance


def audit(path, root, seconds=60.0):
    import gurobipy as gp
    from gurobipy import GRB
    from integrated_shopping_v05 import build_model
    payload = json.load(open(path))
    dec = payload['decoded']
    if not dec.get('feasible'):
        return dict(audit='FAIL', reason='exported solution infeasible')
    d, _ = load_instance(os.path.join(root, payload['instance']))
    m, v = build_model(d)
    a_val = Counter(); box_val = {}; asg_val = {}; svc_val = {}
    for pc in dec['parcels']:
        j, r, k = pc['platform'], pc['depot'], pc['parcel']
        box_val[j, r, k] = pc['box']; asg_val[j, r, k] = pc['shipment']
        for i in pc['items']: a_val[i, j, r, k] += 1
    for s in dec['shipments']:
        svc_val[s['platform'], s['depot'], s['shipment']] = s['service']
    for key, var in v['a'].items(): var.LB = var.UB = a_val[key]
    for (j, r, k, b), var in v['box'].items(): var.LB = var.UB = int(box_val.get((j, r, k)) == b)
    for (j, r, k, l), var in v['assign'].items(): var.LB = var.UB = int(asg_val.get((j, r, k)) == l)
    for (j, r, l, h), var in v['svc'].items(): var.LB = var.UB = int(svc_val.get((j, r, l)) == h)
    m.Params.OutputFlag = 0; m.Params.TimeLimit = seconds; m.Params.MIPGap = 1e-5
    m.setObjective(v['T'], GRB.MINIMIZE)
    m.optimize()
    if m.Status == GRB.TIME_LIMIT:
        return dict(audit='INCONCLUSIVE', reason='time limit')
    if m.Status != GRB.OPTIMAL or m.SolCount < 1:
        return dict(audit='FAIL', reason=f'fixed solution infeasible in the MIP (status {m.Status})')
    exact = (float(v['cost'].getValue()), float(v['carbon'].getValue()), float(v['T'].X))
    claim = tuple(float(x) for x in payload['fitness'])
    diff = [abs(x - y) for x, y in zip(exact, claim)]
    ok = diff[0] < 1e-4 and diff[1] < 1e-5 and diff[2] < 1e-5
    return dict(audit='PASS' if ok else 'FAIL', mip_cost=exact[0], mip_carbon=exact[1], mip_days=exact[2],
                nsga_cost=claim[0], nsga_carbon=claim[1], nsga_days=claim[2],
                reason='' if ok else f'objective mismatch {diff}')


def certify(path, root, seconds=900.0, threads=0):
    """Minimise carbon on the free MIP, warm-started from the exported solution."""
    import gurobipy as gp
    from gurobipy import GRB
    from integrated_shopping_v05 import build_model
    payload = json.load(open(path))
    dec = payload['decoded']
    d, _ = load_instance(os.path.join(root, payload['instance']))
    m, v = build_model(d)
    m.update()
    a_val = Counter(); box_val = {}; asg_val = {}; svc_val = {}
    for pc in dec['parcels']:
        j, r, k = pc['platform'], pc['depot'], pc['parcel']
        box_val[j, r, k] = pc['box']; asg_val[j, r, k] = pc['shipment']
        for i in pc['items']: a_val[i, j, r, k] += 1
    for s in dec['shipments']:
        svc_val[s['platform'], s['depot'], s['shipment']] = s['service']
    fixed = []
    for key, var in v['a'].items(): fixed.append((var, var.LB, var.UB)); var.LB = var.UB = a_val[key]
    for (j, r, k, b), var in v['box'].items(): fixed.append((var, var.LB, var.UB)); var.LB = var.UB = int(box_val.get((j, r, k)) == b)
    for (j, r, k, l), var in v['assign'].items(): fixed.append((var, var.LB, var.UB)); var.LB = var.UB = int(asg_val.get((j, r, k)) == l)
    for (j, r, l, h), var in v['svc'].items(): fixed.append((var, var.LB, var.UB)); var.LB = var.UB = int(svc_val.get((j, r, l)) == h)
    m.Params.OutputFlag = 0; m.Params.TimeLimit = 120; m.Params.MIPGap = 1e-6
    m.setObjective(v['carbon'], GRB.MINIMIZE)
    m.optimize()
    if m.SolCount < 1:
        return dict(cert='FAIL', cert_reason=f'warm start not feasible (status {m.Status})')
    start = [(x, x.X) for x in m.getVars()]
    for var, lb, ub in fixed: var.LB, var.UB = lb, ub
    for x, val in start: x.Start = val
    m.Params.TimeLimit = seconds; m.Params.Threads = threads; m.Params.OutputFlag = 1
    m.Params.LogFile = os.path.splitext(path)[0] + '_certify.log'; m.Params.LogToConsole = 0
    m.optimize()
    ours = float(payload['fitness'][1])
    inc = float(m.ObjVal) if m.SolCount else float('nan')
    bound = float(m.ObjBound)
    return dict(cert='OPTIMAL' if m.Status == GRB.OPTIMAL else ('TIME_LIMIT' if m.Status == GRB.TIME_LIMIT else f'status {m.Status}'),
                cert_seconds=round(m.Runtime, 1), nsga_carbon=ours, gurobi_incumbent=inc, gurobi_bound=bound,
                gurobi_improved=inc < ours - 1e-7,
                gap_to_gurobi_bound_pct=100 * (ours - bound) / ours if ours else float('nan'))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('files', nargs='*')
    ap.add_argument('--better-than-augmecon', action='store_true')
    ap.add_argument('--out', default=os.path.join(_HERE, 'results'))
    ap.add_argument('--root', default=os.path.join(_HERE, 'problem_sets_fixed_180'))
    ap.add_argument('--ref', default=os.path.join(_HERE, 'referans', 'augmecon_karbon_referans_n40_n50.csv'))
    ap.add_argument('--seconds', type=float, default=60.0)
    ap.add_argument('--csv', default=None)
    ap.add_argument('--certify', type=float, default=0, metavar='S',
                    help='after the audit, minimise carbon for S seconds from the best solution of each instance')
    ap.add_argument('--threads', type=int, default=0)
    a = ap.parse_args()
    try:
        import gurobipy  # noqa: F401
    except ImportError:
        sys.exit('gurobipy is not installed in this environment: run the audit where Gurobi is licensed.')
    files = [f for pat in a.files for f in glob.glob(pat)]
    if a.better_than_augmecon:
        ref = {r['problem']: float(r['augmecon_karbon']) for r in csv.DictReader(open(a.ref, encoding='utf-8-sig'))}
        for f in sorted(glob.glob(os.path.join(a.out, 'solutions', '*.json'))):
            p = json.load(open(f))
            if p['instance'] in ref and p['fitness'][1] < ref[p['instance']] - 1e-9: files.append(f)
    if not files:
        ap.error('no solution files')
    rows = []
    for f in files:
        r = dict(file=os.path.basename(f)); r.update(audit(f, a.root, a.seconds)); rows.append(r)
        print(f"{r['audit']:12} {r['file']}  {r.get('reason', '')}", flush=True)
    if a.certify > 0:
        ref = {}
        if os.path.exists(a.ref):
            ref = {r['problem']: r for r in csv.DictReader(open(a.ref, encoding='utf-8-sig'))}
        best = {}
        for f, r in zip(files, rows):
            if r['audit'] != 'PASS': continue
            inst = json.load(open(f))['instance']
            if inst not in best or r['nsga_carbon'] < best[inst][1]['nsga_carbon']: best[inst] = (f, r)
        print(f'\ncertifying the best solution of {len(best)} instance(s), {a.certify:.0f} s each', flush=True)
        for inst, (f, r) in sorted(best.items()):
            c = certify(f, a.root, a.certify, a.threads)
            r.update(c); r['best_of_instance'] = True
            if inst in ref:
                r['augmecon_carbon'] = float(ref[inst]['augmecon_karbon'])
                r['aggregated_lower_bound'] = float(ref[inst]['alt_sinir'])
                r['gap_to_aggregated_bound_pct'] = 100 * (r['nsga_carbon'] - r['aggregated_lower_bound']) / r['nsga_carbon']
            print(f"{c['cert']:12} {inst}: ours {c.get('nsga_carbon', float('nan')):.6f}  "
                  f"gurobi {c.get('gurobi_incumbent', float('nan')):.6f}  bound {c.get('gurobi_bound', float('nan')):.6f}"
                  + (f"  agg. bound {r['aggregated_lower_bound']:.6f}" if 'aggregated_lower_bound' in r else ''), flush=True)
    if a.csv:
        keys = list(dict.fromkeys(k for r in rows for k in r))
        with open(a.csv, 'w', newline='') as fh:
            w = csv.DictWriter(fh, fieldnames=keys); w.writeheader(); w.writerows(rows)


if __name__ == '__main__':
    main()
