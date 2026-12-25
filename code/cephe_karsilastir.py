"""Front comparison against AUGMECON points, one or two NSGA-II result folders, all seeds found.

  python cephe_karsilastir.py --final <results_FINAL_180> --pilot <results_APPROX_PILOT_12> \
      --a results_v11 --b results_v12

AUGMECON points: anchors + epsilon grid of results_FINAL_180 and the approximate grid of
results_APPROX_PILOT_12 (every point with a solution file). The delivery time of each AUGMECON point is
recomputed from its purchase plan (fastest service of the used depots; cost and carbon unchanged in TR-180).

Per problem and seed: share of AUGMECON points weakly dominated by the NSGA-II front ("coverage") and the
normalised additive epsilon (max over AUGMECON points of the distance NSGA-II misses it by; 0 = all reached).
Writes cephe_karsilastirma.csv (per problem, mean over seeds) next to the --a folder.
"""
import argparse, csv, glob, json, os, statistics as st, sys

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
from instance_io import load_instance


def read(path):
    return list(csv.DictReader(open(path, encoding='utf-8-sig')))


def fastest_days(d, sol_path):
    p = json.load(open(sol_path))
    depots = {(x['platform'], x['depot']) for x in p['purchase'] if x['qty'] > 0}
    return float(max(min(d['days'][j, r, h] for h in d['H']) for j, r in depots))


def aug_points(name, d, final, pilot):
    pts = set()
    sources = []
    fdir = os.path.join(final, name, 'final180_frozen_v1') if final else None
    if fdir and os.path.isdir(fdir):
        for f in ('payoff_table.csv', 'augmecon_all.csv'):
            sources.append((os.path.join(fdir, f), os.path.join(fdir, 'solutions')))
    pdir = os.path.join(pilot, name) if pilot else None
    if pdir and os.path.isdir(pdir):
        sources.append((os.path.join(pdir, 'grid_results.csv'), os.path.join(pdir, 'solutions')))
    for table, soldir in sources:
        if not os.path.exists(table): continue
        for r in read(table):
            if not r.get('cost') or not r.get('solution_file'): continue
            sp = os.path.join(soldir, os.path.basename(r['solution_file'].replace('\\', '/')))
            if not os.path.exists(sp): continue
            pts.add((float(r['cost']), float(r['carbon']), fastest_days(d, sp)))
    return nd(sorted(pts))


def dominates(a, b, tol=1e-9):
    return all(x <= y + tol * max(1, abs(y)) for x, y in zip(a, b)) and any(x < y - tol * max(1, abs(y)) for x, y in zip(a, b))


def weakly(a, b, tol=1e-7):
    return all(x <= y + tol * max(1, abs(y)) for x, y in zip(a, b))


def nd(P):
    return [p for p in P if not any(dominates(q, p) for q in P)]


def metrics(N, A):
    U = N + A
    lo = [min(p[k] for p in U) for k in range(3)]; hi = [max(p[k] for p in U) for k in range(3)]
    rg = [h - l if h > l else 1.0 for l, h in zip(lo, hi)]
    e = [min(max((n[k] - a[k]) / rg[k] for k in range(3)) for n in N) for a in A]
    return sum(1 for a in A if any(weakly(n, a) for n in N)) / len(A), max(e)


def fronts(folder, name):
    out = {}
    for f in glob.glob(os.path.join(folder, 'fronts', f'{name}_s*.json')):
        seed = f.rsplit('_s', 1)[1][:-5]
        out[seed] = nd(sorted({tuple(p['fitness']) for p in json.load(open(f))['points']}))
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--final', required=True, help='results_FINAL_180 folder')
    ap.add_argument('--pilot', default=None, help='results_APPROX_PILOT_12 folder')
    ap.add_argument('--a', required=True, help='NSGA-II results folder (e.g. v1.1)')
    ap.add_argument('--b', default=None, help='second NSGA-II results folder (e.g. v1.2)')
    ap.add_argument('--root', default=os.path.join(_HERE, 'problem_sets_fixed_180'))
    a = ap.parse_args()
    names = sorted({r['problem'] for r in read(os.path.join(a.a, 'runs.csv'))},
                   key=lambda n: (int(n.split('_')[1][1:]), n))
    rows = []
    for name in names:
        d, _ = load_instance(os.path.join(a.root, name))
        A = aug_points(name, d, a.final, a.pilot)
        if not A:
            print(f'  {name}: no AUGMECON points found, skipped'); continue
        row = dict(problem=name, aug_points=len(A))
        for tag, folder in (('a', a.a), ('b', a.b)):
            if not folder: continue
            F = fronts(folder, name)
            if not F: continue
            m = [metrics(N, A) for N in F.values()]
            row.update({f'seeds_{tag}': len(m), f'coverage_{tag}': st.mean(x for x, _ in m),
                        f'eps_max_{tag}': st.mean(y for _, y in m), f'eps_worst_seed_{tag}': max(y for _, y in m)})
        rows.append(row)
    out = os.path.join(os.path.dirname(os.path.abspath(a.a)), 'cephe_karsilastirma.csv')
    keys = list(dict.fromkeys(k for r in rows for k in r))
    with open(out, 'w', newline='') as f:
        w = csv.DictWriter(f, fieldnames=keys); w.writeheader()
        for r in rows: w.writerow({k: round(v, 6) if isinstance(v, float) else v for k, v in r.items()})
    print(f"{'problem':28} {'AUG':>3} | {'cov a':>6} {'eps a':>7}" + (f" | {'cov b':>6} {'eps b':>7}" if a.b else ''))
    for r in rows:
        line = f"{r['problem'][3:]:28} {r['aug_points']:3} | {100*r.get('coverage_a', 0):5.1f}% {r.get('eps_max_a', 0):7.4f}"
        if a.b and 'coverage_b' in r: line += f" | {100*r['coverage_b']:5.1f}% {r['eps_max_b']:7.4f}"
        print(line)
    ok = [r for r in rows if 'coverage_a' in r]
    print(f"\nmean coverage a {100*st.mean(r['coverage_a'] for r in ok):.2f}%, mean eps a {st.mean(r['eps_max_a'] for r in ok):.4f}")
    okb = [r for r in rows if 'coverage_b' in r and 'coverage_a' in r]
    if okb:
        print(f"mean coverage b {100*st.mean(r['coverage_b'] for r in okb):.2f}%, mean eps b {st.mean(r['eps_max_b'] for r in okb):.4f}"
              f" | b better on {sum(r['eps_max_b'] < r['eps_max_a'] - 1e-6 for r in okb)}, "
              f"worse on {sum(r['eps_max_b'] > r['eps_max_a'] + 1e-6 for r in okb)} problems")
    print(f'written: {out}')


if __name__ == '__main__':
    main()
