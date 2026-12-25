"""Batch runner for NSGA-II v1.0 (resumable, parallel).

Examples
  python run_batch.py --sizes n40 n50 --seeds 1001 1002 1003 1004 1005 --workers 4
  python run_batch.py --problems tr_n50_m03_r2_k12_l6_s37 --seeds 1001
  python run_batch.py --sizes n40 --seeds 1001 --gens 50          # quick look

Writes (under --out, default results/)
  runs.csv                      one row per (problem, seed); finished rows are skipped on restart
  solutions/<problem>_s<seed>.json   minimum-carbon solution, fully decoded (parcels, shipments, services),
                                     in the format audit_gurobi.py reads
  fronts/<problem>_s<seed>.json      every non-dominated (cost, carbon, days) point with its source assignment
"""
import argparse, csv, json, os, sys, time
from multiprocessing import Pool

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
import nsga2_tr180 as m
import moead_tr180 as md
from solution_io import decode_full, recompute, to_payload

FIELDS = ['problem', 'seed', 'evals', 'runtime_s', 'min_carbon', 'cost_at_min_carbon', 'days_at_min_carbon',
          'search_min_carbon', 'recompute_ok', 'min_cost', 'front_size', 'dfs_calls', 'mip_calls', 'mip_s',
          'ub_only_calls', 'gens', 'pop_size', 'eps_per_gen', 'eps_final', 'gap_final', 'algo', 'max_evals',
          'pc', 'pm', 'prr', 'ils', 'removed']


def one(job):
    name, seed, args = job
    budget = args['match'].get((name, str(seed))) if args['match'] else args['max_evals']
    tbudget = args['match_t'].get((name, str(seed))) if args['match_t'] else None
    if args['algo'] == 'moead':
        r, P = md.run(name, seed, root=args['root'], gens=args['gens'], max_evals=budget, max_time=tbudget)
    else:
        r, P = m.run(name, seed, root=args['root'], pop_size=args['pop'], gens=args['gens'],
                     eps_per_gen=args['eps_per_gen'], eps_final=args['eps_final'], gap_final=bool(args['gap_final']),
                     ls=not args['plain'], struct_seeds=not args['plain'], pc=args['pc'], pm=args['pm'],
                     prr=args['prr'], ils_iters=args['ils'], core_seeds=not args['no_core'],
                     two_core_on=not args['no_twocore'], memetic=not args['no_memetic'],
                     group_moves=not args['no_groupmove'], final_ils=not args['no_ils'], bfd_only=args['bfd_only'])
    src = r['best_src']
    dec = decode_full(P, src)
    ok = 'NO'
    fit = tuple(r['at'])
    if dec['feasible']:
        try:
            fit = recompute(P.d, dec); ok = 'YES'
        except AssertionError as e:
            ok = 'FAIL: ' + str(e)
    out = args['out']
    json.dump(to_payload(name, seed, src, dec, fit, r['at']),
              open(os.path.join(out, 'solutions', f'{name}_s{seed}.json'), 'w'))
    json.dump({'instance': name, 'seed': seed, 'points': [{'fitness': f, 'source_assignment': s}
                                                           for f, s in r['front_points']]},
              open(os.path.join(out, 'fronts', f'{name}_s{seed}.json'), 'w'))
    row = dict(problem=name, seed=seed, evals=r['evals'], runtime_s=r['runtime'], min_carbon=fit[1],
               cost_at_min_carbon=fit[0], days_at_min_carbon=fit[2], search_min_carbon=r['min_carbon'],
               recompute_ok=ok, min_cost=min(f[0] for f in r['front']), front_size=len(r['front']),
               dfs_calls=r['dfs_calls'], mip_calls=r['exact_calls'], mip_s=r['mip_seconds'],
               ub_only_calls=r['ub_calls'], gens=args['gens'], pop_size=args['pop'],
               eps_per_gen=0 if args['algo'] == 'moead' else args['eps_per_gen'],
               eps_final=0 if args['algo'] == 'moead' else args['eps_final'],
               gap_final=0 if args['algo'] == 'moead' else args['gap_final'],
               algo=args['algo'] + ('-plain' if args['plain'] and args['algo'] == 'nsga2' else '') + ('-time' if tbudget else ''),
               max_evals=budget if not tbudget else '', pc=args['pc'], pm=args['pm'], prr=args['prr'], ils=args['ils'],
               removed=' '.join(k for k in ('no_core', 'no_twocore', 'no_memetic', 'no_groupmove', 'no_ils', 'bfd_only')
                                if args[k]))
    return row


def repair_csv(path):
    """Drop a half-written last line (e.g. after a power cut) and any row with missing fields."""
    if not os.path.exists(path): return
    raw = open(path, newline='').read()
    if not raw: return
    text = raw if raw.endswith('\n') else raw[:raw.rfind('\n') + 1]
    rows = list(csv.DictReader(text.splitlines(True)))
    good = [r for r in rows if None not in r and all(v not in (None, '') for k, v in r.items() if k in ('problem', 'seed', 'evals', 'runtime_s'))]
    if text != raw or len(good) != len(rows):
        header = next(csv.reader([text.splitlines()[0]])) if text else FIELDS
        with open(path, 'w', newline='') as f:
            w = csv.DictWriter(f, fieldnames=header); w.writeheader(); w.writerows(good)
        print(f'repaired {path}: kept {len(good)} complete rows, dropped {len(rows) - len(good) + (text != raw)} incomplete', flush=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--sizes', nargs='*', default=[], help='e.g. n40 n50 (matches tr_<size>_*)')
    ap.add_argument('--problems', nargs='*', default=[], help='explicit problem folder names')
    ap.add_argument('--seeds', nargs='+', type=int, default=[1001])
    ap.add_argument('--workers', type=int, default=1, help='parallel processes (one per CPU core)')
    ap.add_argument('--gens', type=int, default=300)
    ap.add_argument('--pop', type=int, default=100)
    ap.add_argument('--pc', type=float, default=0.9, help='crossover probability')
    ap.add_argument('--pm', type=float, default=0.35, help='share of offspring mutated')
    ap.add_argument('--prr', type=float, default=0.25, help='share of offspring by ruin & recreate')
    ap.add_argument('--ils', type=int, default=5000, help='iterations of the final carbon ILS')
    ap.add_argument('--no-core', action='store_true', help='ablation: no single-depot core seeds')
    ap.add_argument('--no-twocore', action='store_true', help='ablation: no two-core split enumeration')
    ap.add_argument('--no-memetic', action='store_true', help='ablation: no per-generation carbon descent')
    ap.add_argument('--no-groupmove', action='store_true', help='ablation: no oversize group moves at the end')
    ap.add_argument('--no-ils', action='store_true', help='ablation: no final carbon ILS (descent only)')
    ap.add_argument('--bfd-only', action='store_true', help='ablation: heuristic best-fit packing instead of exact decoder')
    ap.add_argument('--eps-per-gen', type=int, default=4, help='epsilon-LNS calls per generation (0 = off)')
    ap.add_argument('--eps-final', type=int, default=150, help='epsilon-LNS calls at the end (0 = off)')
    ap.add_argument('--gap-final', type=int, default=1, help='1 = targeted epsilon-steps in front gaps at the end')
    ap.add_argument('--v11', action='store_true', help='shortcut: all v1.2 additions off (exactly v1.1)')
    ap.add_argument('--algo', choices=['nsga2', 'moead'], default='nsga2')
    ap.add_argument('--plain', action='store_true',
                    help='NSGA-II baseline: same decoder/operators, no core/two-core seeds, no memetic/ILS, no eps-LNS')
    ap.add_argument('--max-evals', type=int, default=None, help='MOEA/D: stop after this many decoder evaluations')
    ap.add_argument('--match-time', default=None,
                    help='runs.csv of another run: MOEA/D gets the same wall-clock time per (problem, seed)')
    ap.add_argument('--match-evals', default=None,
                    help='runs.csv of another run: MOEA/D uses the same number of evaluations per (problem, seed)')
    ap.add_argument('--root', default=os.path.join(_HERE, 'problem_sets_fixed_180'))
    ap.add_argument('--out', default=os.path.join(_HERE, 'results'))
    a = ap.parse_args()
    names = list(a.problems)
    for sz in a.sizes:
        names += sorted(n for n in os.listdir(a.root) if n.startswith(f'tr_{sz}_'))
    if not names:
        ap.error('give --sizes or --problems')
    os.makedirs(os.path.join(a.out, 'solutions'), exist_ok=True)
    os.makedirs(os.path.join(a.out, 'fronts'), exist_ok=True)
    path = os.path.join(a.out, 'runs.csv')
    done = set()
    for p_ in (path, a.match_evals, a.match_time):
        if p_: repair_csv(p_)
    if os.path.exists(path):
        done = {(r['problem'], r['seed']) for r in csv.DictReader(open(path))}
    if a.v11 or a.plain: a.eps_per_gen = a.eps_final = a.gap_final = 0
    match = {}
    if a.match_evals:
        match = {(x['problem'], x['seed']): int(x['evals']) for x in csv.DictReader(open(a.match_evals))}
    match_t = {}
    if a.match_time:
        match_t = {(x['problem'], x['seed']): float(x['runtime_s']) for x in csv.DictReader(open(a.match_time))}
    args = dict(root=a.root, out=a.out, gens=a.gens, pop=a.pop, eps_per_gen=a.eps_per_gen,
                eps_final=a.eps_final, gap_final=a.gap_final, algo=a.algo, plain=a.plain,
                max_evals=a.max_evals, match=match, match_t=match_t, pc=a.pc, pm=a.pm, prr=a.prr, ils=a.ils,
                no_core=a.no_core, no_twocore=a.no_twocore, no_memetic=a.no_memetic, no_groupmove=a.no_groupmove,
                no_ils=a.no_ils, bfd_only=a.bfd_only)
    jobs = [(n, s, args) for n in names for s in a.seeds if (n, str(s)) not in done]
    print(f'{len(jobs)} runs to do ({len(done)} already in {path}), {a.workers} worker(s)', flush=True)
    new = not os.path.exists(path)
    t0 = time.time()
    with open(path, 'a', newline='') as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        if new: w.writeheader()
        it = map(one, jobs) if a.workers <= 1 else Pool(a.workers).imap_unordered(one, jobs)
        for k, row in enumerate(it, 1):
            w.writerow(row); f.flush()
            print(f"[{k}/{len(jobs)}] {row['problem']} seed {row['seed']}: min carbon {row['min_carbon']:.6f} "
                  f"({row['runtime_s']} s, recompute {row['recompute_ok']})  elapsed {time.time() - t0:.0f} s",
                  flush=True)


if __name__ == '__main__':
    main()
