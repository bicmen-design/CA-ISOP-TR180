"""Integrated multi-platform purchasing, warehouse assignment, packaging and shipment MILP.

Prototype v0.5. All data SYNTHETIC; km are haversine*detour proxies, not road routes;
CO2e coefficients illustrative (kg), not measured LCA. Consumers are assumed to have
access to fulfillment alternatives, so warehouse/packing are co-optimized decisions.

Python 3.9+ / gurobipy 12+. Example:
 python integrated_shopping_v05.py --mode pilot
 python integrated_shopping_v05.py --mode integration
 python integrated_shopping_v05.py --mode scale --seconds 120
 python integrated_shopping_v05.py --mode pareto --epsilon-levels 4
"""
from __future__ import annotations
import argparse, csv, json, math, random, time
from pathlib import Path
try:
    import gurobipy as gp
    from gurobipy import GRB
except ImportError as e:
    raise SystemExit('Install in your active environment: python -m pip install gurobipy') from e


def km_between(a,b):
    a1,o1,a2,o2=map(math.radians,(*a,*b))
    z=math.sin((a2-a1)/2)**2+math.cos(a1)*math.cos(a2)*math.sin((o2-o1)/2)**2
    return 6371.0088*2*math.asin(min(1,math.sqrt(z)))*1.23


def generate_instance(n=5,m=3,depots_per_platform=2,seed=11,parcel_slots=3,shipment_slots=2):
    rng=random.Random(seed)
    I=list(range(n));J=list(range(m));R={j:list(range(depots_per_platform)) for j in J}
    K=list(range(parcel_slots));L=list(range(shipment_slots));B=['small','medium','large'];H=['economy','standard','express']
    customer=(39.7767,30.5206)
    coords={};dist={}
    for j in J:
        for r in R[j]:
            for _ in range(100):
                loc=(rng.uniform(38.0,41.0),rng.uniform(27.5,34.8))
                if km_between(loc,customer)>15:break
            coords[(j,r)]=loc;dist[(j,r)]=round(km_between(loc,customer),2)
    q={i:rng.randint(1,4) for i in I}
    weight={i:rng.randint(300,2600) for i in I}  # grams
    volume={i:rng.randint(700,4800) for i in I} # cm3
    market={i:rng.randint(90,340) for i in I}
    price={(i,j):max(1,round(market[i]*rng.uniform(.82,1.2))) for i in I for j in J}
    stock={(i,j,r): rng.randint(0,q[i]+1) for i in I for j in J for r in R[j]}
    for i in I:  # ensure feasible single-platform sourcing (warehouse-split permitted)
        j=rng.choice(J);r=rng.choice(R[j]);stock[i,j,r]=max(stock[i,j,r],q[i])
    avg=sum(q[i]*min(price[i,j] for j in J) for i in I)/m
    free={j:max(1,round(avg*rng.uniform(.55,1.1))) for j in J}
    discount_limit={j:max(1,round(avg*rng.uniform(1.05,1.7))) for j in J}
    rate={j:rng.choice([.05,.08,.1]) for j in J}
    fixed_coupon={j:rng.choice([0,50,100]) for j in J}
    coupon_limit={j:max(1,round(avg*rng.uniform(1.25,2.1))) for j in J}
    base_fee={j:rng.choice([35,50,70]) for j in J}
    # Weight capacity (g), internal volume (cm3), outer-volume dimensional weight (g).
    box_w={'small':3000,'medium':6500,'large':13000}
    box_v={'small':6500,'medium':15000,'large':33000}
    box_dim={'small':1400,'medium':3100,'large':6700}
    box_fee={'small':6,'medium':13,'large':24}
    box_carbon={'small':.07,'medium':.14,'large':.28}
    # billable mass brackets (grams): 0-3000, 3001-7000, 7001-16000
    tiers=[('light',1,3000),('regular',3001,7000),('heavy',7001,16000)]
    tier_fee={('economy','light'):8,('economy','regular'):14,('economy','heavy'):26,
              ('standard','light'):18,('standard','regular'):28,('standard','heavy'):45,
              ('express','light'):45,('express','regular'):67,('express','heavy'):90}
    days={(j,r,h):max(1,math.ceil(dist[j,r]/230))+ {'economy':3,'standard':1,'express':0}[h]
          for j in J for r in R[j] for h in H}
    # kg CO2e / kg-km and kg CO2e / shipment-km. Neither represents a dedicated round trip.
    kg_km={'economy':.000035,'standard':.00005,'express':.000085}
    ship_km={'economy':.00018,'standard':.00025,'express':.00042}
    # shipment fixed handling charge, and maximum number of packages consolidated per shipment
    ship_fee={'economy':12,'standard':19,'express':36}
    shipment_capacity=2
    return locals()


def build_model(d, fixed_allocation=None, single_source=False, multi_depot=True, packaging=True, allowed_depots=None):
    I,J,R,K,L,B,H=d['I'],d['J'],d['R'],d['K'],d['L'],d['B'],d['H']
    m=gp.Model('shopping_pack_ship_depot_v05');m.Params.OutputFlag=0
    JR=[(j,r) for j in J for r in R[j]]
    JRP=[(j,r,k) for j,r in JR for k in K]
    JRS=[(j,r,l) for j,r in JR for l in L]
    # Decision: buy quantities from platform+warehouse; warehouse allocations are endogenous.
    x=m.addVars([(i,j,r) for i in I for j,r in JR],vtype=GRB.INTEGER,lb=0,name='buy')
    a=m.addVars([(i,j,r,k) for i in I for j,r,k in JRP],vtype=GRB.INTEGER,lb=0,name='content')
    y=m.addVars(J,vtype=GRB.BINARY,name='platform')
    use_depot=m.addVars(JR,vtype=GRB.BINARY,name='warehouse')
    box=m.addVars([(j,r,k,b) for j,r,k in JRP for b in B],vtype=GRB.BINARY,name='box')
    pack=m.addVars(JRP,vtype=GRB.BINARY,name='parcel')
    shipment=m.addVars(JRS,vtype=GRB.BINARY,name='shipment')
    assign=m.addVars([(j,r,k,l) for j,r,k in JRP for l in L],vtype=GRB.BINARY,name='parcel_to_shipment')
    svc=m.addVars([(j,r,l,h) for j,r,l in JRS for h in H],vtype=GRB.BINARY,name='shipment_service')
    # linearization AND(assign,svc) to calculate package tariff/emissions by chosen service
    ph=m.addVars([(j,r,k,l,h) for j,r,k in JRP for l in L for h in H],vtype=GRB.BINARY,name='parcel_service')
    tier=m.addVars([(j,r,k,t[0]) for j,r,k in JRP for t in d['tiers']],vtype=GRB.BINARY,name='weight_bracket')
    ph_tier=m.addVars([(j,r,k,l,h,t[0]) for j,r,k in JRP for l in L for h in H for t in d['tiers']],vtype=GRB.BINARY,name='tariff')
    parcel_w=m.addVars(JRP,lb=0,name='parcel_weight_g')
    dimension=m.addVars(JRP,lb=0,name='dimensional_weight_g')
    billable=m.addVars(JRP,lb=0,name='billable_g')
    weight_is_max=m.addVars(JRP,vtype=GRB.BINARY,name='weight_is_max')
    # transported parcel weight * chosen service (linearized)
    service_w=m.addVars([(j,r,k,l,h) for j,r,k in JRP for l in L for h in H],lb=0,name='service_weight_g')
    free=m.addVars(J,vtype=GRB.BINARY,name='free_shipping')
    eligible=m.addVars(J,vtype=GRB.BINARY,name='discount_eligible')
    coupon=m.addVars(J,vtype=GRB.BINARY,name='coupon_eligible')
    disc=m.addVars(J,lb=0,name='discount_value')
    T=m.addVar(lb=0,name='makespan_days')
    for i in I:
        m.addConstr(gp.quicksum(x[i,j,r] for j,r in JR)==d['q'][i],name=f'demand_{i}')
        for j,r in JR:
            m.addConstr(x[i,j,r]<=d['stock'][i,j,r]*use_depot[j,r])
            m.addConstr(gp.quicksum(a[i,j,r,k] for k in K)==x[i,j,r])
    if single_source:
        zz=m.addVars(I,J,vtype=GRB.BINARY,name='single_platform')
        for i in I:
            m.addConstr(gp.quicksum(zz[i,j] for j in J)==1)
            for j in J:m.addConstr(gp.quicksum(x[i,j,r] for r in R[j])==d['q'][i]*zz[i,j])
    if fixed_allocation is not None:
        for i in I:
            for j in J:
                m.addConstr(gp.quicksum(x[i,j,r] for r in R[j])==fixed_allocation[i,j])
    for j in J:
        m.addConstr(y[j]<=gp.quicksum(x[i,j,r] for i in I for r in R[j]))
        for r in R[j]:
            m.addConstr(use_depot[j,r]<=y[j]);m.addConstr(use_depot[j,r]<=gp.quicksum(x[i,j,r] for i in I))
            if (not multi_depot and r>0) or (allowed_depots is not None and (j,r) not in allowed_depots):
                m.addConstr(use_depot[j,r]==0)
        gross=gp.quicksum(d['price'][i,j]*x[i,j,r] for i in I for r in R[j])
        U=sum(d['price'][i,j]*min(d['q'][i],sum(d['stock'][i,j,r] for r in R[j])) for i in I)
        # Integer gross in units of currency; exact binary eligibility, including no purchase.
        for flag,limit in ((free[j],d['free'][j]),(eligible[j],d['discount_limit'][j]),(coupon[j],d['coupon_limit'][j])):
            m.addConstr(flag<=y[j]);m.addConstr(gross>=limit*flag)
            m.addConstr(gross<=limit-1+(max(U,limit)+1)*flag)
        # exact percentage discount (not only <=, hence valid in any objective)
        m.addConstr(disc[j]<=d['rate'][j]*gross)
        m.addConstr(disc[j]<=d['rate'][j]*U*eligible[j])
        m.addConstr(disc[j]>=d['rate'][j]*gross-d['rate'][j]*U*(1-eligible[j]))
    max_w=max(d['box_w'].values())
    max_billable=max(high for _,_,high in d['tiers'])
    bigM=max_billable
    for j,r,k in JRP:
        w=gp.quicksum(d['weight'][i]*a[i,j,r,k] for i in I)
        vol=gp.quicksum(d['volume'][i]*a[i,j,r,k] for i in I)
        m.addConstr(parcel_w[j,r,k]==w)
        m.addConstr(gp.quicksum(box[j,r,k,b] for b in B)==pack[j,r,k])
        m.addConstr(w<=gp.quicksum(d['box_w'][b]*box[j,r,k,b] for b in B))
        m.addConstr(vol<=gp.quicksum(d['box_v'][b]*box[j,r,k,b] for b in B))
        m.addConstr(gp.quicksum(a[i,j,r,k] for i in I)>=pack[j,r,k])
        m.addConstr(pack[j,r,k]<=use_depot[j,r])
        if k>0:m.addConstr(pack[j,r,k]<=pack[j,r,k-1])
        if not packaging:
            # no choice of box type: force largest box for all parcels
            for b in B:
                if b!='large':m.addConstr(box[j,r,k,b]==0)
        m.addConstr(dimension[j,r,k]==gp.quicksum(d['box_dim'][b]*box[j,r,k,b] for b in B))
        # billable = max(actual mass, dimensional weight); exact even when objective is carbon.
        m.addConstr(billable[j,r,k]>=parcel_w[j,r,k])
        m.addConstr(billable[j,r,k]>=dimension[j,r,k])
        m.addConstr(billable[j,r,k]<=parcel_w[j,r,k]+bigM*(1-weight_is_max[j,r,k]))
        m.addConstr(billable[j,r,k]<=dimension[j,r,k]+bigM*weight_is_max[j,r,k])
        m.addConstr(billable[j,r,k]<=max_billable*pack[j,r,k])
        m.addConstr(gp.quicksum(tier[j,r,k,name] for name,low,high in d['tiers'])==pack[j,r,k])
        for name,low,high in d['tiers']:
            m.addConstr(billable[j,r,k]>=low*tier[j,r,k,name])
            m.addConstr(billable[j,r,k]<=high+max_billable*(1-tier[j,r,k,name]))
        m.addConstr(gp.quicksum(assign[j,r,k,l] for l in L)==pack[j,r,k])
        for l in L:
            m.addConstr(assign[j,r,k,l]<=shipment[j,r,l])
            for h in H:
                v=ph[j,r,k,l,h]
                m.addConstr(v<=assign[j,r,k,l]);m.addConstr(v<=svc[j,r,l,h])
                m.addConstr(v>=assign[j,r,k,l]+svc[j,r,l,h]-1)
                sw=service_w[j,r,k,l,h]
                m.addConstr(sw<=parcel_w[j,r,k]);m.addConstr(sw<=max_w*v)
                m.addConstr(sw>=parcel_w[j,r,k]-max_w*(1-v))
                for name,low,high in d['tiers']:
                    z=ph_tier[j,r,k,l,h,name]
                    m.addConstr(z<=v);m.addConstr(z<=tier[j,r,k,name])
                    m.addConstr(z>=v+tier[j,r,k,name]-1)
    for j,r,l in JRS:
        m.addConstr(gp.quicksum(svc[j,r,l,h] for h in H)==shipment[j,r,l])
        m.addConstr(shipment[j,r,l]<=gp.quicksum(assign[j,r,k,l] for k in K))
        m.addConstr(gp.quicksum(assign[j,r,k,l] for k in K)<=d['shipment_capacity']*shipment[j,r,l])
        if l>0:m.addConstr(shipment[j,r,l]<=shipment[j,r,l-1])
        for h in H:m.addConstr(T>=d['days'][j,r,h]*svc[j,r,l,h])
    product=gp.quicksum(d['price'][i,j]*x[i,j,r] for i in I for j,r in JR)
    shipping=gp.quicksum(d['base_fee'][j]*(y[j]-free[j]) for j in J)
    discounts=gp.quicksum(disc[j]+d['fixed_coupon'][j]*coupon[j] for j in J)
    packing=gp.quicksum(d['box_fee'][b]*box[j,r,k,b] for j,r,k in JRP for b in B)
    ship_cost=gp.quicksum(d['ship_fee'][h]*svc[j,r,l,h] for j,r,l in JRS for h in H)
    tariff=gp.quicksum(d['tier_fee'][h,name]*ph_tier[j,r,k,l,h,name]
         for j,r,k in JRP for l in L for h in H for name,_,_ in d['tiers'])
    cost=product+shipping-discounts+packing+ship_cost+tariff
    packaging_carbon=gp.quicksum(d['box_carbon'][b]*box[j,r,k,b] for j,r,k in JRP for b in B)
    if 'linehaul_dist' in d:
        transport_carbon=gp.quicksum(
            (d['linehaul_dist'][j,r]*d['linehaul_kg_km_factor']
             + d['urban_dist'][j,r]*d['lastmile_kg_km_factor'])
            * service_w[j,r,k,l,h]/1000
            for j,r,k in JRP for l in L for h in H)
    else:
        transport_carbon=(gp.quicksum(d['dist'][j,r]*d['ship_km'][h]*svc[j,r,l,h] for j,r,l in JRS for h in H)
           + gp.quicksum(d['dist'][j,r]*d['kg_km'][h]*service_w[j,r,k,l,h]/1000
                         for j,r,k in JRP for l in L for h in H))
    carbon=packaging_carbon+transport_carbon
    vars_=locals(); vars_.update({'cost':cost,'carbon':carbon,'packaging_carbon':packaging_carbon,
                                  'transport_carbon':transport_carbon,'T':T,'JR':JR,'JRP':JRP,'JRS':JRS})
    return m,vars_


def solve(d,scenario,obj='cost',*,cost_cap=None,carbon_cap=None,days_cap=None,
          fixed_allocation=None,single_source=False,multi_depot=True,packaging=True,
          seconds=60,secondary='carbon',details=False,allowed_depots=None):
    m,v=build_model(d,fixed_allocation=fixed_allocation,single_source=single_source,
                    multi_depot=multi_depot,packaging=packaging,allowed_depots=allowed_depots)
    if cost_cap is not None:m.addConstr(v['cost']<=cost_cap+1e-5)
    if carbon_cap is not None:m.addConstr(v['carbon']<=carbon_cap+1e-7)
    if days_cap is not None:m.addConstr(v['T']<=days_cap)
    objs={'cost':v['cost'],'carbon':v['carbon'],'time':v['T']}
    m.Params.TimeLimit=seconds;m.Params.MIPGap=0
    m.setObjective(objs[obj],GRB.MINIMIZE);m.optimize()
    m.update()
    result=dict(scenario=scenario,status=m.Status,solutions=m.SolCount,runtime_s=m.Runtime,
                gap=None,objective=obj,secondary=secondary,cost=None,co2_kg=None,days=None,
                packaging_co2=None,transport_co2=None,platforms=None,warehouses=None,
                parcels=None,shipments=None,cap_cost=cost_cap,cap_carbon=carbon_cap,cap_days=days_cap,
                n=len(d['I']),m=len(d['J']),seed=d['seed'],n_variables=m.NumVars,n_constraints=m.NumConstrs,
                primary_runtime_s=None,secondary_runtime_s=None,audit_ok=None,audit_issues=None)
    if not m.SolCount:return result
    first=m.ObjVal
    result['primary_runtime_s']=m.Runtime
    result['primary_status']=m.Status
    result['primary_bestbound']=m.ObjBound;result['primary_gap']=m.MIPGap
    if secondary and m.Status==GRB.OPTIMAL and secondary!=obj:
        # lexicographic tie-break, no systematic relaxation beyond numeric tolerance
        tolerance=max(1e-6,1e-7*abs(first))
        m.addConstr(objs[obj]<=first+tolerance)
        m.setObjective(objs[secondary],GRB.MINIMIZE);m.optimize()
        result['secondary_runtime_s']=m.Runtime
    if not m.SolCount:return result
    result.update(status=m.Status,gap=m.MIPGap if m.Status in (GRB.OPTIMAL,GRB.TIME_LIMIT) else None,
      cost=v['cost'].getValue(),co2_kg=v['carbon'].getValue(),days=v['T'].X,
      packaging_co2=v['packaging_carbon'].getValue(),transport_co2=v['transport_carbon'].getValue(),
      platforms=sum(round(v['y'][j].X) for j in d['J']),
      warehouses=sum(round(v['use_depot'][j,r].X) for j,r in v['JR']),
      parcels=sum(round(v['pack'][j,r,k].X) for j,r,k in v['JRP']),
      shipments=sum(round(v['shipment'][j,r,l].X) for j,r,l in v['JRS']))
    result['selected_depots']={(j,r) for j,r in v['JR'] if v['use_depot'][j,r].X>.5}
    result['allocation']={(i,j):sum(round(v['x'][i,j,r].X) for r in d['R'][j]) for i in d['I'] for j in d['J']}
    result['_detail'] = extract_detail(d,v,scenario)
    issues=audit_solution(d,result)
    result['audit_ok']=len(issues)==0
    result['audit_issues']=' | '.join(issues[:12])
    if details:
        print(f"{scenario}: status={result['status']} cost={result['cost']:.2f} carbon={result['co2_kg']:.4f} "
              f"days={result['days']:.2f}, platforms={result['platforms']}, depots={result['warehouses']}, "
              f"parcels={result['parcels']}, shipments={result['shipments']} runtime={m.Runtime:.2f}s")
        for j,r in v['JR']:
            if v['use_depot'][j,r].X<.5:continue
            items=[(i,round(v['x'][i,j,r].X)) for i in d['I'] if v['x'][i,j,r].X>.5]
            print(f" platform {j} / depot {r} ({d['dist'][j,r]:.1f} km): {items}")
            for k in d['K']:
                if v['pack'][j,r,k].X<.5:continue
                b=next(b for b in d['B'] if v['box'][j,r,k,b].X>.5)
                ll=next(l for l in d['L'] if v['assign'][j,r,k,l].X>.5)
                h=next(h for h in d['H'] if v['svc'][j,r,ll,h].X>.5)
                content=[(i,round(v['a'][i,j,r,k].X)) for i in d['I'] if v['a'][i,j,r,k].X>.5]
                print(f'  parcel {k} box={b}, mass={v["parcel_w"][j,r,k].X:.0f}g, '
                      f'billable={v["billable"][j,r,k].X:.0f}g, shipment={ll}, service={h}, contents={content}')
    return result



def extract_detail(d,v,scenario):
    """Flat rows for independent auditing; each reported quantity comes from solver variables."""
    out={'items':[],'parcels':[],'shipments':[],'stores':[]}
    for j in d['J']:
        if v['y'][j].X<.5:continue
        subtotal=sum(d['price'][i,j]*v['x'][i,j,r].X for i in d['I'] for r in d['R'][j])
        out['stores'].append(dict(scenario=scenario,platform=j,subtotal=subtotal,
          threshold_free=d['free'][j],free=int(round(v['free'][j].X)),
          threshold_discount=d['discount_limit'][j],discount_eligible=int(round(v['eligible'][j].X)),
          discount=v['disc'][j].X,coupon=int(round(v['coupon'][j].X)),
          coupon_amount=d['fixed_coupon'][j]*round(v['coupon'][j].X)))
        for r in d['R'][j]:
            if v['use_depot'][j,r].X<.5:continue
            for i in d['I']:
                n=round(v['x'][i,j,r].X)
                if n:out['items'].append(dict(scenario=scenario,platform=j,depot=r,item=i,qty=n,
                    unit_price=d['price'][i,j],stock=d['stock'][i,j,r],distance_km=d['dist'][j,r]))
            for l in d['L']:
                if v['shipment'][j,r,l].X<.5:continue
                h=next(h for h in d['H'] if v['svc'][j,r,l,h].X>.5)
                shipment_parcels=[k for k in d['K'] if v['assign'][j,r,k,l].X>.5]
                mass=sum(v['parcel_w'][j,r,k].X for k in shipment_parcels)
                if 'linehaul_dist' in d:
                    transport_fixed=0.0
                    transport_mass=(d['linehaul_dist'][j,r]*d['linehaul_kg_km_factor']
                       + d['urban_dist'][j,r]*d['lastmile_kg_km_factor'])*mass/1000
                else:
                    transport_fixed=d['dist'][j,r]*d['ship_km'][h]
                    transport_mass=d['dist'][j,r]*d['kg_km'][h]*mass/1000
                out['shipments'].append(dict(scenario=scenario,platform=j,depot=r,shipment=l,service=h,
                   parcel_count=len(shipment_parcels),weight_g=mass,distance_km=d['dist'][j,r],
                   delivery_days=d['days'][j,r,h],transport_fixed_kg=transport_fixed,
                   transport_weight_kg=transport_mass,transport_total_kg=transport_fixed+transport_mass))
            for k in d['K']:
                if v['pack'][j,r,k].X<.5:continue
                b=next(b for b in d['B'] if v['box'][j,r,k,b].X>.5)
                l=next(l for l in d['L'] if v['assign'][j,r,k,l].X>.5)
                h=next(h for h in d['H'] if v['svc'][j,r,l,h].X>.5)
                t=next(name for name,_,_ in d['tiers'] if v['tier'][j,r,k,name].X>.5)
                contents={str(i):round(v['a'][i,j,r,k].X) for i in d['I'] if v['a'][i,j,r,k].X>.5}
                out['parcels'].append(dict(scenario=scenario,platform=j,depot=r,parcel=k,
                  shipment=l,service=h,box=b,weight_g=v['parcel_w'][j,r,k].X,
                  volume_cm3=sum(d['volume'][i]*v['a'][i,j,r,k].X for i in d['I']),
                  dimensional_g=v['dimension'][j,r,k].X,billable_g=v['billable'][j,r,k].X,
                  tariff_tier=t,box_fee=d['box_fee'][b],packaging_co2=d['box_carbon'][b],
                  contents=json.dumps(contents,sort_keys=True)))
    return out



def audit_solution(d, result, tol=1e-4):
    """Independently reconstruct physical and accounting totals from exported rows.

    It catches inconsistent numerical/export logic but does NOT prove all MILP
    constraints or the scientific validity of synthetic carbon factors.
    """
    det=result.get('_detail') or {}
    items=det.get('items',[]); parcels=det.get('parcels',[])
    ships=det.get('shipments',[]); stores=det.get('stores',[])
    issues=[]
    def check(label,a,b,epsilon=tol):
        if abs(float(a)-float(b))>epsilon:issues.append(f'{label}: {a} != {b}')
    for i in d['I']:
        check(f'demand item={i}',sum(r['qty'] for r in items if r['item']==i),d['q'][i])
    for row in items:
        if row['qty']>d['stock'][row['item'],row['platform'],row['depot']]:
            issues.append(f'stock item={row["item"]} depot={row["depot"]}')
    assigned={}
    for row in parcels:
        k=(row['platform'],row['depot'],row['parcel'])
        contents=json.loads(row['contents'])
        check(f'parcel_mass {k}',sum(d['weight'][int(i)]*qty for i,qty in contents.items()),row['weight_g'])
        check(f'parcel_volume {k}',sum(d['volume'][int(i)]*qty for i,qty in contents.items()),row['volume_cm3'])
        if row['weight_g']>d['box_w'][row['box']]+tol or row['volume_cm3']>d['box_v'][row['box']]+tol:
            issues.append(f'box_capacity {k}')
        check(f'billable {k}',row['billable_g'],max(row['weight_g'],row['dimensional_g']))
        tier_matches=[name for name,lo,hi in d['tiers'] if lo-tol<=row['billable_g']<=hi+tol]
        if row['tariff_tier'] not in tier_matches:issues.append(f'tariff {k}')
        for i,qty in contents.items():
            key=(int(i),row['platform'],row['depot'])
            assigned[key]=assigned.get(key,0)+qty
    for row in items:
        k=(row['item'],row['platform'],row['depot'])
        check(f'allocation {k}',assigned.get(k,0),row['qty'])
    for ship in ships:
        selected=[p for p in parcels if (p['platform'],p['depot'],p['shipment'])==(ship['platform'],ship['depot'],ship['shipment'])]
        check('shipment parcels',len(selected),ship['parcel_count'])
        check('shipment mass',sum(p['weight_g'] for p in selected),ship['weight_g'])
        if ship['parcel_count']>d['shipment_capacity']:issues.append('shipment_capacity')
        if any(p['service']!=ship['service'] for p in selected):issues.append('shipment_service')
    check('parcel_count',len(parcels),result['parcels'])
    check('shipment_count',len(ships),result['shipments'])
    check('warehouse_count',len({(r['platform'],r['depot']) for r in items}),result['warehouses'])
    check('store_count',len(stores),result['platforms'])
    check('packaging_co2',sum(d['box_carbon'][p['box']] for p in parcels),result['packaging_co2'])
    check('transport_co2',sum(s['transport_total_kg'] for s in ships),result['transport_co2'])
    check('total_co2',result['transport_co2']+result['packaging_co2'],result['co2_kg'])
    purchase=sum(r['qty']*r['unit_price'] for r in items)
    base_fees=sum(d['base_fee'][r['platform']]*(1-r['free']) for r in stores)
    discounts=sum(r['discount']+r['coupon_amount'] for r in stores)
    packaging_fee=sum(p['box_fee'] for p in parcels)
    shipment_fee=sum(d['ship_fee'][s['service']] for s in ships)
    tariff=sum(d['tier_fee'][p['service'],p['tariff_tier']] for p in parcels)
    check('total_cost',purchase+base_fees-discounts+packaging_fee+shipment_fee+tariff,result['cost'])
    for row in stores:
        j=row['platform'];gross=row['subtotal']
        check(f'free {j}',row['free'],int(gross+tol>=d['free'][j]))
        check(f'discount_eligible {j}',row['discount_eligible'],int(gross+tol>=d['discount_limit'][j]))
        check(f'discount_amount {j}',row['discount'],d['rate'][j]*gross*row['discount_eligible'])
        check(f'coupon_eligible {j}',row['coupon'],int(gross+tol>=d['coupon_limit'][j]))
    if ships and result['days']+0.01<max(s['delivery_days'] for s in ships):
        issues.append('makespan below shipment delivery time')
    return issues


def controlled_instance(kind,seed=11):
    """Designed to ACTIVATE a mechanism, not to predetermine objective outcomes."""
    if kind=='depot':
        d=generate_instance(n=5,m=2,depots_per_platform=2,seed=seed,parcel_slots=4,shipment_slots=3)
        for i in d['I']:
            for r in d['R'][0]:d['stock'][i,0,r]=d['q'][i]
            for r in d['R'][1]:d['stock'][i,1,r]=d['q'][i]
            d['price'][i,0]=max(1,int(d['market'][i]*.9))
            d['price'][i,1]=int(d['market'][i]*1.15)
        d['dist'][0,0]=320.;d['dist'][0,1]=35.;d['dist'][1,0]=240.;d['dist'][1,1]=140.
        for j,r in [(j,r) for j in d['J'] for r in d['R'][j]]:
            for h in d['H']:
                d['days'][j,r,h]=max(1,math.ceil(d['dist'][j,r]/230))+{'economy':3,'standard':1,'express':0}[h]
    elif kind=='consolidation':
        d=generate_instance(n=4,m=1,depots_per_platform=1,seed=seed,parcel_slots=4,shipment_slots=4)
        for i in d['I']:
            d['q'][i]=1;d['weight'][i]=5000;d['volume'][i]=1600;d['stock'][i,0,0]=1
        d['dist'][0,0]=160.
        for h in d['H']:d['days'][0,0,h]=1+{'economy':3,'standard':1,'express':0}[h]
        d['shipment_capacity']=3
    elif kind=='splittable':
        d=generate_instance(n=3,m=2,depots_per_platform=1,seed=seed,parcel_slots=4,shipment_slots=3)
        for i in d['I']:
            d['q'][i]=4 if i==0 else 1
            d['weight'][i]=700;d['volume'][i]=1000
            for j in d['J']:d['stock'][i,j,0]=d['q'][i]
        d['stock'][0,0,0]=3
        d['price'][0,0]=50;d['price'][0,1]=250
        for i in [1,2]:
            d['price'][i,0]=120;d['price'][i,1]=120
        d['dist'][0,0]=90;d['dist'][1,0]=120
        for j in d['J']:
            for h in d['H']:d['days'][j,0,h]=2+{'economy':3,'standard':1,'express':0}[h]
        # keep promotions neutral in this controlled test
        for j in d['J']:
            d['rate'][j]=0;d['fixed_coupon'][j]=0;d['free'][j]=100000
    elif kind=='integrated':
        d=generate_instance(n=7,m=3,depots_per_platform=2,seed=seed,parcel_slots=5,shipment_slots=4)
    else:raise ValueError(kind)
    d['case']=kind
    return d


def case_experiments(kind,seed,seconds):
    d=controlled_instance(kind,seed)
    cases=[]
    if kind=='depot':
        for multi,lab in [(True,'depot_flexible'),(False,'depot_first_only')]:
            cases.append(solve(d,lab,'carbon',secondary='cost',multi_depot=multi,seconds=seconds))
            cases.append(solve(d,lab+'_cost','cost',secondary='carbon',multi_depot=multi,seconds=seconds))
    elif kind=='consolidation':
        cases.append(solve(d,'consolidation_flexible','cost',secondary='carbon',seconds=seconds))
        alt=dict(d);alt['shipment_capacity']=1
        cases.append(solve(alt,'no_consolidation','cost',secondary='carbon',seconds=seconds))
        cases.append(solve(d,'consolidation_min_carbon','carbon',secondary='cost',seconds=seconds))
        cases.append(solve(alt,'no_consolidation_min_carbon','carbon',secondary='cost',seconds=seconds))
    elif kind=='splittable':
        for flag,label in [(False,'splittable'),(True,'single_source')]:
            cases.append(solve(d,label,'cost',secondary='carbon',single_source=flag,seconds=seconds))
    elif kind=='integrated':
        base=solve(d,'integrated_base','cost',secondary='carbon',seconds=seconds)
        cases.append(base)
        if base.get('cost') is not None and base.get('primary_gap',1)<1e-5:
            cap=base['cost']*1.1
            cases.append(solve(d,'integrated_joint','carbon',cost_cap=cap,secondary='cost',seconds=seconds))
            cases.append(solve(d,'integrated_fixed_platform','carbon',cost_cap=cap,secondary='cost',
                              fixed_allocation=base['allocation'],seconds=seconds))
            cases.append(solve(d,'integrated_fixed_depot','carbon',cost_cap=cap,secondary='cost',
                              allowed_depots=base['selected_depots'],seconds=seconds))
    return cases

def export(rows,path):
    keys=['scenario','n','m','seed','status','solutions','runtime_s','primary_gap','gap',
          'cost','co2_kg','days','transport_co2','packaging_co2','platforms',
          'warehouses','parcels','shipments','objective','secondary','cap_cost','cap_carbon','cap_days',
          'primary_status','primary_runtime_s','secondary_runtime_s','n_variables','n_constraints','audit_ok','audit_issues']
    with open(path,'w',newline='',encoding='utf8') as f:
        w=csv.DictWriter(f,fieldnames=keys,extrasaction='ignore');w.writeheader();w.writerows(rows)
    print('Saved:',path)
    for kind in ('stores','items','parcels','shipments'):
        flat=[z for r in rows for z in r.get('_detail',{}).get(kind,[])]
        if not flat:continue
        detail_path=Path(path).with_name(Path(path).stem+'_'+kind+'.csv')
        with open(detail_path,'w',newline='',encoding='utf8') as f:
            writer=csv.DictWriter(f,fieldnames=list(flat[0]),extrasaction='ignore')
            writer.writeheader();writer.writerows(flat)
        print('Saved:',detail_path)


def nondominated(rows,tol=1e-5):
    feasible=[r for r in rows if r.get('cost') is not None and r.get('primary_gap') is not None and r['primary_gap']<1e-5]
    nd=[]
    for r in feasible:
        a=(r['cost'],r['co2_kg'],r['days'])
        dominated=any(all(x<=y+tol for x,y in zip((s['cost'],s['co2_kg'],s['days']),a))
                      and any(x<y-tol for x,y in zip((s['cost'],s['co2_kg'],s['days']),a)) for s in feasible)
        if not dominated and not any(all(abs(x-y)<=tol for x,y in zip(a,(s['cost'],s['co2_kg'],s['days']))) for s in nd):nd.append(r)
    return nd


def main():
    pa=argparse.ArgumentParser(description=__doc__)
    pa.add_argument('--mode',choices=['pilot','integration','pareto','scale','cases','validate','multiseed'],default='pilot')
    pa.add_argument('--n',type=int,default=5);pa.add_argument('--m',type=int,default=3)
    pa.add_argument('--depots',type=int,default=2);pa.add_argument('--parcels',type=int,default=3)
    pa.add_argument('--shipments',type=int,default=2);pa.add_argument('--seconds',type=int,default=60)
    pa.add_argument('--seed',type=int,default=11);pa.add_argument('--epsilon-levels',type=int,default=4)
    pa.add_argument('--output',default='results_v05')
    pa.add_argument('--seeds',default='11,23,37',help='Comma-separated integer seeds for multiseed')
    pa.add_argument('--sizes',default='5x3,10x3,20x5,40x5',help='Comma-separated n x platform pairs for scale')
    args=pa.parse_args(); out=Path(args.output);out.mkdir(parents=True,exist_ok=True)
    def gen(n,m):return generate_instance(n,m,args.depots,args.seed,args.parcels,args.shipments)
    if args.mode=='validate':
        reports=[]
        for kind in ('depot','consolidation','splittable','integrated'):
            reports.extend(case_experiments(kind,args.seed,args.seconds))
        export(reports,out/'validation.csv')
        print('Audit failures:',sum(r.get('audit_ok') is False for r in reports))
        return
    if args.mode=='multiseed':
        seeds=[int(v.strip()) for v in args.seeds.split(',') if v.strip()]
        reports=[]
        for seed in seeds:
            for kind in ('depot','consolidation','splittable','integrated'):
                cases=case_experiments(kind,seed,args.seconds)
                for row in cases:row['scenario']=f"s{seed}_{row['scenario']}"
                reports.extend(cases)
        export(reports,out/'multiseed.csv')
        return
    if args.mode=='cases':
        allrows=[]
        for kind in ('depot','consolidation','splittable','integrated'):
            print('Running controlled case:',kind)
            rows=case_experiments(kind,args.seed,args.seconds)
            export(rows,out/('case_'+kind+'.csv'))
            allrows.extend(rows)
        export(allrows,out/'cases_summary.csv')
        return
    if args.mode=='scale':
        rows=[]
        for n,m in [tuple(map(int,pair.strip().lower().split('x'))) for pair in args.sizes.split(',') if pair.strip()]:
            d=gen(n,m)
            for obj in ('cost','carbon','time'):
                rows.append(solve(d,f'scale_{n}_{m}_{obj}',obj,secondary='cost' if obj!='cost' else 'carbon',seconds=args.seconds))
        export(rows,out/'scale.csv');return
    d=gen(args.n,args.m)
    serial={'customer':d['customer'],'warehouse_coords':{str(k):v for k,v in d['coords'].items()},
            'distances_km':{str(k):v for k,v in d['dist'].items()},'seed':args.seed,
            'note':'Synthetic warehouse coordinates; distances are aerial*1.23'}
    (out/'instance_metadata.json').write_text(json.dumps(serial,indent=2),encoding='utf8')
    print(f"v0.5 n={args.n}, platforms={args.m}, depots/platform={args.depots}, "
          f"max parcels/depot={args.parcels}, max shipments/depot={args.shipments}")
    base=[solve(d,'min_cost','cost',secondary='carbon',seconds=args.seconds,details=True),
          solve(d,'min_carbon','carbon',secondary='cost',seconds=args.seconds,details=True),
          solve(d,'min_time','time',secondary='cost',seconds=args.seconds,details=True)]
    if args.mode=='pilot':export(base,out/'pilot.csv');return
    if not all(x.get('primary_gap') is not None and x['primary_gap']<1e-5 for x in base):
        print('Base solves not proven optimal; skipping comparisons.');export(base,out/'base.csv');return
    rows=base[:]
    if args.mode=='integration':
        for p in (.02,.05,.10,.20):
            cap=base[0]['cost']*(1+p)
            rows.append(solve(d,f'integrated_{p:.2f}','carbon',cost_cap=cap,seconds=args.seconds,secondary='cost'))
            rows.append(solve(d,f'fixed_platform_allocation_{p:.2f}','carbon',cost_cap=cap,
                              fixed_allocation=base[0]['allocation'],seconds=args.seconds,secondary='cost'))
            rows.append(solve(d,f'fixed_one_depot_{p:.2f}','carbon',cost_cap=cap,
                              allowed_depots=base[0]['selected_depots'],seconds=args.seconds,secondary='cost'))
        rows.append(solve(d,'single_source','cost',single_source=True,seconds=args.seconds))
        export(rows,out/'integration.csv');return
    if args.mode=='pareto':
        levels=max(2,args.epsilon_levels)
        # Cover up to maximum ideal-point carbon; not necessarily full attainable carbon range.
        lo=base[1]['co2_kg'];hi=max(x['co2_kg'] for x in base)
        caps=sorted(set(round(lo+(hi-lo)*t/(levels-1),7) for t in range(levels)))
        deadlines=sorted(set(d['days'].values()))
        for cap in caps:
            for t in deadlines:
                rows.append(solve(d,f'eps_{cap:.5f}_day_{t}','cost',carbon_cap=cap+1e-6,
                                  days_cap=t,secondary='carbon',seconds=args.seconds))
        export(rows,out/'pareto_all.csv');export(nondominated(rows),out/'pareto_nondominated.csv')

if __name__=='__main__':main()
