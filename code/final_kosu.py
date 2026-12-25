"""Final experiments of NSGA-II v1.2.1 (final settings: 300 generations, ILS 5000) on all 180 TR-180 instances.

Algorithms (folders under --out, default final/):
  full      the proposed algorithm (run_batch.py defaults)
  plain     NSGA-II with the same decoder and operators, no problem-specific components (--plain)
  moeadE    MOEA/D with the number of decoder evaluations used by `plain` on the same instance and seed
  moeadT    MOEA/D with the wall-clock time used by `full` on the same instance and seed
Runs per instance: 30 seeds for 5-30 products and for the six pilot instances, 10 seeds for the other
40/50-product instances.

Split over K computers (instances are assigned so that the estimated work is balanced; every computer runs all
four algorithms on its own instances, so time matching is always done on the same machine):
  python final_kosu.py plan --parts 2                     # show the split and the estimated hours
  python final_kosu.py calistir --part 1/2 --workers 6    # computer 1
  python final_kosu.py calistir --part 2/2 --workers 6    # computer 2
Resumable: the same command continues where it stopped.
Then copy the final/ folder of every computer into one place (e.g. final_pc1, final_pc2) and:
  python final_kosu.py birlestir final_pc1 final_pc2 --out final
  python final_kosu.py analiz --out final [--final <results_FINAL_180> --pilot <results_APPROX_PILOT_12>]
"""
import argparse, csv, glob, os, shutil, subprocess, sys

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
ROOT = os.path.join(_HERE, 'problem_sets_fixed_180')
PILOT = ['tr_n40_m03_r1_k10_l5_s11', 'tr_n40_m10_r2_k10_l5_s53', 'tr_n40_m05_r1_k10_l5_s37',
         'tr_n50_m03_r1_k12_l6_s11', 'tr_n50_m10_r2_k12_l6_s71', 'tr_n50_m05_r1_k12_l6_s53']
ALGOS = ['full', 'plain', 'moeadE', 'moeadT']
# rough seconds per run of `full` on the user's PC with 6 parallel workers (sensitivity runs, 300 generations)
T_FULL = {5: 10, 10: 13, 20: 36, 30: 61, 40: 200, 50: 280}


def size(name):
    return int(name.split('_')[1][1:])


def seeds_for(name):
    n = 30 if size(name) <= 30 or name in PILOT else 10
    return [str(1001 + k) for k in range(n)]


def work(name):   # estimated seconds for all four algorithms on this instance
    t = T_FULL[size(name)]
    return len(seeds_for(name)) * t * (1 + 0.35 + 0.35 + 1)   # full, plain, moeadE (~plain), moeadT (=full)


def split(parts, names=None):
    names = [n for n in (names or os.listdir(ROOT)) if n.startswith('tr_')]
    names = sorted(names, key=lambda n: (-work(n), n))   # deterministic: same split on every computer
    load = [0.0] * parts; out = [[] for _ in range(parts)]
    for n in names:   # longest-processing-time-first assignment
        k = min(range(parts), key=lambda i: load[i]); out[k].append(n); load[k] += work(n)
    return out, load


def plan(a):
    out, load = split(a.parts)
    for k, (names, l) in enumerate(zip(out, load), 1):
        sizes = {}
        for n in names: sizes[size(n)] = sizes.get(size(n), 0) + 1
        print(f'part {k}/{a.parts}: {len(names)} instances {dict(sorted(sizes.items()))}, '
              f'~{l / 3600:.0f} core-hours, ~{l / 3600 / a.workers:.1f} h with {a.workers} workers')


TEST_ARGS = []


def rb(args, workers, out):
    subprocess.run([sys.executable, '-u', os.path.join(_HERE, 'run_batch.py'), *args, *TEST_ARGS,
                    '--workers', str(workers), '--out', out], check=True)


def calistir(a):
    k, n = map(int, a.part.split('/'))
    names = split(n)[0][k - 1]
    if a.test:   # quick check of the whole chain: 3 small instances of this part, 2 seeds, short runs
        names = [x for x in names if size(x) <= 10][:3]
        global seeds_for
        seeds_for = lambda name: ['1001', '1002']
        TEST_ARGS[:] = ['--gens', '20', '--ils', '200']
    groups = {}   # same seed list -> one run_batch call; longest instances first
    for name in names: groups.setdefault(tuple(seeds_for(name)), []).append(name)
    print(f'part {k}/{n}: {len(names)} instances', flush=True)
    o = lambda alg: os.path.join(a.out, alg)
    for alg, extra in (('full', []), ('plain', ['--plain'])):
        for seeds, probs in groups.items():
            print(f'=== {alg}: {len(probs)} instances x {len(seeds)} seeds ===', flush=True)
            rb(['--problems', *probs, '--seeds', *seeds, *extra], a.workers, o(alg))
    for alg, extra in (('moeadE', ['--algo', 'moead', '--match-evals', os.path.join(o('plain'), 'runs.csv')]),
                       ('moeadT', ['--algo', 'moead', '--match-time', os.path.join(o('full'), 'runs.csv')])):
        for seeds, probs in groups.items():
            print(f'=== {alg}: {len(probs)} instances x {len(seeds)} seeds ===', flush=True)
            rb(['--problems', *probs, '--seeds', *seeds, *extra], a.workers, o(alg))


def birlestir(a):
    for alg in ALGOS:
        dst = os.path.join(a.out, alg); os.makedirs(os.path.join(dst, 'fronts'), exist_ok=True)
        os.makedirs(os.path.join(dst, 'solutions'), exist_ok=True)
        rows, header, seen = [], None, set()
        for src in a.sources:
            s = os.path.join(src, alg)
            if not os.path.isdir(s): continue
            for sub in ('fronts', 'solutions'):
                for f in glob.glob(os.path.join(s, sub, '*.json')):
                    shutil.copy2(f, os.path.join(dst, sub, os.path.basename(f)))
            p = os.path.join(s, 'runs.csv')
            if os.path.exists(p):
                for r in csv.DictReader(open(p)):
                    header = header or list(r)
                    if (r['problem'], r['seed']) not in seen: seen.add((r['problem'], r['seed'])); rows.append(r)
        if header:
            with open(os.path.join(dst, 'runs.csv'), 'w', newline='') as f:
                w = csv.DictWriter(f, fieldnames=header); w.writeheader(); w.writerows(rows)
        print(f'{alg}: {len(rows)} runs')


def analiz(a):
    import duyarlilik as D
    names = sorted({r['problem'] for r in csv.DictReader(open(os.path.join(a.out, 'full', 'runs.csv')))},
                   key=lambda n: (size(n), n))
    D.TUNING[:] = names
    D.CONFIGS.clear()
    D.CONFIGS.update({'full': ('proposed', 'full algorithm', []), 'plain': ('baseline', 'plain NSGA-II', []),
                      'moeadE': ('baseline', 'MOEA/D, equal evals', []), 'moeadT': ('baseline', 'MOEA/D, equal time', [])})
    a.prefix = 'final'
    print('### all algorithms against the union of all fronts (+ AUGMECON points if given)')
    D.analiz(a, base='full')
    if a.final:
        print('\n### against AUGMECON points (coverage and epsilon), instances with an AUGMECON grid')
        subprocess.run([sys.executable, os.path.join(_HERE, 'karsilastir_algoritmalar.py'), '--final', a.final,
                        *(['--pilot', a.pilot] if a.pilot else []),
                        '--runs', *[f'{alg}={os.path.join(a.out, alg)}' for alg in ALGOS],
                        '--out', os.path.join(a.out, 'final_augmecon.csv')], check=True)
    print('\nNext: python summarize.py --out', os.path.join(a.out, 'full'), ' (carbon extreme vs AUGMECON and bound)')


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('plan'); p.add_argument('--parts', type=int, default=2); p.add_argument('--workers', type=int, default=6)
    c = sub.add_parser('calistir'); c.add_argument('--part', default='1/1'); c.add_argument('--workers', type=int, default=1)
    c.add_argument('--out', default=os.path.join(_HERE, 'final'))
    c.add_argument('--test', action='store_true', help='quick check: 3 small instances, 2 seeds, short runs')
    b = sub.add_parser('birlestir'); b.add_argument('sources', nargs='+'); b.add_argument('--out', default=os.path.join(_HERE, 'final'))
    n = sub.add_parser('analiz'); n.add_argument('--out', default=os.path.join(_HERE, 'final'))
    n.add_argument('--final', default=None); n.add_argument('--pilot', default=None)
    a = ap.parse_args()
    {'plan': plan, 'calistir': calistir, 'birlestir': birlestir, 'analiz': analiz}[a.cmd](a)


if __name__ == '__main__':
    main()
