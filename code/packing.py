"""Packing sub-problem of one depot: which boxes, which item in which box.

fits()        exact feasibility of packing items into a FIXED set of boxes (weight + volume), budgeted DFS.
pack_exact()  minimum box-carbon packing of one depot as a MIP (SciPy/HiGHS), returns the boxes.
"""
import os
from contextlib import contextmanager
import numpy as np
from scipy.optimize import milp, LinearConstraint, Bounds
from scipy.sparse import lil_matrix


@contextmanager
def _quiet():
    """HiGHS prints debug lines straight to the C stdout; silence them during a solve."""
    import sys
    sys.stdout.flush()
    try:
        fd = os.dup(1); null = os.open(os.devnull, os.O_WRONLY); os.dup2(null, 1)
    except OSError:
        yield; return
    try:
        yield
    finally:
        os.dup2(fd, 1); os.close(fd); os.close(null)


def fits(ws, vs, bins, budget=20000, used=None):
    n = len(ws)
    if sum(ws) > sum(b[0] for b in bins) or sum(vs) > sum(b[1] for b in bins): return False
    order = sorted(range(n), key=lambda u: (vs[u], ws[u]), reverse=True)
    w = [ws[u] for u in order]; v = [vs[u] for u in order]
    sw = [0] * (n + 1); sv = [0] * (n + 1); mw = [float('inf')] * (n + 1); mv = [float('inf')] * (n + 1)
    for k in range(n - 1, -1, -1):
        sw[k] = sw[k + 1] + w[k]; sv[k] = sv[k + 1] + v[k]
        mw[k] = min(mw[k + 1], w[k]); mv[k] = min(mv[k + 1], v[k])
    rw = [b[0] for b in bins]; rv = [b[1] for b in bins]; m = len(bins); nodes = [0]
    def rec(k, prev):
        if k == n: return True
        nodes[0] += 1
        if nodes[0] > budget: raise TimeoutError
        uw = uv = 0
        for x, y in zip(rw, rv):
            if x >= mw[k] and y >= mv[k]: uw += x; uv += y
        if sw[k] > uw or sv[k] > uv: return False
        same = k > 0 and w[k] == w[k - 1] and v[k] == v[k - 1]
        cand = [j for j in range(m) if w[k] <= rw[j] and v[k] <= rv[j] and (not same or j >= prev)]
        cand.sort(key=lambda j: rv[j])
        seen = set()
        for j in cand:
            st = (rw[j], rv[j])
            if st in seen: continue
            seen.add(st)
            rw[j] -= w[k]; rv[j] -= v[k]
            ok = rec(k + 1, j)
            rw[j] += w[k]; rv[j] += v[k]
            if ok: return True
        return False
    try: res = rec(0, 0)
    except TimeoutError: res = None
    if used is not None: used.append(nodes[0])   # v1.2.1: nodes spent, for a budget shared across configurations
    return res


def pack_exact(d, units, K, time_limit=30):
    """units: list of item ids (with repetition) at one depot. min box carbon, <=K boxes. returns cost, bins"""
    if not units: return 0.0,[]
    B=sorted(d['B'],key=lambda b:d['box_carbon'][b])
    # items types & counts
    cnt={}
    for i in units: cnt[i]=cnt.get(i,0)+1
    items=sorted(cnt)
    # upper bound on bins via FFD into cheapest; just use Kb=min(K, len(units))
    Kb=min(K,len(units))
    na=len(items)*Kb; nb=Kb*len(B); N=na+nb
    ai=lambda t,k:t*Kb+k; bi=lambda k,b:na+k*len(B)+b
    obj=np.zeros(N); ub=np.ones(N)
    for t,i in enumerate(items):
        for k in range(Kb): ub[ai(t,k)]=cnt[i]
    for k in range(Kb):
        for b,bn in enumerate(B): obj[bi(k,b)]=d['box_carbon'][bn]
    rows=[];lo=[];hi=[]
    for t,i in enumerate(items): rows.append({ai(t,k):1 for k in range(Kb)});lo.append(cnt[i]);hi.append(cnt[i])
    for k in range(Kb):
        rows.append({bi(k,b):1 for b in range(len(B))});lo.append(0);hi.append(1)
        for attr,cap in (('weight','box_w'),('volume','box_v')):
            co={ai(t,k):d[attr][i] for t,i in enumerate(items)}
            for b,bn in enumerate(B): co[bi(k,b)]=-d[cap][bn]
            rows.append(co);lo.append(-np.inf);hi.append(0)
        if k>0: # symmetry: carbon nonincreasing
            co={bi(k,b):d['box_carbon'][bn] for b,bn in enumerate(B)}
            for b,bn in enumerate(B): co[bi(k-1,b)]=-d['box_carbon'][bn]
            rows.append(co);lo.append(-np.inf);hi.append(0)
    A=lil_matrix((len(rows),N))
    for r,co in enumerate(rows):
        for kk,v in co.items(): A[r,kk]=v
    with _quiet():
        res=milp(obj,constraints=LinearConstraint(A.tocsr(),lo,hi),integrality=np.ones(N),bounds=Bounds(np.zeros(N),ub),
                 options={'time_limit':time_limit,'mip_rel_gap':1e-9})
    if res.x is None: return None, None, res.status
    bins=[]
    for k in range(Kb):
        bt=[bn for b,bn in enumerate(B) if res.x[bi(k,b)]>.5]
        if bt: bins.append((bt[0],{i:int(round(res.x[ai(t,k)])) for t,i in enumerate(items) if res.x[ai(t,k)]>.5}))
    return float(res.fun),bins,res.status

