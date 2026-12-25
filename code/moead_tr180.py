"""MOEA/D baseline for TR-180 (Zhang & Li, 2007), on the SAME representation, decoder and variation
operators as nsga2_tr180.py, so that a comparison isolates the search framework.

Decomposition : simplex-lattice weight vectors (H divisions, 3 objectives), Tchebycheff aggregation on
                objectives normalised by the ideal point and the population nadir.
Mating        : with probability delta from the T nearest subproblems, otherwise from the whole population.
Replacement   : at most nr neighbours replaced per child (MOEA/D-DE style).
Variation     : per-item crossover, then mutation (35%) or ruin & recreate (25%), as in NSGA-II.
Initialisation: the generic greedy constructors and random mixtures of NSGA-II (no core / two-core seeds).
Output        : every evaluated feasible solution goes to an external archive (as in NSGA-II).
Stopping      : `gens` generations, or `max_evals` decoder evaluations if given (budget matching); with a
                budget the run also stops after 50 generations without a new solution or 20*gens generations.
"""
import os, random, sys, time

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
from instance_io import load_instance
from nsga2_tr180 import Problem, dominates, ROOT


def simplex_weights(H, m=3):
    W = []
    for a in range(H + 1):
        for b in range(H + 1 - a):
            W.append((a / H, b / H, (H - a - b) / H))
    return [tuple(max(w, 1e-6) for w in v) for v in W]


def run(name, seed=1, root=None, H=12, T=10, delta=0.9, nr=2, gens=150, max_evals=None, max_time=None,
        verbose=False):
    d, _ = load_instance(os.path.join(root or ROOT, name)); P = Problem(d)
    rng = random.Random(seed); t0 = time.time()
    W = simplex_weights(H); N = len(W)
    dist = lambda u, v: sum((x - y) ** 2 for x, y in zip(u, v))
    B = [sorted(range(N), key=lambda j: dist(W[i], W[j]))[:T] for i in range(N)]

    # --- generic initialisation (same constructors as the NSGA-II, without problem-specific seeds) ---
    init = [P.construct(rng, lambda i, k: P.cs[k]),
            P.construct(rng, lambda i, k: d['price'][i, P.S[k][0]]),
            P.construct(rng, lambda i, k: (P.days[k], d['price'][i, P.S[k][0]])),
            P.construct(rng, lambda i, k: (P.days[k], P.cs[k]))]
    for Tl in sorted(set(P.days)):
        allowed = {k for k in range(len(P.S)) if P.days[k] <= Tl}
        for lam in (1.0, 0.5):
            try: init.append(P.insert_greedy([None] * len(P.units), list(range(len(P.units))), rng, lam, allowed))
            except StopIteration: pass
    while len(init) < N:
        w = rng.random(); noise = rng.random() * 0.5
        init.append(P.construct(rng, lambda i, k: w * P.cs[k] / max(P.cs) + (1 - w) * d['price'][i, P.S[k][0]] /
                                max(d['price'][i, j] for j in d['J']) + noise * rng.random()))
    init = init[:N]

    archive = {}
    def add(ind):
        f = P.evaluate(ind)
        if f[0] < 1e11: archive[tuple(ind)] = f
        return f

    F0 = [add(x) for x in init]
    # assign the initial solutions to the subproblems they serve best (greedy matching)
    z = [min(f[k] for f in F0 if f[0] < 1e11) for k in range(3)]
    nad = [max(f[k] for f in F0 if f[0] < 1e11) for k in range(3)]
    def g(f, w):
        if f[0] > 1e11: return float('inf')
        return max(w[k] * (f[k] - z[k]) / ((nad[k] - z[k]) or 1.0) for k in range(3))
    free = list(range(len(init))); pop = [None] * N; F = [None] * N
    for i in rng.sample(range(N), N):
        b = min(free, key=lambda q: g(F0[q], W[i])) if free else rng.randrange(len(init))
        pop[i] = list(init[b]); F[i] = F0[b]
        if b in free and len(free) > 1: free.remove(b)

    gen = 0; stall = 0; last = P.evals
    while True:
        gen += 1
        if max_time is not None:   # wall-clock budget (time matching); stall guard as below
            if time.time() - t0 >= max_time or stall >= 50: break
        elif (max_evals is None and gen > gens) or (max_evals is not None and P.evals >= max_evals): break
        # with an evaluation budget: stop if the search space is exhausted (no new solution for 50 generations)
        # or after 20x the nominal number of generations
        if max_time is None and max_evals is not None and (stall >= 50 or gen > 20 * gens): break
        for i in rng.sample(range(N), N):
            if max_evals is not None and max_time is None and P.evals >= max_evals: break
            if max_time is not None and time.time() - t0 >= max_time: break
            pool = B[i] if rng.random() < delta else range(N)
            a, b = rng.sample(list(pool), 2)
            c = P.crossover(pop[a], pop[b], rng)[0] if rng.random() < 0.9 else list(pop[a])
            u = rng.random()
            if u < 0.35: c = P.mutate(c, rng)
            elif u < 0.60: c = P.ruin_recreate(c, rng)
            f = add(c)
            if f[0] > 1e11: continue
            z = [min(z[k], f[k]) for k in range(3)]
            replaced = 0
            for j in rng.sample(list(pool), len(pool)):
                if g(f, W[j]) < g(F[j], W[j]):
                    pop[j] = list(c); F[j] = f; replaced += 1
                    if replaced >= nr: break
        stall = stall + 1 if P.evals == last else 0; last = P.evals
        feas = [f for f in F if f[0] < 1e11]
        nad = [max(f[k] for f in feas) for k in range(3)]
        if verbose and gen % 25 == 0:
            print((gen, P.evals, round(time.time() - t0, 1), min(f[1] for f in feas)), flush=True)

    nd = []; seenf = set()
    for k, f in sorted(archive.items(), key=lambda kf: kf[1]):
        if f in seenf: continue
        seenf.add(f)
        if not any(dominates(h, f) for _, h in nd): nd.append((k, f))
    best = min(nd, key=lambda kf: kf[1][1])
    front_points = [(list(f), list(k)) for k, f in nd]
    return dict(front_points=front_points, two_core_splits=0, instance=name, seed=seed, evals=P.evals,
                runtime=round(time.time() - t0, 1), min_carbon=best[1][1], at=best[1],
                exact_calls=P.exact_calls, dfs_calls=P.dfs_calls, ub_calls=P.ub_calls,
                mip_seconds=round(P.mip_seconds, 1), front=sorted({f for _, f in nd}), hist=[],
                best_src=list(best[0]), generations=gen - 1, subproblems=N), P


if __name__ == '__main__':
    name = sys.argv[1]; seed = int(sys.argv[2]) if len(sys.argv) > 2 else 1
    r, _ = run(name, seed, verbose=True)
    print(name, 'seed', seed, 'evals', r['evals'], 't', r['runtime'], 'minC', r['min_carbon'], r['at'],
          'front', len(r['front']), 'gens', r['generations'], 'N', r['subproblems'])
