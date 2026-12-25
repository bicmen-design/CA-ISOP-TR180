"""Parameter sensitivity analysis of NSGA-II v1.2 (one factor at a time around the default).

Run (resumable; split over several computers with --part):
  python duyarlilik.py calistir --workers 6
  python duyarlilik.py calistir --workers 6 --part 1/2      # computer 1
  python duyarlilik.py calistir --workers 6 --part 2/2      # computer 2
Analyse (after copying all sens/ folders into one place):
  python duyarlilik.py analiz
  python duyarlilik.py analiz --final <results_FINAL_180> --pilot <results_APPROX_PILOT_12>   # optional

Tuning set: 12 problems (3 each of 20, 30, 40, 50 products, covering 3/5/10 platforms and 1/2 depots per
platform); the six pilot problems with an AUGMECON grid are excluded and kept for testing.

Per problem the reference set is the non-dominated union of all fronts of all configurations (and of the
AUGMECON points, if given). Per run: hypervolume share HV(run)/HV(reference) in the space normalised by the
reference's ideal and nadir (reference point 1.1), additive epsilon to the reference, and for 40/50 products the
gap of the carbon extreme to the certified lower bound. Configurations are compared by their mean over
problems, their mean rank, and a paired Wilcoxon test against the default (on per-problem means).
"""
import argparse, csv, glob, json, os, statistics as st, subprocess, sys

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)

TUNING = ['tr_n20_m03_r1_k6_l3_s11', 'tr_n20_m05_r2_k6_l3_s23', 'tr_n20_m10_r1_k6_l3_s37',
          'tr_n30_m03_r2_k8_l4_s53', 'tr_n30_m05_r1_k8_l4_s71', 'tr_n30_m10_r2_k8_l4_s11',
          'tr_n40_m03_r1_k10_l5_s23', 'tr_n40_m05_r2_k10_l5_s37', 'tr_n40_m10_r1_k10_l5_s53',
          'tr_n50_m03_r2_k12_l6_s71', 'tr_n50_m05_r1_k12_l6_s11', 'tr_n50_m10_r2_k12_l6_s23']
SEEDS = ['1001', '1002', '1003', '1004', '1005']

# name -> (parameter, value, run_batch arguments); default: pop 100, gens 150, pc 0.9, pm 0.35, prr 0.25,
# ILS 3000, eps-LNS 4 per generation and 150 at the end
# the sensitivity analysis was run around the v1.2.1 defaults of that time (150 generations, ILS 3000);
# these are passed explicitly so that the run stays reproducible after the defaults changed to 300 / 5000
BASE_ARGS = ['--gens', '150', '--ils', '3000']
CONFIGS = {'default': ('-', '-', [])}
for v in (50, 150, 200): CONFIGS[f'pop{v}'] = ('population', v, ['--pop', str(v)])
for v in (100, 200, 300): CONFIGS[f'gen{v}'] = ('generations', v, ['--gens', str(v)])
for v in (0.7, 0.8, 1.0): CONFIGS[f'pc{v}'] = ('crossover prob.', v, ['--pc', str(v)])
for v in (0.20, 0.50): CONFIGS[f'pm{v}'] = ('mutation share', v, ['--pm', str(v)])
for v in (0.10, 0.40): CONFIGS[f'prr{v}'] = ('ruin&recreate share', v, ['--prr', str(v)])
for v in (1000, 5000): CONFIGS[f'ils{v}'] = ('final ILS iterations', v, ['--ils', str(v)])
for v in (2, 8): CONFIGS[f'epsg{v}'] = ('eps-LNS per generation', v, ['--eps-per-gen', str(v)])
for v in (75, 300): CONFIGS[f'epsf{v}'] = ('eps-LNS at the end', v, ['--eps-final', str(v)])
DEFAULT_VALUE = {'population': 100, 'generations': 150, 'crossover prob.': 0.9, 'mutation share': 0.35,
                 'ruin&recreate share': 0.25, 'final ILS iterations': 3000, 'eps-LNS per generation': 4,
                 'eps-LNS at the end': 150}


# ------------------------------------------------------------------ fronts and indicators
def nd_fast(points):
    """Non-dominated subset for (cost, carbon, days) with few distinct day values."""
    P = sorted(set(map(tuple, points)))
    levels = sorted({p[2] for p in P}); best = {t: float('inf') for t in levels}; out = []
    for p in P:
        if min(best[t] for t in levels if t <= p[2]) <= p[1]: continue
        out.append(p)
        for t in levels:
            if t >= p[2] and p[1] < best[t]: best[t] = p[1]
    return out


def hv(points, ref=1.1):
    pts = [p for p in points if p[0] < ref and p[1] < ref and p[2] < ref]
    ts = sorted({p[2] for p in pts}); total = 0.0
    for k, t in enumerate(ts):
        nxt = ts[k + 1] if k + 1 < len(ts) else ref
        S = sorted({(p[0], p[1]) for p in pts if p[2] <= t}); area = 0.0; best = ref
        for x, y in S:
            if y < best: area += (ref - x) * (best - y); best = y
        total += area * (nxt - t)
    return total


def load_front(path):
    return nd_fast([p['fitness'] for p in json.load(open(path))['points']])


# ------------------------------------------------------------------ commands
def calistir(a):
    names = list(CONFIGS)
    if a.part:
        k, n = map(int, a.part.split('/')); names = [c for i, c in enumerate(names) if i % n == k - 1]
    print(f'{len(names)} configurations on this computer: {", ".join(names)}', flush=True)
    for c in names:
        print(f'=== {c} ===', flush=True)
        subprocess.run([sys.executable, os.path.join(_HERE, 'run_batch.py'), '--problems', *TUNING,
                        '--seeds', *a.seeds, '--workers', str(a.workers), '--out', os.path.join(a.out, c),
                        *BASE_ARGS, *CONFIGS[c][2]], check=True)


def analiz(a, base='default'):
    from instance_io import load_instance
    lb = {}
    ref_csv = os.path.join(_HERE, 'referans', 'augmecon_karbon_referans_n40_n50.csv')
    if os.path.exists(ref_csv):
        lb = {r['problem']: float(r['alt_sinir']) for r in csv.DictReader(open(ref_csv, encoding='utf-8-sig'))}
    aug = None
    if a.final:
        from cephe_karsilastir import aug_points
        aug = lambda name: aug_points(name, load_instance(os.path.join(_HERE, 'problem_sets_fixed_180', name))[0],
                                      a.final, a.pilot)
    cfgs = [c for c in CONFIGS if os.path.isdir(os.path.join(a.out, c))]
    rows = []   # one per (config, problem)
    for name in TUNING:
        fronts = {c: {} for c in cfgs}
        for c in cfgs:
            for f in glob.glob(os.path.join(a.out, c, 'fronts', f'{name}_s*.json')):
                fronts[c][f.rsplit('_s', 1)[1][:-5]] = load_front(f)
        allpts = [p for c in cfgs for F in fronts[c].values() for p in F]
        if aug: allpts += aug(name)
        if not allpts: continue
        R = nd_fast(allpts)
        lo = [min(p[k] for p in R) for k in range(3)]; hi = [max(p[k] for p in R) for k in range(3)]
        rg = [h - l if h > l else 1.0 for l, h in zip(lo, hi)]
        norm = lambda P: [tuple((p[k] - lo[k]) / rg[k] for k in range(3)) for p in P]
        hvR = hv(norm(R)); Rn = norm(R)
        meta = {}
        for c in cfgs:
            path = os.path.join(a.out, c, 'runs.csv')
            if os.path.exists(path):
                meta[c] = {r['seed']: r for r in csv.DictReader(open(path)) if r['problem'] == name}
        for c in cfgs:
            if not fronts[c]: continue
            hs, es, gs, ts = [], [], [], []
            for seed, F in fronts[c].items():
                Fn = norm(F); hs.append(hv(Fn) / hvR if hvR else 1.0)
                es.append(max(min(max(n[k] - r[k] for k in range(3)) for n in Fn) for r in Rn))
                if name in lb: gs.append(100 * (min(p[1] for p in F) - lb[name]) / lb[name])
                m = meta.get(c, {}).get(seed)
                if m: ts.append(float(m['runtime_s']))
            rows.append(dict(config=c, parameter=CONFIGS[c][0], value=CONFIGS[c][1], problem=name, seeds=len(hs),
                             hv_share=st.mean(hs), eps=st.mean(es), lb_gap_pct=st.mean(gs) if gs else '',
                             runtime_s=st.mean(ts) if ts else ''))
    out = os.path.join(a.out, f'{a.prefix}_problem.csv')
    with open(out, 'w', newline='') as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0])); w.writeheader()
        for r in rows: w.writerow({k: round(v, 6) if isinstance(v, float) else v for k, v in r.items()})
    # mean rank per problem (by hv share, higher is better)
    rank = {}
    for name in TUNING:
        rr = sorted([r for r in rows if r['problem'] == name], key=lambda r: -r['hv_share'])
        for i, r in enumerate(rr): rank.setdefault(r['config'], []).append(i + 1)
    try:
        from scipy.stats import wilcoxon
    except ImportError:
        wilcoxon = None
    basemap = {r['problem']: r for r in rows if r['config'] == base}
    summ = []
    for c in cfgs:
        g = [r for r in rows if r['config'] == c]
        if not g: continue
        p = ''; rbc = ''; wins = losses = 0
        if c != base and basemap:
            dif = [r['hv_share'] - basemap[r['problem']]['hv_share'] for r in g if r['problem'] in basemap]
            wins = sum(x > 1e-12 for x in dif); losses = sum(x < -1e-12 for x in dif)
            dif = [x for x in dif if abs(x) > 1e-12]
            if dif:   # matched-pairs rank-biserial correlation: +1 = always better than the base
                order = sorted(range(len(dif)), key=lambda k: abs(dif[k])); R = [0] * len(dif)
                for rk, k in enumerate(order): R[k] = rk + 1
                wp = sum(R[k] for k in range(len(dif)) if dif[k] > 0); wm = sum(R[k] for k in range(len(dif)) if dif[k] < 0)
                rbc = (wp - wm) / (wp + wm)
            if wilcoxon and len(dif) >= 5: p = wilcoxon(dif).pvalue
        lbg = [r['lb_gap_pct'] for r in g if r['lb_gap_pct'] != '']
        rt = [r['runtime_s'] for r in g if r['runtime_s'] != '']
        summ.append(dict(config=c, parameter=CONFIGS[c][0], value=CONFIGS[c][1], problems=len(g),
                         hv_share=st.mean(r['hv_share'] for r in g), eps=st.mean(r['eps'] for r in g),
                         lb_gap_pct=st.mean(lbg) if lbg else '', mean_rank=st.mean(rank[c]),
                         runtime_s=st.mean(rt) if rt else '', better=wins, worse=losses, effect_r=rbc,
                         p_vs_default=p, p_holm=''))
    ps = sorted([(r['p_vs_default'], i) for i, r in enumerate(summ) if r['p_vs_default'] != ''])
    run = 0.0
    for j, (p, i) in enumerate(ps):   # Holm step-down adjustment over all comparisons with the base
        run = max(run, min(1.0, (len(ps) - j) * p)); summ[i]['p_holm'] = run
    out2 = os.path.join(a.out, f'{a.prefix}_ozet.csv')
    with open(out2, 'w', newline='') as f:
        w = csv.DictWriter(f, fieldnames=list(summ[0])); w.writeheader()
        for r in summ: w.writerow({k: round(v, 6) if isinstance(v, float) else v for k, v in r.items()})
    print(f"{'config':13} {'parameter':20} {'value':22} | {'HV share':>8} {'eps':>7} {'LB gap%':>8} {'rank':>5} "
          f"{'time s':>7} | {'+/-':>6} {'r':>6} {'p':>7} {'Holm':>7}")
    for r in summ:
        fmt = lambda v, f: (f % v) if v != '' else '-'
        print(f"{r['config']:13} {r['parameter']:20} {str(r['value']):22} | {r['hv_share']:8.4f} {r['eps']:7.4f} "
              f"{fmt(r['lb_gap_pct'], '%8.3f'):>8} {r['mean_rank']:5.1f} {fmt(r['runtime_s'], '%7.1f'):>7} | "
              f"{str(r['better']) + '/' + str(r['worse']):>6} {fmt(r['effect_r'], '%+6.2f'):>6} "
              f"{fmt(r['p_vs_default'], '%7.3f'):>7} {fmt(r['p_holm'], '%7.3f'):>7}")
    print(f'\nwritten: {out}\n         {out2}')


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    r = sub.add_parser('calistir'); r.add_argument('--workers', type=int, default=1)
    r.add_argument('--seeds', nargs='+', default=SEEDS); r.add_argument('--part', default=None)
    r.add_argument('--out', default=os.path.join(_HERE, 'sens'))
    s = sub.add_parser('analiz'); s.add_argument('--out', default=os.path.join(_HERE, 'sens'))
    s.add_argument('--final', default=None); s.add_argument('--pilot', default=None)
    s.set_defaults(prefix='duyarlilik')
    a = ap.parse_args()
    calistir(a) if a.cmd == 'calistir' else analiz(a)


if __name__ == '__main__':
    main()
