"""Compare results/runs.csv with the AUGMECON carbon reference and the lower bound.

  python summarize.py                     # results/ -> results/ozet_problem.csv + console table
  python summarize.py --out results_x
  python summarize.py --out results --also results_v11   # rows of results_v11 replace those problems

Per problem: number of seeds, best / mean / worst minimum carbon over seeds, their gaps to AUGMECON
(negative = better than AUGMECON) and the mean gap to the certified lower bound.
"""
import argparse, csv, os, statistics, sys

_HERE = os.path.dirname(os.path.abspath(__file__))


def pct(x, ref):
    return 100.0 * (x - ref) / ref


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', default=os.path.join(_HERE, 'results'))
    ap.add_argument('--also', nargs='*', default=[], help='more result folders; their problems replace --out rows')
    ap.add_argument('--ref', default=os.path.join(_HERE, 'referans', 'augmecon_karbon_referans_n40_n50.csv'))
    a = ap.parse_args()
    ref = {r['problem']: r for r in csv.DictReader(open(a.ref, encoding='utf-8-sig'))}
    runs = {}
    for r in csv.DictReader(open(os.path.join(a.out, 'runs.csv'))):
        runs.setdefault(r['problem'], []).append(r)
    for extra in a.also:
        more = {}
        for r in csv.DictReader(open(os.path.join(extra, 'runs.csv'))):
            more.setdefault(r['problem'], []).append(r)
        runs.update(more)
        print(f'{len(more)} problems taken from {extra}')
    rows = []
    for name in sorted(runs):
        rs = runs[name]; c = [float(r['min_carbon']) for r in rs]
        bad = [r for r in rs if r['recompute_ok'] != 'YES']
        row = dict(problem=name, seeds=len(rs), best=min(c), mean=statistics.mean(c), worst=max(c),
                   std=statistics.pstdev(c) if len(c) > 1 else 0.0,
                   mean_runtime_s=statistics.mean(float(r['runtime_s']) for r in rs),
                   recompute_failures=len(bad))
        if name in ref:
            aug = float(ref[name]['augmecon_karbon']); lb = float(ref[name]['alt_sinir'])
            row.update(augmecon=aug, lower_bound=lb, augmecon_proven_optimal=ref[name]['augmecon_optimal_kanitlandi'],
                       gap_best_aug_pct=pct(min(c), aug), gap_mean_aug_pct=pct(statistics.mean(c), aug),
                       gap_worst_aug_pct=pct(max(c), aug), gap_mean_lb_pct=pct(statistics.mean(c), lb))
        rows.append(row)
    keys = list(dict.fromkeys(k for r in rows for k in r))
    with open(os.path.join(a.out, 'ozet_problem.csv'), 'w', newline='') as f:
        w = csv.DictWriter(f, fieldnames=keys); w.writeheader()
        for r in rows:
            w.writerow({k: (round(v, 6) if isinstance(v, float) else v) for k, v in r.items()})
    print(f"{'size':5} {'probs':>5} {'seeds':>5} | best vs AUG: {'=':>3} {'<':>3} {'<=0.1%':>6} {'<=0.5%':>6} {'>0.5%':>5}"
          f" | mean gap: median   worst | recompute fails")
    for size in sorted({r['problem'].split('_')[1] for r in rows}):
        rr = [r for r in rows if r['problem'].split('_')[1] == size and 'augmecon' in r]
        if not rr: continue
        gb = [r['gap_best_aug_pct'] for r in rr]; gm = [r['gap_mean_aug_pct'] for r in rr]
        print(f"{size:5} {len(rr):5} {round(statistics.mean(r['seeds'] for r in rr)):5} | "
              f"{'':12}{sum(abs(g) < 1e-6 for g in gb):3} {sum(g < -1e-6 for g in gb):3} "
              f"{sum(g <= 0.1 for g in gb):6} {sum(g <= 0.5 for g in gb):6} {sum(g > 0.5 for g in gb):5} | "
              f"{'':10}{statistics.median(gm):+.3f}% {max(gm):+.3f}% | {sum(r['recompute_failures'] for r in rr)}")
    better = [r for r in rows if r.get('gap_best_aug_pct', 0) < -1e-6]
    if better:
        print('\nBetter than AUGMECON (audit these with audit_gurobi.py):')
        for r in better:
            print(f"  {r['problem']}: {r['best']:.6f} vs {r['augmecon']:.6f} ({r['gap_best_aug_pct']:+.3f}%), "
                  f"lower bound {r['lower_bound']:.6f}")
    print(f"\nwritten: {os.path.join(a.out, 'ozet_problem.csv')}")


if __name__ == '__main__':
    main()
