"""Quick self-check (about 1-2 minutes):  python tests/smoke_test.py
1. a short NSGA-II run on a small instance, exported and independently re-evaluated;
2. the cached decoder packings of a 40-item instance agree with the exact MIP packing."""
import os, random, sys
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, HERE)
import nsga2_tr180 as m
from packing import pack_exact
from solution_io import decode_full, recompute

r, P = m.run('tr_n10_m05_r1_k4_l2_s11', 1, gens=10)
dec = decode_full(P, r['best_src']); fit = recompute(P.d, dec)
assert abs(fit[1] - r['min_carbon']) < 1e-9 and abs(fit[0] - r['at'][0]) < 1e-6 and fit[2] == r['at'][2], (fit, r['at'])
print('1. export + recompute OK', fit)

r, P = m.run('tr_n40_m10_r2_k10_l5_s23', 1, gens=5, ls=False)
rng = random.Random(3); keys = rng.sample([k for k in P.pack_cache if len(k) >= 8], 40)
bad = 0
for k in keys:
    e = pack_exact(P.d, list(k), P.K, time_limit=10)[0]; h = P.pack_cache[k]
    if (h is None) != (e is None) or (h is not None and h < e - 1e-9): bad += 1   # decoder may never beat the MIP
    elif h is not None and h > e + 1e-9: print('   upper bound only (allowed):', h, e)
assert bad == 0, f'{bad} packing mismatches'
print('2. decoder packing vs exact MIP OK on', len(keys), 'samples')
print('SMOKE TEST PASSED')
