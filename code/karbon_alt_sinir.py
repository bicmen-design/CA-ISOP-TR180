"""Carbon lower bound for TR instances (aggregated-capacity relaxation) + realised upper bound.
Usage: python karbon_alt_sinir.py tr_n40_m10_r2_k10_l5_s11
"""
import sys, json, math, time, itertools
import os
_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
from instance_io import load_instance
from packing import pack_exact
import numpy as np
from scipy.optimize import milp, LinearConstraint, Bounds
from scipy.sparse import lil_matrix

ROOT=os.path.join(_HERE,'problem_sets_fixed_180','')

def prep(d):
    S=[(j,r) for j in d['J'] for r in d['R'][j]]
    c={s:(d['linehaul_dist'][s]*d['linehaul_kg_km_factor']+d['urban_dist'][s]*d['lastmile_kg_km_factor'])/1000 for s in S}
    B=sorted(d['B'],key=lambda b:d['box_carbon'][b])
    def lvl(i):
        for t,b in enumerate(B):
            if d['weight'][i]<=d['box_w'][b] and d['volume'][i]<=d['box_v'][b]: return t
        return None
    return S,c,B,{i:lvl(i) for i in d['I']}

def relax(d,time_limit=120,cuts=()):
    """Aggregated-capacity relaxation. vars: x[i,s] int, n[s,b] int. Returns LB, sol."""
    S,c,B,L=prep(d); I=d['I']; K=len(d['K'])
    xi={}; 
    for i in I:
        for s in S:
            u=min(d['q'][i],d['stock'][i,s[0],s[1]])
            if u>0: xi[i,s]=(len(xi),u)
    nx=len(xi); ni={(s,b):nx+k for k,(s,b) in enumerate((s,b) for s in S for b in B)}
    N=nx+len(ni)
    obj=np.zeros(N); lb=np.zeros(N); ub=np.zeros(N)
    for (i,s),(k,u) in xi.items(): obj[k]=c[s]*d['weight'][i]; ub[k]=u
    for (s,b),k in ni.items(): obj[k]=d['box_carbon'][b]; ub[k]=K
    rows=[];lo=[];hi=[]
    def add(coef,l,h): rows.append(coef);lo.append(l);hi.append(h)
    for i in I: add({xi[i,s][0]:1 for s in S if (i,s) in xi},d['q'][i],d['q'][i])
    for s in S:
        add({ni[s,b]:1 for b in B},0,K)
        for t in range(len(B)):
            its=[i for i in I if (i,s) in xi and L[i]>=t]
            if not its: continue
            for attr,cap in (('weight','box_w'),('volume','box_v')):
                co={xi[i,s][0]:d[attr][i] for i in its}
                for b in B[t:]: co[ni[s,b]]=-d[cap][b]
                add(co,-np.inf,0)
        for i in I:
            if (i,s) in xi:
                # x_is <= sum_b maxfit(i,b)*n_sb
                co={xi[i,s][0]:1}
                for b in B[L[i]:]:
                    co[ni[s,b]]=-min(xi[i,s][1],d['box_w'][b]//d['weight'][i],d['box_v'][b]//d['volume'][i])
                add(co,-np.inf,0)
    for co,l,h in cuts: add(co(xi,ni),l,h)
    A=lil_matrix((len(rows),N))
    for r,co in enumerate(rows):
        for k,v in co.items(): A[r,k]=v
    res=milp(obj,constraints=LinearConstraint(A.tocsr(),lo,hi),integrality=np.ones(N),bounds=Bounds(lb,ub),
             options={'time_limit':time_limit,'mip_rel_gap':1e-9})
    x={k:int(round(res.x[v[0]])) for k,v in xi.items() if res.x[v[0]]>.5}
    n={k:int(round(res.x[v])) for k,v in ni.items() if res.x[v]>.5}
    return res, x, n, (xi,ni)

if __name__=='__main__':
    name=sys.argv[1]
    d,_=load_instance(ROOT+name)
    S,c,B,L=prep(d)
    t=time.time(); res,x,n,_=relax(d)
    print(name,'relax status',res.status,'LB',res.fun,'mipgap',getattr(res,'mip_gap',None),'t',round(time.time()-t,1))
    tr=sum(c[s]*d['weight'][i]*v for (i,s),v in x.items())
    tot=tr
    for s in S:
        units=[i for (i,ss),v in x.items() if ss==s for _ in range(v)]
        if not units: continue
        cost,bins,st=pack_exact(d,units,len(d['K']))
        rel=sum(d['box_carbon'][b]*v for (ss,b),v in n.items() if ss==s)
        tot+=cost
        print(' ',s,'units',len(units),'relaxed pack',round(rel,3),'exact',round(cost,3),st,[b for b,_ in bins])
    print('UB (realised)',tot)
