"""Managerial analysis of the best-known fronts (union of every algorithm and seed).

For every instance:
  * best-known front = non-dominated union of all front points of all algorithms in --runs folders
  * cost-carbon trade-off (time projected out): carbon reduction from the cheapest to the greenest plan,
    the extra cost it takes, the average price of carbon (TL per kg CO2e avoided), how much of the
    reduction is available within +1 %, +2 %, +5 % cost, and the cost of reaching 50 %, 90 %, 100 %
    of the reduction (diminishing returns)
  * delivery time: carbon and cost of the best plan with the fastest delivery vs without a time limit
  * decisions (decoded exactly with decode_full + recompute) at five points of the cost-carbon front:
    platforms, depots, parcels, shipments, boxes by type, packaging share of carbon

  python yonetsel.py --runs final_part1/full final_part1/plain final_part1/moeadE final_part1/moeadT \
                     --out yonetsel_part1 --workers 2
"""
import argparse, csv, glob, json, os, sys, statistics as st
from collections import Counter, defaultdict
from multiprocessing import Pool

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
from instance_io import load_instance
import nsga2_tr180 as m
from solution_io import decode_full, recompute

ROOT = os.path.join(_HERE, 'problem_sets_fixed_180')
LEVELS = (0.0, 0.25, 0.5, 0.75, 1.0)


def nd3(pts):
    """Non-dominated filter, minimisation of all three objectives; pts = [(f, src)]."""
    pts = sorted(pts, key=lambda t: t[0])
    out = []
    for f, s in pts:
        if any(g[0] <= f[0] and g[1] <= f[1] and g[2] <= f[2] for g, _ in out):
            continue
        out.append((f, s))
    return out


def nd2(pts):
    """Cost-carbon non-dominated staircase (time ignored), sorted by cost."""
    pts = sorted(pts, key=lambda t: (t[0][0], t[0][1]))
    out, best = [], float('inf')
    for f, s in pts:
        if f[1] < best - 1e-12:
            out.append((f, s)); best = f[1]
    return out


def decisions(P, src):
    d = P.d
    dec = decode_full(P, src)
    cost, carbon, days = recompute(d, dec)
    pk = sum(d['box_carbon'][pc['box']] for pc in dec['parcels'])
    gross = Counter()
    for pc in dec['parcels']:
        for i in pc['items']: gross[pc['platform']] += d['price'][i, pc['platform']]
    fee_paid = sum(1 for j, g in gross.items() if g < d['free'][j])
    fees = sum(d['base_fee'][j] for j, g in gross.items() if g < d['free'][j])
    boxes = Counter(pc['box'] for pc in dec['parcels'])
    return dict(cost=cost, carbon=carbon, days=days,
                platforms=len({pc['platform'] for pc in dec['parcels']}),
                depots=len({(pc['platform'], pc['depot']) for pc in dec['parcels']}),
                parcels=len(dec['parcels']), shipments=len(dec['shipments']),
                pack_share=pk / carbon if carbon else 0.0, platforms_paying_fee=fee_paid, fees_tl=fees,
                oversize=sum(1 for pc in dec['parcels'] if pc['box'] == 'oversize'),
                boxes=';'.join(f'{b}:{boxes[b]}' for b in sorted(boxes)))


def analyse(job):
    name, runs, root = job
    pts = []
    for folder in runs:
        for f in glob.glob(os.path.join(folder, 'fronts', f'{name}_s*.json')):
            for p in json.load(open(f))['points']:
                pts.append((tuple(round(x, 9) for x in p['fitness']), tuple(p['source_assignment'])))
    uniq = {}
    for f, s in pts:
        uniq.setdefault(f, s)
    front = nd3(list(uniq.items()))
    cc = nd2(front)
    k0, c0 = cc[0][0][0], cc[0][0][1]          # cheapest plan (lowest carbon among the cheapest)
    k1, c1 = cc[-1][0][0], cc[-1][0][1]        # greenest plan (cheapest among the greenest)
    red = c0 - c1
    row = dict(problem=name, n=int(name.split('_')[1][1:]), m=int(name.split('_')[2][1:]),
               front_points=len(front), cc_points=len(cc),
               cost_min=k0, carbon_at_cost_min=c0, carbon_min=c1, cost_at_carbon_min=k1,
               carbon_reduction_pct=100 * red / c0, extra_cost_pct=100 * (k1 - k0) / k0,
               price_tl_per_kg=(k1 - k0) / red if red > 1e-12 else float('nan'))
    for x in (0.01, 0.02, 0.05):
        cmin = min(f[1] for f, _ in cc if f[0] <= (1 + x) * k0 + 1e-9)
        row[f'share_within_{int(x * 100)}pct'] = 100 * (c0 - cmin) / red if red > 1e-12 else 100.0
        row[f'carbon_cut_within_{int(x * 100)}pct'] = 100 * (c0 - cmin) / c0
    for lev in (0.5, 0.9, 1.0):
        target = c0 - lev * red
        kk = min(f[0] for f, _ in cc if f[1] <= target + 1e-9)
        row[f'extra_cost_to_{int(lev * 100)}pct'] = 100 * (kk - k0) / k0
    # delivery time
    tmin = min(f[2] for f, _ in front)
    fast = [f for f, _ in front if f[2] <= tmin + 1e-9]
    row.update(days_min=tmin, days_max=max(f[2] for f, _ in front),
               carbon_min_fastest=min(f[1] for f in fast), cost_min_fastest=min(f[0] for f in fast))
    row['carbon_penalty_fastest_pct'] = 100 * (row['carbon_min_fastest'] - c1) / c1
    row['cost_penalty_fastest_pct'] = 100 * (row['cost_min_fastest'] - k0) / k0
    row['days_at_carbon_min'] = cc[-1][0][2]
    row['days_at_cost_min'] = cc[0][0][2]
    # decisions along the cost-carbon front
    d, _ = load_instance(os.path.join(root, name)); P = m.Problem(d)
    dec_rows = []
    for lev in LEVELS:
        target = c0 - lev * red
        f, s = min(((f, s) for f, s in cc if f[1] <= target + 1e-9), key=lambda t: t[0][0])
        try:
            dd = decisions(P, list(s)); dd['match'] = abs(dd['carbon'] - f[1]) < 1e-6 and abs(dd['cost'] - f[0]) < 1e-4
        except Exception as e:  # noqa: BLE001
            dd = dict(error=str(e))
        dd.update(problem=name, level=lev, front_cost=f[0], front_carbon=f[1], front_days=f[2])
        dec_rows.append(dd)
    return row, dec_rows


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--runs', nargs='+', required=True)
    ap.add_argument('--out', required=True)
    ap.add_argument('--workers', type=int, default=1)
    ap.add_argument('--root', default=ROOT, help='instance folder (scenario instances for a scenario run)')
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    names = sorted({os.path.basename(f).rsplit('_s', 1)[0]
                    for f in glob.glob(os.path.join(a.runs[0], 'fronts', '*.json'))},
                   key=lambda n: (int(n.split('_')[1][1:]), n))
    jobs = [(n, a.runs, a.root) for n in names]
    it = map(analyse, jobs) if a.workers <= 1 else Pool(a.workers).imap(analyse, jobs)
    rows, decs = [], []
    for k, (row, dr) in enumerate(it, 1):
        rows.append(row); decs += dr
        print(f"[{k}/{len(jobs)}] {row['problem']}: -{row['carbon_reduction_pct']:.1f}% carbon for "
              f"+{row['extra_cost_pct']:.2f}% cost, {row['price_tl_per_kg']:.0f} TL/kg", flush=True)
    for fn, rr in (('yonetsel_problem.csv', rows), ('yonetsel_kararlar.csv', decs)):
        keys = list(dict.fromkeys(k for r in rr for k in r))
        with open(os.path.join(a.out, fn), 'w', newline='') as f:
            w = csv.DictWriter(f, fieldnames=keys); w.writeheader(); w.writerows(rr)
    print('written', a.out)


if __name__ == '__main__':
    main()
