"""NSGA-II for the TR-180 shopping model (cost, carbon, delivery time) -- v1.2.1 (defaults: 300 generations, final ILS 5000 iterations, chosen by the sensitivity analysis).

v1.2 (vs v1.1): epsilon-LNS for the middle of the front (eps_lns): change the open-depot set, re-insert
greedily inside it, then descend on carbon under a random cost cap. eps_per_gen calls per generation and
eps_final calls on the archive front at the end. Results go to the external archive only and the operator has
its own random stream, so the GA run is exactly v1.1 and the v1.2 front can only improve on it.
gap_final: at the end, for every pair of consecutive points of the cost/carbon staircase of each
delivery-time level, carbon descent from the cheaper point under the cost of the dearer one (and the midpoint).
With eps_per_gen=0, eps_final=0, gap_final=False the run is exactly v1.1.

v1.1 (vs v1.0): when the must-be-oversize units need two oversize boxes, every depot pair and every split
of those units (one oversize box per side) is enumerated, completed greedily and polished; the best 10 enter
the initial population and the best 3 get a carbon ILS at the end. Problems needing 1 or 3+ oversize boxes
run exactly as in v1.0 (same random stream, same results).

Chromosome : the source (platform, depot) of every demanded unit. Crossover is per item, so stock stays feasible.
Decoder    : (i) every shipment uses the fastest service of its depot (all tariffs/fees are 0 in TR-180, so this
             never costs money or carbon); (ii) per depot, minimum box-carbon packing:
               1. the cheapest box configuration that passes the aggregate capacity check is a lower bound;
                  if best-fit-decreasing fills it, the packing is optimal;
               2. otherwise configurations are scanned in carbon order, each checked EXACTLY by a budgeted DFS;
               3. if the DFS cannot decide, the v2 best-fit scan gives an upper bound; only if that fails too
                  the depot is packed by MIP (HiGHS, 0.5 s).
             All packings are cached.
Search     : core seeds (all must-be-oversize units at one depot), ruin & recreate with exact packing deltas,
             oversize group moves, memetic carbon descent per delivery-time level, final carbon ILS.
No AUGMECON solution is read; no solver is used in the search except the rare packing fallback.
"""
import sys, random, time, itertools, json
import os
_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
from instance_io import load_instance
from packing import pack_exact, fits

ROOT = os.path.join(_HERE, 'problem_sets_fixed_180', '')


class Problem:
    def __init__(self, d):
        self.d = d
        self.S = [(j, r) for j in d['J'] for r in d['R'][j]]
        self.cs = [(d['linehaul_dist'][s] * d['linehaul_kg_km_factor'] +
                    d['urban_dist'][s] * d['lastmile_kg_km_factor']) / 1000 for s in self.S]
        self.days = [min(d['days'][s[0], s[1], h] for h in d['H']) for s in self.S]
        self.I = d['I']
        self.units = [i for i in self.I for _ in range(d['q'][i])]
        self.first = {}
        for p, i in enumerate(self.units):
            self.first.setdefault(i, p)
        self.stock = {i: {k: d['stock'][i, s[0], s[1]] for k, s in enumerate(self.S)
                          if d['stock'][i, s[0], s[1]] > 0} for i in self.I}
        self.K = len(d['K'])
        self.B = sorted(d['B'], key=lambda b: d['box_carbon'][b])
        self.bw = [d['box_w'][b] for b in self.B]
        self.bv = [d['box_v'][b] for b in self.B]
        self.bc = [d['box_carbon'][b] for b in self.B]
        nb = len(self.B)
        cfg = [c for c in itertools.product(range(self.K + 1), repeat=nb) if 0 < sum(c) <= self.K]
        cfg.sort(key=lambda c: (sum(n * x for n, x in zip(c, self.bc)), sum(c)))
        self.cfg = cfg
        # suffix capacities of every configuration: cw[t] = sum_{b>=t} c_b * W_b (same for volume)
        self.cfgcap = [(c, tuple(sum(c[b] * self.bw[b] for b in range(t, nb)) for t in range(nb)),
                        tuple(sum(c[b] * self.bv[b] for b in range(t, nb)) for t in range(nb))) for c in cfg]
        self.lvl = {i: next(t for t in range(nb) if d['weight'][i] <= self.bw[t] and d['volume'][i] <= self.bv[t])
                    for i in self.I}
        self.pack_cache = {}
        self.lb_cache = {}
        self.bfd_only = False
        self.exact_calls = 0
        self.dfs_calls = 0
        self.mip_seconds = 0.0
        self.ub_calls = 0
        self.mip_time = 0.5
        self.eval_cache = {}
        self.compact = len(self.S) < 256
        self.max_eval_cache = 400000     # about 0.3 GB with byte keys
        self.max_pack_cache = 400000
        self.evals = 0

    # ---------- packing sub-problem (depends only on the multiset of items) ----------
    def pack(self, key):
        if key in self.pack_cache:
            return self.pack_cache[key]
        d = self.d
        w = [d['weight'][i] for i in key]; v = [d['volume'][i] for i in key]
        nb = len(self.B)
        needw = [0] * nb; needv = [0] * nb
        for i, a, b in zip(key, w, v):
            for t in range(self.lvl[i] + 1):
                needw[t] += a; needv[t] += b
        if self.bfd_only:   # ablation: v2-style heuristic decoder (best-fit decreasing over 60 configurations)
            best = self.pack_bfd_scan(w, v, needw, needv, skip=0)
            if len(self.pack_cache) >= self.max_pack_cache: self.pack_cache.clear()
            self.pack_cache[key] = best
            return best
        first = None
        nw0, nv0, nwt, nvt = needw[0], needv[0], needw[-1], needv[-1]
        for c, cw, cv in self.cfgcap:   # precomputed suffix capacities (identical test, much faster)
            if cw[0] < nw0 or cv[0] < nv0 or cw[-1] < nwt or cv[-1] < nvt:   # most frequent failures first
                continue
            if any(nw > a or nv > b for nw, nv, a, b in zip(needw, needv, cw, cv)):
                continue
            first = c; break
        best = None
        if first is not None:
            orders = [sorted(range(len(key)), key=f, reverse=True) for f in (
                lambda u: max(w[u] / self.bw[-2], v[u] / self.bv[-2]),
                lambda u: w[u], lambda u: v[u])]
            bins0 = [(self.bw[b], self.bv[b]) for b in range(nb) for _ in range(first[b])]
            for order in orders:
                rem = [list(x) for x in bins0]; good = True
                for u in order:
                    bi = -1; bs = None
                    for k, (rw, rv) in enumerate(rem):
                        if w[u] <= rw and v[u] <= rv:
                            s = max((rw - w[u]) / self.bw[-1], (rv - v[u]) / self.bv[-1])
                            if bs is None or s < bs:
                                bs = s; bi = k
                    if bi < 0:
                        good = False; break
                    rem[bi][0] -= w[u]; rem[bi][1] -= v[u]
                if good:
                    best = sum(n * x for n, x in zip(first, self.bc)); break
            if best is None:        # BFD could not fill the cheapest admissible configuration
                best = self.pack_dfs(key, w, v, needw, needv)
        if len(self.pack_cache) >= self.max_pack_cache: self.pack_cache.clear()   # v1.2: bounded memory
        self.pack_cache[key] = best
        return best

    def pack_lb(self, key):
        """Lower bound on the packing emissions of a unit multiset: the cheapest box configuration that passes
        the aggregate capacity check (None = no admissible configuration, i.e. certainly infeasible). Cheap."""
        hit = self.lb_cache.get(key, 0)
        if hit != 0: return hit
        if key in self.pack_cache: val = self.pack_cache[key]   # exact value known: at least as good a bound
        else:
            d = self.d; nb = len(self.B); needw = [0] * nb; needv = [0] * nb
            for i in key:
                a, b = d['weight'][i], d['volume'][i]
                for t in range(self.lvl[i] + 1):
                    needw[t] += a; needv[t] += b
            val = None
            nw0, nv0, nwt, nvt = needw[0], needv[0], needw[-1], needv[-1]
            for c, cw, cv in self.cfgcap:
                if cw[0] < nw0 or cv[0] < nv0 or cw[-1] < nwt or cv[-1] < nvt: continue
                if any(nw > a or nv > b for nw, nv, a, b in zip(needw, needv, cw, cv)): continue
                val = sum(n * x for n, x in zip(c, self.bc)); break
        if len(self.lb_cache) >= self.max_pack_cache: self.lb_cache.clear()
        self.lb_cache[key] = val
        return val

    def pack_dfs(self, key, w, v, needw, needv, budget=5000, max_cfg=8):
        """Scan admissible configurations in carbon order; exact DFS feasibility per configuration;
        exact MIP only when the DFS cannot decide.
        v1.2.1: the node budget is shared by all configurations of one call (it was per configuration, i.e. up to
        8x50,000 nodes per unit set); the configuration left undecided is not skipped by the best-fit scan."""
        nb = len(self.B); seen_cfg = 0; remaining = budget; used = []
        for c, cw, cv in self.cfgcap:   # precomputed suffix capacities (identical test, much faster)
            if any(nw > a or nv > b for nw, nv, a, b in zip(needw, needv, cw, cv)):
                continue
            seen_cfg += 1
            f = fits(w, v, [(self.bw[b], self.bv[b]) for b in range(nb) for _ in range(c[b])], remaining, used)
            remaining -= used[-1]
            if f is None or (f is False and (seen_cfg >= max_cfg or remaining <= 0)):
                ub = self.pack_bfd_scan(w, v, needw, needv, skip=seen_cfg - (1 if f is None else 0))
                if ub is not None:
                    self.ub_calls += 1          # upper bound only (not proven optimal)
                    return ub
                self.exact_calls += 1; t_ = time.time()
                r = pack_exact(self.d, list(key), self.K, time_limit=self.mip_time)
                self.mip_seconds += time.time() - t_
                return r[0] if r and r[0] is not None else None
            if f:
                self.dfs_calls += 1
                return sum(n * x for n, x in zip(c, self.bc))
        return None

    def pack_bfd_scan(self, w, v, needw, needv, skip=0, max_tried=60):
        """v2 heuristic: best-fit-decreasing over admissible configurations (carbon order), first success."""
        nb = len(self.B); tried = 0
        orders = [sorted(range(len(w)), key=f, reverse=True) for f in (
            lambda u: max(w[u] / self.bw[-2], v[u] / self.bv[-2]), lambda u: w[u], lambda u: v[u])]
        for c, cw, cv in self.cfgcap:   # precomputed suffix capacities (identical test, much faster)
            if any(nw > a or nv > b for nw, nv, a, b in zip(needw, needv, cw, cv)):
                continue
            tried += 1
            if tried <= skip: continue
            if tried > max_tried + skip: return None
            bins0 = [(self.bw[b], self.bv[b]) for b in range(nb) for _ in range(c[b])]
            for order in orders:
                rem = [list(x) for x in bins0]; good = True
                for u in order:
                    bi = -1; bs = None
                    for k, (rw, rv) in enumerate(rem):
                        if w[u] <= rw and v[u] <= rv:
                            s_ = max((rw - w[u]) / self.bw[-1], (rv - v[u]) / self.bv[-1])
                            if bs is None or s_ < bs: bs = s_; bi = k
                    if bi < 0: good = False; break
                    rem[bi][0] -= w[u]; rem[bi][1] -= v[u]
                if good: return sum(n * x for n, x in zip(c, self.bc))
        return None

    # ---------- objective evaluation ----------
    def evaluate(self, src):
        key = bytes(src) if self.compact else tuple(src)   # v1.2: 1 byte per unit instead of 8 (memory)
        hit = self.eval_cache.get(key)
        if hit is not None:
            return hit
        self.evals += 1
        if len(self.eval_cache) >= self.max_eval_cache: self.eval_cache.clear()   # v1.2: bounded memory
        d = self.d
        gross = {}; by = {}; tr = 0.0
        for p, s in enumerate(src):
            i = self.units[p]; j = self.S[s][0]
            gross[j] = gross.get(j, 0.0) + d['price'][i, j]
            by.setdefault(s, []).append(i)
            tr += self.cs[s] * d['weight'][i]
        cost = sum(gross.values()) + sum(d['base_fee'][j] for j, g in gross.items() if g < d['free'][j])
        carbon = tr; T = 0
        for s, items in by.items():
            pc = self.pack(tuple(sorted(items)))
            if pc is None:
                res = (1e12, 1e12, 1e12); self.eval_cache[key] = res; return res
            carbon += pc; T = max(T, self.days[s])
        res = (cost, carbon, float(T)); self.eval_cache[key] = res
        return res

    # ---------- constructors / operators (always stock-feasible) ----------
    def construct(self, rng, score):
        src = []
        for i in self.I:
            left = dict(self.stock[i])
            for _ in range(self.d['q'][i]):
                s = min(left, key=lambda k: (score(i, k), rng.random()))
                src.append(s); left[s] -= 1
                if not left[s]: del left[s]
        return src

    def insert_greedy(self, src, positions, rng, lam=1.0, allowed=None, noise=0.0):
        """Insert the units at `positions` (src[p] is None) one by one at the source with the
        smallest lam*d_carbon + (1-lam)*d_price; d_carbon uses the exact cached packing delta."""
        d = self.d
        by = {}; used = {}
        for p, s in enumerate(src):
            if s is not None:
                by.setdefault(s, []).append(self.units[p]); used[self.units[p], s] = used.get((self.units[p], s), 0) + 1
        packc = {s: self.pack(tuple(sorted(v))) for s, v in by.items()}
        order = sorted(positions, key=lambda p: (-self.lvl[self.units[p]],
                       -d['volume'][self.units[p]] * (1 + noise * rng.random())))
        for p in order:
            i = self.units[p]; best = None
            pmin = min(d['price'][i, self.S[k][0]] for k in self.stock[i])
            for k, st in self.stock[i].items():
                if used.get((i, k), 0) >= st or (allowed is not None and k not in allowed): continue
                new = self.pack(tuple(sorted(by.get(k, []) + [i])))
                if new is None: continue
                dc = self.cs[k] * d['weight'][i] + new - packc.get(k, 0.0)
                sc = lam * dc / 0.07 + (1 - lam) * (d['price'][i, self.S[k][0]] - pmin) / 50.0 + noise * rng.random() * 0.2
                if best is None or sc < best[0]: best = (sc, k, new)
            if best is None:   # fall back to any stocked source
                k = next(k for k, st in self.stock[i].items() if used.get((i, k), 0) < st)
                best = (0, k, self.pack(tuple(sorted(by.get(k, []) + [i]))))
            _, k, new = best
            src[p] = k; by.setdefault(k, []).append(i); packc[k] = new if new is not None else 1e9
            used[i, k] = used.get((i, k), 0) + 1
        for i in self.I:
            x, y = self.item_slice(i); src[x:y] = sorted(src[x:y])
        return src

    def core_seed(self, rng, target, lam=1.0, allowed=None):
        """Put as many 'must-be-oversize' units as stock allows at `target`, then greedy-insert the rest."""
        src = [None] * len(self.units); used = {}
        for p, i in enumerate(self.units):
            if self.lvl[i] == len(self.B) - 1 and used.get(i, 0) < self.stock[i].get(target, 0):
                trial = [self.units[q] for q in range(len(src)) if src[q] == target] + [i]
                if self.pack(tuple(sorted(trial))) is not None and len([1 for _ in trial]) >= 1:
                    src[p] = target; used[i] = used.get(i, 0) + 1
        return self.insert_greedy(src, [p for p in range(len(src)) if src[p] is None], rng, lam, allowed)

    def two_core_candidates(self, rng, n_ls=200):
        """Seeds for problems whose must-be-oversize units need TWO oversize boxes.
        Enumerate depot pairs and splits of the oversize units (each side = one oversize box, stock respected),
        complete each greedily with exact packing deltas, rank, descend on the best n_ls. Returns [(carbon, src)]."""
        top = len(self.B) - 1; obc = self.bc[-1]
        ov = [p for p, i in enumerate(self.units) if self.lvl[i] == top]
        if not ov: return [], 0
        items = sorted({self.units[p] for p in ov}); q = {i: sum(1 for p in ov if self.units[p] == i) for i in items}
        allk = self.pack(tuple(sorted(self.units[p] for p in ov)))
        if allk is None or abs(allk - 2 * obc) > 1e-9: return [], 0
        core = [k for k in range(len(self.S)) if any(k in self.stock[i] for i in items)]
        raw = []
        for t1, t2 in itertools.combinations(core, 2):
            ranges = [range(max(0, q[i] - self.stock[i].get(t2, 0)), min(q[i], self.stock[i].get(t1, 0)) + 1) for i in items]
            for split in itertools.product(*ranges):
                A = tuple(sorted(i for i, a in zip(items, split) for _ in range(a)))
                Bv = tuple(sorted(i for i, a in zip(items, split) for _ in range(q[i] - a)))
                if not A or not Bv: continue
                pa = self.pack(A); pb = self.pack(Bv)
                if pa is None or pb is None or pa > obc + 1e-9 or pb > obc + 1e-9: continue
                src = [None] * len(self.units); left = dict(zip(items, split))
                for p in ov:
                    i = self.units[p]
                    if left[i] > 0: src[p] = t1; left[i] -= 1
                    else: src[p] = t2
                s = self.insert_greedy(src, [p for p in range(len(src)) if src[p] is None], rng, 1.0)
                raw.append((self.evaluate(s)[1], s))
        raw.sort(key=lambda x: x[0])
        out = []
        for _, s in raw[:n_ls]:
            s = self.carbon_ls(s, rng, max_pass=6); out.append((self.evaluate(s)[1], s))
        out.sort(key=lambda x: x[0])
        return out, len(raw)

    def eps_lns(self, src, rng, cost_hi, max_pass=8):
        """v1.2 epsilon-LNS for the middle of the front.
        (1) change the set of open depots of `src` (drop one, drop two, or swap one for a closed depot);
        (2) re-insert every unit greedily inside that set (random cost/carbon weight);
        (3) draw a cost cap between the new cost and the most expensive front point of the same delivery time
            and descend on carbon under that cap (an epsilon-constraint step, as in AUGMECON)."""
        O = sorted(set(src)); r = rng.random()
        if r < 0.35 and len(O) > 1:
            S = set(O) - {rng.choice(O)}
        elif r < 0.55 and len(O) > 2:
            S = set(O) - set(rng.sample(O, 2))
        else:
            closed = [k for k in range(len(self.S)) if k not in O]
            if not closed: return None
            S = (set(O) - {rng.choice(O)}) | {rng.choice(closed)}
        if any(sum(st for k, st in self.stock[i].items() if k in S) < self.d['q'][i] for i in self.I):
            return None
        lam = rng.choice((0.0, 0.25, 0.5, 0.75))
        s0 = self.insert_greedy([None] * len(self.units), list(range(len(self.units))), rng, lam, allowed=S)
        f0 = self.evaluate(s0)
        if f0[0] > 1e11: return None
        cap = f0[0] + rng.random() * max(0.0, cost_hi(f0[2]) - f0[0])
        return self.carbon_ls(s0, rng, cap_cost=cap, cap_time=f0[2], max_pass=max_pass)

    def ruin_recreate(self, src, rng, lam=None):
        src = list(src); opened = sorted(set(src)); r = rng.random()
        if r < 0.5:   # ruin whole depots
            gone = set(rng.sample(opened, k=min(len(opened), rng.randint(1, 2))))
            pos = [p for p, s in enumerate(src) if s in gone]
        else:         # ruin random units
            pos = rng.sample(range(len(src)), k=max(2, int(len(src) * rng.uniform(0.05, 0.25))))
        for p in pos: src[p] = None
        if lam is None: lam = 1.0 if rng.random() < 0.4 else rng.random()
        return self.insert_greedy(src, pos, rng, lam, noise=rng.random())

    def core_group_moves(self, src, rng, cap_time=None):
        """Relocate ALL must-be-oversize units of one depot to another depot together, then descend."""
        best = list(src); fb = self.evaluate(best); top = len(self.B) - 1; improved = True
        while improved:
            improved = False
            for s in sorted(set(best)):
                grp = [p for p in range(len(best)) if best[p] == s and self.lvl[self.units[p]] == top]
                if not grp: continue
                for t in range(len(self.S)):
                    if t == s or (cap_time is not None and self.days[t] > cap_time): continue
                    cand = list(best)
                    for p in grp: cand[p] = t
                    ok = True
                    for i in {self.units[p] for p in grp}:
                        x, y = self.item_slice(i); seg = sorted(cand[x:y]); cand[x:y] = seg
                        if any(seg.count(k) > self.stock[i].get(k, 0) for k in set(seg)): ok = False
                    if not ok: continue
                    cand = self.carbon_ls(cand, rng, cap_time=cap_time, max_pass=30, swaps=False)
                    f = self.evaluate(cand)
                    if f[1] < fb[1] - 1e-12 and (cap_time is None or f[2] <= cap_time):
                        best, fb, improved = cand, f, True; break
                if improved: break
        return best

    def carbon_ils(self, src, rng, iters, cap_time=None, t0=0.03):
        """Threshold-accepting ruin&recreate walk on carbon (intensifies the carbon extreme)."""
        cur = list(src); fc = self.evaluate(cur); best, fb = cur, fc
        for it in range(iters):
            cand = self.ruin_recreate(cur, rng, lam=1.0)
            f = self.evaluate(cand)
            if f[0] > 1e11 or (cap_time is not None and f[2] > cap_time): continue
            if f[1] <= fc[1] + t0 * (1 - it / iters):
                cur, fc = cand, f
                if f[1] < fb[1] - 1e-12:
                    cand = self.carbon_ls(cand, rng, cap_time=cap_time, max_pass=50, swaps=True)
                    cur, fc = cand, self.evaluate(cand); best, fb = cur, fc
        return best

    def item_slice(self, i):
        a = self.first[i]; return a, a + self.d['q'][i]

    def crossover(self, a, b, rng):
        c1, c2 = list(a), list(b)
        for i in self.I:
            if rng.random() < 0.5:
                x, y = self.item_slice(i)
                c1[x:y], c2[x:y] = b[x:y], a[x:y]
        return c1, c2

    def free_sources(self, src, i):
        x, y = self.item_slice(i)
        used = {}
        for s in src[x:y]: used[s] = used.get(s, 0) + 1
        return [k for k, st in self.stock[i].items() if used.get(k, 0) < st]

    def mutate(self, src, rng):
        src = list(src); opened = set(src); r = rng.random()
        if r < 0.35:      # move one unit, biased to already-open depots (consolidation)
            p = rng.randrange(len(src)); i = self.units[p]
            c = [k for k in self.free_sources(src, i) if k != src[p]]
            if c:
                o = [k for k in c if k in opened]
                src[p] = rng.choice(o if o and rng.random() < 0.8 else c)
        elif r < 0.55:    # move a whole item to one depot that can serve all of it
            i = rng.choice(self.I); x, y = self.item_slice(i)
            c = [k for k, st in self.stock[i].items() if st >= y - x]
            if c:
                o = [k for k in c if k in opened]
                src[x:y] = [rng.choice(o if o and rng.random() < 0.8 else c)] * (y - x)
        elif r < 0.80:    # close one depot: push its units to other open depots
            victim = rng.choice(sorted(opened)); pref = rng.choice(('carbon', 'price', 'any'))
            for p in range(len(src)):
                if src[p] != victim: continue
                i = self.units[p]
                c = [k for k in self.free_sources(src, i) if k != victim]
                if not c: continue
                o = [k for k in c if k in opened] or c
                if pref == 'carbon': src[p] = min(o, key=lambda k: self.cs[k])
                elif pref == 'price': src[p] = min(o, key=lambda k: self.d['price'][i, self.S[k][0]])
                else: src[p] = rng.choice(o)
        else:             # pull units into one depot (fill its boxes)
            target = rng.choice(sorted(opened)) if rng.random() < 0.7 else rng.randrange(len(self.S))
            for p in rng.sample(range(len(src)), k=min(len(src), rng.randint(2, 8))):
                i = self.units[p]
                if src[p] != target and target in self.free_sources(src, i): src[p] = target
        for i in self.I:   # canonical order inside an item (removes unit symmetry)
            x, y = self.item_slice(i); src[x:y] = sorted(src[x:y])
        return src

    def spread(self, src):
        """Plateau breaker: reward uneven loads (emptying one depot's box while filling another)."""
        W = {}; V = {}
        for p, s in enumerate(src):
            i = self.units[p]
            W[s] = W.get(s, 0) + self.d['weight'][i]; V[s] = V.get(s, 0) + self.d['volume'][i]
        return -sum((W[s] / self.bw[-2]) ** 2 + (V[s] / self.bv[-2]) ** 2 for s in W)

    def _ls_state(self, src):
        """Per-depot item lists and packing emissions of a solution (for incremental screening)."""
        by = {}
        for p, s in enumerate(src):
            by.setdefault(s, []).append(self.units[p])
        packc = {s: self.pack(tuple(sorted(it))) for s, it in by.items()}
        return by, packc

    def _pack_without(self, by, s, i, cache):
        key = (s, i, 0)
        if key not in cache:
            it = list(by[s]); it.remove(i)
            cache[key] = self.pack_lb(tuple(sorted(it))) if it else 0.0
        return cache[key]

    def _pack_with(self, by, k, i, cache):
        key = (k, i, 1)
        if key not in cache:
            cache[key] = self.pack_lb(tuple(sorted(by.get(k, []) + [i])))
        return cache[key]

    def carbon_ls(self, src, rng, cap_cost=None, cap_time=None, max_pass=3, swaps=False):
        """First-improvement descent on carbon with unit moves and swaps.
        Speed-up (results identical to the plain version): a move changes only two depots, so its carbon is
        first estimated incrementally; moves that cannot pass the acceptance test (estimate not below the
        incumbent by more than a 1e-7 safety margin) are skipped, all others are evaluated exactly and accepted
        by exactly the same test as before."""
        best = list(src); fb = self.evaluate(best)
        ev = self.evaluate; d = self.d; TOL = 1e-12; SAFE = 1e-7
        def ok_caps(f):
            return (cap_cost is None or f[0] <= cap_cost) and (cap_time is None or f[2] <= cap_time)
        def state():
            by, packc = self._ls_state(best)
            if fb[0] > 1e11 or any(v is None for v in packc.values()): return None
            return by, packc, {}
        st = state()
        for _ in range(max_pass):
            improved = False
            order = list(range(len(best))); rng.shuffle(order)
            for p in order:
                i = self.units[p]
                for k in self.free_sources(best, i):
                    if k == best[p]: continue
                    if st is not None:   # incremental screening
                        by, packc, cache = st; s0 = best[p]
                        ps = self._pack_without(by, s0, i, cache); pk = self._pack_with(by, k, i, cache)
                        if ps is None or pk is None: continue      # no admissible configuration: certainly infeasible
                        est = fb[1] + (self.cs[k] - self.cs[s0]) * d['weight'][i] + ps - packc[s0] + pk - packc.get(k, 0.0)
                        if est >= fb[1] - TOL + SAFE: continue
                    cand = list(best); cand[p] = k
                    x, y = self.item_slice(i); cand[x:y] = sorted(cand[x:y])
                    f = ev(cand)
                    if f[1] < fb[1] - TOL and ok_caps(f):
                        best, fb, improved = cand, f, True
                        st = state()
                        break
            if not improved and swaps:   # pairwise exchange of two units between two depots
                for a in order:
                    ia = self.units[a]
                    for b in order:
                        ib = self.units[b]
                        if b <= a or ia == ib or best[a] == best[b]: continue
                        if best[b] not in self.stock[ia] or best[a] not in self.stock[ib]: continue
                        cand = list(best); cand[a], cand[b] = best[b], best[a]
                        ok = True
                        for i in (ia, ib):
                            x, y = self.item_slice(i); seg = sorted(cand[x:y]); cand[x:y] = seg
                            if any(seg.count(k) > self.stock[i][k] for k in set(seg)): ok = False
                        if not ok: continue
                        if st is not None:   # incremental screening of the exchange
                            by, packc, cache = st; sa, sb = best[a], best[b]
                            ka = (sa, ia, ib, 2); kb = (sb, ib, ia, 2)
                            if ka not in cache:
                                it = list(by[sa]); it.remove(ia); it.append(ib); cache[ka] = self.pack_lb(tuple(sorted(it)))
                            if kb not in cache:
                                it = list(by[sb]); it.remove(ib); it.append(ia); cache[kb] = self.pack_lb(tuple(sorted(it)))
                            pa, pb = cache[ka], cache[kb]
                            if pa is None or pb is None: continue
                            wa, wb = d['weight'][ia], d['weight'][ib]
                            est = (fb[1] + (self.cs[sb] - self.cs[sa]) * wa + (self.cs[sa] - self.cs[sb]) * wb
                                   + pa - packc[sa] + pb - packc[sb])
                            if est >= fb[1] - TOL + SAFE: continue
                        f = ev(cand)
                        if f[1] < fb[1] - TOL and ok_caps(f):
                            best, fb, improved = cand, f, True
                            st = state()
                            break
                    if improved: break
            if not improved: break
        return best


def dominates(a, b):
    return all(x <= y + 1e-9 for x, y in zip(a, b)) and any(x < y - 1e-9 for x, y in zip(a, b))


def nd_sort(F):
    n = len(F); S = [[] for _ in range(n)]; cnt = [0] * n; fronts = [[]]
    for p in range(n):
        for q in range(p + 1, n):
            if dominates(F[p], F[q]): S[p].append(q); cnt[q] += 1
            elif dominates(F[q], F[p]): S[q].append(p); cnt[p] += 1
    fronts[0] = [p for p in range(n) if cnt[p] == 0]
    while fronts[-1]:
        nxt = []
        for p in fronts[-1]:
            for q in S[p]:
                cnt[q] -= 1
                if cnt[q] == 0: nxt.append(q)
        fronts.append(nxt)
    return fronts[:-1]


def crowding(F, front):
    dist = {p: 0.0 for p in front}
    for m in range(3):
        o = sorted(front, key=lambda p: F[p][m]); lo, hi = F[o[0]][m], F[o[-1]][m]
        dist[o[0]] = dist[o[-1]] = float('inf')
        if hi > lo:
            for a, b, c in zip(o, o[1:], o[2:]): dist[b] += (F[c][m] - F[a][m]) / (hi - lo)
    return dist


def run(name, seed=1, root=None, pop_size=100, gens=300, ls=True, verbose=False, ils_iters=5000,
        eps_per_gen=4, eps_final=150, gap_final=True, struct_seeds=True, pc=0.9, pm=0.35, prr=0.25,
        core_seeds=True, two_core_on=True, memetic=True, group_moves=True, final_ils=True, bfd_only=False):
    d, _ = load_instance(os.path.join(root or ROOT, name)); P = Problem(d); rng = random.Random(seed); t0 = time.time()
    P.bfd_only = bfd_only   # ablation: heuristic best-fit packing only (no exact DFS / MIP)
    rng_eps = random.Random(seed * 7919 + 17)   # v1.2: separate stream for epsilon-LNS
    pop = [P.construct(rng, lambda i, k: P.cs[k]),
           P.construct(rng, lambda i, k: d['price'][i, P.S[k][0]]),
           P.construct(rng, lambda i, k: (P.days[k], d['price'][i, P.S[k][0]])),
           P.construct(rng, lambda i, k: (P.days[k], P.cs[k]))]
    core = [k for k in range(len(P.S)) if any(P.lvl[i] == len(P.B) - 1 and k in P.stock[i] for i in P.I)]
    for T in sorted(set(P.days)):
        allowed = {k for k in range(len(P.S)) if P.days[k] <= T}
        for lam in (1.0, 0.5):
            try: pop.append(P.insert_greedy([None] * len(P.units), list(range(len(P.units))), rng, lam, allowed))
            except StopIteration: pass
    two_core, n_splits = [], 0
    if struct_seeds:   # problem-specific seeds (off in the 'plain' baseline)
        if core_seeds:
            for k in core:
                pop.append(P.carbon_ls(P.core_seed(rng, k), rng, max_pass=6))
        if two_core_on:
            two_core, n_splits = P.two_core_candidates(rng)      # v1.1: only when the oversize units need 2 boxes
            pop += [x for _, x in two_core[:10]]
    pop = pop[:pop_size]
    while len(pop) < pop_size:
        w = rng.random(); noise = rng.random() * 0.5
        pop.append(P.construct(rng, lambda i, k: w * P.cs[k] / max(P.cs) + (1 - w) * d['price'][i, P.S[k][0]] /
                               max(d['price'][i, j] for j in d['J']) + noise * rng.random()))
    archive = {}
    def add(ind):
        f = P.evaluate(ind)
        if f[0] < 1e11: archive[tuple(ind)] = f
        return f
    F = [add(x) for x in pop]; hist = []
    for g in range(gens):
        fronts = nd_sort(F); rank = {}; cd = {}
        for r, fr in enumerate(fronts):
            cd.update(crowding(F, fr))
            for p in fr: rank[p] = r
        def tour():
            a, b = rng.randrange(len(pop)), rng.randrange(len(pop))
            return pop[a] if (rank[a], -cd[a]) < (rank[b], -cd[b]) else pop[b]
        off = []
        while len(off) < pop_size:
            c1, c2 = P.crossover(tour(), tour(), rng) if rng.random() < pc else (list(tour()), list(tour()))
            for c in (c1, c2):
                u = rng.random()
                if u < pm: c = P.mutate(c, rng)
                elif u < pm + prr: c = P.ruin_recreate(c, rng)
                off.append(c)
        if eps_per_gen:  # v1.2: epsilon-LNS offspring from the current first front
            f0 = fronts[0]
            def cost_hi(T, f0=f0):
                c = [F[k][0] for k in f0 if F[k][2] <= T and F[k][0] < 1e11]
                return max(c) if c else max(F[k][0] for k in f0)
            for _ in range(eps_per_gen):   # archive only + own random stream: the GA run is exactly v1.1
                c = P.eps_lns(pop[rng_eps.choice(f0)], rng_eps, cost_hi)
                if c is not None: add(c)
        if ls and memetic:  # memetic step: polish the best-carbon individual of each delivery-time level
            for T in sorted({f[2] for f in F if f[0] < 1e11}):
                cands = [k for k in range(len(pop)) if F[k][2] <= T and F[k][0] < 1e11]
                b = min(cands, key=lambda k: F[k][1])
                off.append(P.carbon_ls(pop[b], rng, cap_time=T, max_pass=1))
        pool = pop + off; FP = F + [add(x) for x in off]
        seen = set(); idx = []
        for k, x in enumerate(pool):
            if tuple(x) not in seen: seen.add(tuple(x)); idx.append(k)
        pool = [pool[k] for k in idx]; FP = [FP[k] for k in idx]
        fronts = nd_sort(FP); keep = []
        for fr in fronts:
            if len(keep) + len(fr) <= pop_size: keep += fr
            else:
                c = crowding(FP, fr); keep += sorted(fr, key=lambda p: -c[p])[:pop_size - len(keep)]; break
        pop = [pool[k] for k in keep]; F = [FP[k] for k in keep]
        bc = min(f[1] for f in F)
        hist.append((g + 1, P.evals, round(time.time() - t0, 1), bc))
        if verbose and (g + 1) % 25 == 0: print(hist[-1], flush=True)
    if ls:  # final intensification of the carbon extreme of every delivery-time level
        for T in sorted({f[2] for f in F if f[0] < 1e11}):
            cands = [k for k in range(len(pop)) if F[k][2] <= T and F[k][0] < 1e11]
            b = min(cands, key=lambda k: F[k][1])
            x = P.core_group_moves(pop[b], rng, cap_time=T) if group_moves else pop[b]
            x = P.carbon_ls(x, rng, cap_time=T, max_pass=200, swaps=True)
            add(P.carbon_ils(x, rng, ils_iters, cap_time=T) if final_ils else x)
        for _, x in two_core[:3]:     # v1.1: intensify the best two-core structures
            x = P.carbon_ls(x, rng, max_pass=200, swaps=True)
            add(P.carbon_ils(x, rng, ils_iters // 3) if final_ils else x)
    if eps_final:  # v1.2: epsilon-LNS sweep over the archive front
        frontA = []; seenA = set()
        for k, f in sorted(archive.items(), key=lambda kf: kf[1]):
            if f in seenA: continue
            seenA.add(f)
            if not any(dominates(g, f) for _, g in frontA): frontA.append((k, f))
        def cost_hiA(T):
            c = [f[0] for _, f in frontA if f[2] <= T]
            return max(c) if c else max(f[0] for _, f in frontA)
        for _ in range(eps_final):
            k, _f = frontA[rng_eps.randrange(len(frontA))]
            c = P.eps_lns(list(k), rng_eps, cost_hiA, max_pass=15)
            if c is not None: add(c)
    if gap_final:  # v1.2: targeted epsilon-steps in the gaps of the archive front (AUGMECON-like grid)
        frontG = []; seenG = set()
        for k, f in sorted(archive.items(), key=lambda kf: kf[1]):
            if f in seenG: continue
            seenG.add(f)
            if not any(dominates(g, f) for _, g in frontG): frontG.append((k, f))
        for T in sorted({f[2] for _, f in frontG}):
            stair = []; bc = float('inf')
            for k, f in sorted([kf for kf in frontG if kf[1][2] <= T], key=lambda kf: kf[1][0]):
                if f[1] < bc - 1e-12: stair.append((k, f)); bc = f[1]
            for (ka, fa), (kb, fb) in zip(stair, stair[1:]):
                for cap in (fb[0], (fa[0] + fb[0]) / 2):
                    add(P.carbon_ls(list(ka), rng_eps, cap_cost=cap, cap_time=T, max_pass=40, swaps=True))
    vals = list(archive.items())
    vals.sort(key=lambda kf: kf[1]); nd = []          # archive of every evaluated feasible point
    seenf = set()
    for k, f in vals:
        if f in seenf: continue
        seenf.add(f)
        if not any(dominates(g, f) for _, g in nd): nd.append((k, f))
    best = min(nd, key=lambda kf: kf[1][1])
    front_points = []; seen_pts = set()
    for k, f in sorted(nd, key=lambda kf: kf[1]):
        if f not in seen_pts: seen_pts.add(f); front_points.append((list(f), list(k)))
    return dict(front_points=front_points, two_core_splits=n_splits, instance=name, seed=seed, evals=P.evals, runtime=round(time.time() - t0, 1),
                min_carbon=best[1][1], at=best[1], exact_calls=P.exact_calls, dfs_calls=P.dfs_calls, ub_calls=P.ub_calls, mip_seconds=round(P.mip_seconds, 1), front=sorted({f for _, f in nd}), hist=hist,
                best_src=list(best[0])), P


if __name__ == '__main__':
    name = sys.argv[1]; seeds = [int(x) for x in sys.argv[2].split(',')]
    for s in seeds:
        r, _ = run(name, s, verbose=len(seeds) == 1)
        print(name, 'seed', s, 'evals', r['evals'], 't', r['runtime'], 'minC', r['min_carbon'], r['at'], 'front', len(r['front']), 'dfs', r['dfs_calls'], 'mip', r['exact_calls'], 'mip_s', r['mip_seconds'], 'ub_only', r['ub_calls'], flush=True)
