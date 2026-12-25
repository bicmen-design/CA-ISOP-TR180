"""Compare several algorithm result folders against AUGMECON points (all seeds), with paired tests.

  python karsilastir_algoritmalar.py --final <results_FINAL_180> --pilot <results_APPROX_PILOT_12> \
      --runs plain=deney/plain moead=deney/moead full=deney/full --out algoritma_karsilastirma.csv

Per algorithm and problem: mean over seeds of coverage (share of AUGMECON points weakly dominated) and of
the additive epsilon indicator; runtime and evaluations. Summary per basket size; paired Wilcoxon
signed-rank tests over problems (on the per-problem mean epsilon) with the matched-pairs rank-biserial
correlation as effect size.
"""
import argparse, csv, glob, json, os, statistics as st, sys

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
from instance_io import load_instance
from cephe_karsilastir import aug_points, metrics, nd, read


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--final', required=True); ap.add_argument('--pilot', default=None)
    ap.add_argument('--runs', nargs='+', required=True, help='label=folder ...')
    ap.add_argument('--root', default=os.path.join(_HERE, 'problem_sets_fixed_180'))
    ap.add_argument('--out', default='algoritma_karsilastirma.csv')
    a = ap.parse_args()
    runs = dict(x.split('=', 1) for x in a.runs); labels = list(runs)
    names = sorted(set.intersection(*[{r['problem'] for r in read(os.path.join(f, 'runs.csv'))} for f in runs.values()]),
                   key=lambda n: (int(n.split('_')[1][1:]), n))
    meta = {lab: {(r['problem'], r['seed']): r for r in read(os.path.join(f, 'runs.csv'))} for lab, f in runs.items()}
    rows = []
    for name in names:
        d, _ = load_instance(os.path.join(a.root, name))
        A = aug_points(name, d, a.final, a.pilot)
        if not A: continue
        row = dict(problem=name, size=int(name.split('_')[1][1:]), aug_points=len(A))
        for lab, folder in runs.items():
            cov, eps, rt, ev = [], [], [], []
            for f in sorted(glob.glob(os.path.join(folder, 'fronts', f'{name}_s*.json'))):
                seed = f.rsplit('_s', 1)[1][:-5]
                N = nd(sorted({tuple(p['fitness']) for p in json.load(open(f))['points']}))
                c, e = metrics(N, A); cov.append(c); eps.append(e)
                m = meta[lab].get((name, seed))
                if m: rt.append(float(m['runtime_s'])); ev.append(int(m['evals']))
            row.update({f'cov_{lab}': st.mean(cov), f'eps_{lab}': st.mean(eps), f'time_{lab}': st.mean(rt),
                        f'evals_{lab}': st.mean(ev), f'seeds_{lab}': len(cov)})
        rows.append(row)
    keys = list(dict.fromkeys(k for r in rows for k in r))
    with open(a.out, 'w', newline='') as f:
        w = csv.DictWriter(f, fieldnames=keys); w.writeheader()
        for r in rows: w.writerow({k: round(v, 6) if isinstance(v, float) else v for k, v in r.items()})
    print(f"{'size':>4} {'n':>3} | " + ' | '.join(f'{lab:>22}' for lab in labels))
    print(f"{'':>4} {'':>3} | " + ' | '.join(f"{'cov%':>6} {'eps':>7} {'time s':>7}" for _ in labels))
    for sz in sorted({r['size'] for r in rows}) + ['all']:
        g = rows if sz == 'all' else [r for r in rows if r['size'] == sz]
        print(f"{sz:>4} {len(g):>3} | " + ' | '.join(
            f"{100*st.mean(r[f'cov_{l}'] for r in g):6.1f} {st.mean(r[f'eps_{l}'] for r in g):7.4f} {st.mean(r[f'time_{l}'] for r in g):7.1f}"
            for l in labels))
    try:
        from scipy.stats import wilcoxon
    except ImportError:
        return
    print('\npaired Wilcoxon on per-problem mean eps (lower is better):')
    for i in range(len(labels)):
        for j in range(i + 1, len(labels)):
            x = [r[f'eps_{labels[i]}'] for r in rows]; y = [r[f'eps_{labels[j]}'] for r in rows]
            dif = [u - v for u, v in zip(x, y) if abs(u - v) > 1e-9]
            if not dif:
                print(f'  {labels[i]} vs {labels[j]}: identical on all problems'); continue
            p = wilcoxon(dif).pvalue
            ranks = sorted(range(len(dif)), key=lambda k: abs(dif[k])); R = [0] * len(dif)
            for rk, k in enumerate(ranks): R[k] = rk + 1
            wp = sum(R[k] for k in range(len(dif)) if dif[k] > 0); wm = sum(R[k] for k in range(len(dif)) if dif[k] < 0)
            rbc = (wm - wp) / (wm + wp)
            print(f"  {labels[i]} vs {labels[j]}: {labels[i]} better on {sum(v < 0 for v in dif)}, worse on "
                  f"{sum(v > 0 for v in dif)}, equal on {len(x) - len(dif)} | p = {p:.4g}, rank-biserial r = {rbc:+.2f}")
    print(f'\nwritten: {a.out}')


if __name__ == '__main__':
    main()
