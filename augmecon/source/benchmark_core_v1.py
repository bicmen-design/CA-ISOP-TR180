"""Türkiye Geo-Shopping Benchmark v1.0 (Python 3.9+, standard library only).

All numerical assumptions are tagged. This generator intentionally does NOT claim
unverified city-level distances, product prices, carbon factors or platform terms
are measured data. Use --road-csv and --tariff-csv for audited actual data.

Generated dictionaries are compatible with integrated_shopping_v05.build_model(d).
"""
from __future__ import annotations
import argparse, csv, json, math, random, hashlib
from datetime import date
from pathlib import Path
from collections import defaultdict

CUSTOMER_CITY = 'Eskisehir'
# Approximate CITY CENTER coordinates, not operational warehouse locations.
CITY_CENTERS = {
 'Eskisehir':(39.7767,30.5206), 'Ankara':(39.9334,32.8597),
 'Bursa':(40.1885,29.0610), 'Istanbul':(41.0082,28.9784),
 'Izmir':(38.4237,27.1428), 'Antalya':(36.8969,30.7133),
 'Trabzon':(41.0027,39.7168), 'Diyarbakir':(37.9144,40.2306)
}
CATEGORIES={
 # (reference price TL range, unit mass g, unit packed volume cm3); all scenario assumptions.
 'stationery':((65,700),(70,1100),(100,3000)),
 'clothing':((180,2300),(120,1600),(900,9500)),
 'electronics':((350,4800),(120,2100),(450,6500)),
 'home':((180,3200),(250,3000),(900,9500)),
 'personal_care':((90,1200),(90,1300),(150,2800))
}
SCENARIOS={
 'near':{'Eskisehir':6,'Ankara':5,'Bursa':5,'Istanbul':3,'Izmir':2,'Antalya':1,'Trabzon':1,'Diyarbakir':1},
 'mixed':{'Eskisehir':2,'Ankara':4,'Bursa':3,'Istanbul':5,'Izmir':3,'Antalya':2,'Trabzon':1,'Diyarbakir':1},
 'far':{'Eskisehir':1,'Ankara':1,'Bursa':1,'Istanbul':3,'Izmir':4,'Antalya':4,'Trabzon':4,'Diyarbakir':4}
}
SOURCES={
 'S01':{'kind':'official_context','name':'2025 Turkiye E-Commerce Outlook','publisher':'Republic of Turkiye Ministry of Trade','url':'https://icticaret.ticaret.gov.tr/haberler/turkiyede-e-ticaretin-gorunumu-raporu-2025-yayinlandi','supports':'category selection, not product prices or weights'},
 'S02':{'kind':'official_road_table','name':'2026 intercity road-distance table (updated 2026-03-03)','publisher':'KGM','url':'https://www.kgm.gov.tr/Sayfalar/KGM/SiteTr/Root/Uzakliklar.aspx','supports':'verified km once values are transcribed into road CSV; not bundled'},
 'S03':{'kind':'official_tariff_reference','name':'PTT tariff page (shows 2026-10-01 rate version)','publisher':'PTT','url':'https://www.ptt.gov.tr/tarifeler','supports':'verified tariff after transcription from the dated official table; not bundled'},
 'S04':{'kind':'methodology','name':'GLEC Framework (aligned with ISO 14083)','publisher':'Smart Freight Centre','url':'https://smartfreightcentre.org/page/glec','supports':'methodological structure only, not synthetic emission factor values'},
 'A01':{'kind':'scenario_assumption','name':'Approximate geographic centroids','supports':'great-circle proxy origins only; not true warehouses'},
 'A02':{'kind':'scenario_assumption','name':'Road detour multiplier 1.25','supports':'simulation fallback only; never present as KGM road km'},
 'A03':{'kind':'scenario_assumption','name':'Product reference price, mass and volume distributions','supports':'synthetic stress tests, pending measurement'},
 'A04':{'kind':'scenario_assumption','name':'Platform price dispersion and campaign rules','supports':'synthetic scenario factors, not observed prices'},
 'A05':{'kind':'scenario_assumption','name':'Transportation and packaging CO2e factors','supports':'inherited from prototype v0.5, not GLEC calibrated'},
 'A06':{'kind':'scenario_assumption','name':'Delivery time and contract tariff approximations','supports':'scenario assumptions pending dated measured carrier quotes'}
}

def great_circle(a,b):
    lat1,lon1,lat2,lon2=map(math.radians,(*a,*b))
    t=math.sin((lat2-lat1)/2)**2+math.cos(lat1)*math.cos(lat2)*math.sin((lon2-lon1)/2)**2
    return 6371.0088*2*math.asin(min(1,math.sqrt(t)))

def load_road(path):
    if not path:return {}
    out={}
    with open(path,encoding='utf-8-sig',newline='') as f:
        for row in csv.DictReader(f):
            if not row.get('km'):continue
            assert row['origin']==CUSTOMER_CITY, 'road CSV origin must be Eskisehir'
            assert row.get('source_url') and row.get('retrieved_on'), 'Road values require URL and retrieved_on date'
            assert row['destination'] in CITY_CENTERS
            km=float(row['km']);assert km>0
            out[row['destination']]={'km':km,'source_url':row['source_url'],'retrieved_on':row['retrieved_on']}
    return out

def load_tariff(path):
    if not path:return {}
    out={}
    with open(path,encoding='utf-8-sig',newline='') as f:
        for row in csv.DictReader(f):
            if not row.get('amount_tl'):continue
            assert row.get('source_url') and row.get('effective_date'), 'Tariff source and effective_date required'
            assert row['service'] in ['economy','standard','express']
            key=(row['service'],row['weight_tier'])
            assert key not in out
            out[key]=(float(row['amount_tl']),row['source_url'],row['effective_date'])
    return out

def write_csv(path, rows, fields):
    path.parent.mkdir(parents=True,exist_ok=True)
    with open(path,'w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields,extrasaction='ignore');w.writeheader();w.writerows(rows)

def make_instance(n,m,seed,geography,road,tariff,depots_per_platform=2,parcel_slots=5,shipment_slots=4):
    assert geography in SCENARIOS and 1<=m and 1<=n
    assert 1<=depots_per_platform<=len(CITY_CENTERS)
    # Build the same dictionary schema used by v0.5 without requiring Gurobi for data generation.
    I=list(range(n));J=list(range(m));R={j:list(range(depots_per_platform)) for j in J}
    K=list(range(parcel_slots));L=list(range(shipment_slots))
    B=['small','medium','large'];H=['economy','standard','express']
    d=dict(I=I,J=J,R=R,K=K,L=L,B=B,H=H,seed=seed,
      coords={},dist={},
      box_w={'small':3000,'medium':6500,'large':13000},
      box_v={'small':6500,'medium':15000,'large':33000},
      box_dim={'small':1400,'medium':3100,'large':6700},
      box_fee={'small':6,'medium':13,'large':24},
      box_carbon={'small':.07,'medium':.14,'large':.28},
      tiers=[('light',1,3000),('regular',3001,7000),('heavy',7001,16000)],
      kg_km={'economy':.000035,'standard':.00005,'express':.000085},
      ship_km={'economy':.00018,'standard':.00025,'express':.00042},
      shipment_capacity=2)
    rng=random.Random(seed*109+17)
    labels=list(SCENARIOS[geography]); weights=list(SCENARIOS[geography].values())
    city_of_depot={}
    locations={}
    distance_meta={}
    for j in d['J']:
        # Unique cities within a platform, overlap across platforms is allowed.
        options=list(zip(labels,weights));used=set()
        for r in d['R'][j]:
            available=[(name,w) for name,w in options if name not in used]
            names=[z[0] for z in available]; probabilities=[z[1] for z in available]
            c=rng.choices(names,weights=probabilities,k=1)[0]
            used.add(c);city_of_depot[(j,r)]=c
            locations[(j,r)]=CITY_CENTERS[c]
            if c==CUSTOMER_CITY:
                # Local depot also has a nonzero last-mile distance; scenario value not measured.
                km=12.0;kind='LOCAL_LAST_MILE_ASSUMPTION';source='A02'
            elif c in road:
                km=road[c]['km'];kind='KGM_VERIFIED_CITY_TO_CITY';source='S02'
            else:
                km=round(1.25*great_circle(CITY_CENTERS[c],CITY_CENTERS[CUSTOMER_CITY]),1)
                kind='HAVERSINE_DETOUR_PROXY';source='A02'
            d['dist'][j,r]=km
            distance_meta[(j,r)]=(kind,source,road[c]['source_url'] if c in road else '',road[c]['retrieved_on'] if c in road else '')
            d['coords'][j,r]=locations[(j,r)]
    categories={};references={};weights_g={};volumes={}
    for i in d['I']:
        cat=rng.choices(list(CATEGORIES),weights=[24,24,20,18,14],k=1)[0]
        (pmin,pmax),(wmin,wmax),(vmin,vmax)=CATEGORIES[cat]
        # Log-uniform prices avoid a concentration of expensive categories at their upper end.
        ref=round(math.exp(rng.uniform(math.log(pmin),math.log(pmax))))
        mass=rng.randint(wmin,wmax)
        volume=rng.randint(vmin,vmax)
        categories[i]=cat;references[i]=ref;weights_g[i]=mass;volumes[i]=volume
    d['q']={i:rng.choices([1,2,3,4,5],weights=[55,24,12,6,3])[0] for i in d['I']}
    d['weight']=weights_g;d['volume']=volumes
    # correlated pricing, platform common effect + SKU-specific variation
    platform_effect={j:rng.uniform(-.08,.10) for j in d['J']}
    d['price']={(i,j):max(1,round(references[i]*(1+platform_effect[j]+rng.uniform(-.15,.15))))
               for i in d['I'] for j in d['J']}
    # warehouse profile: product-specific stock, store-category specialization, local availability
    specialization={(j,r):rng.choice(list(CATEGORIES)) for j in d['J'] for r in d['R'][j]}
    stock={}
    for i in d['I']:
        for j in d['J']:
            for r in d['R'][j]:
                match=specialization[j,r]==categories[i]
                present=rng.random()<(0.75 if match else 0.47)
                stock[i,j,r]=(rng.randint(1,max(2,d['q'][i]+2)) if present else 0)
        # Force a feasible minimum single-source choice for each SKU, while keeping heterogeneous availability.
        j=rng.choice(d['J']);r=rng.choice(d['R'][j]);stock[i,j,r]=max(stock[i,j,r],d['q'][i])
    d['stock']=stock
    # Thresholds are scenario assumptions in TL; not marketplace observations.
    d['free']={j:rng.choice([500,750,1000,1500,2000]) for j in d['J']}
    d['discount_limit']={j:rng.choice([750,1250,1750,2500]) for j in d['J']}
    d['coupon_limit']={j:rng.choice([1000,1500,2500,3500]) for j in d['J']}
    d['rate']={j:rng.choice([.05,.08,.10,.12]) for j in d['J']}
    d['fixed_coupon']={j:rng.choice([0,0,75,150]) for j in d['J']}
    d['base_fee']={j:rng.choice([49,69,89,109]) for j in d['J']}
    # Existing v0.5 separates parcel-tier charge and shipment charge; rates here are
    # CONTRACT SCENARIO assumptions, not PTT tariffs. Public PTT rates must not be
    # added to both terms, as this double counts the same service.
    if tariff:
        expected={(h,t[0]) for h in d['H'] for t in d['tiers']}
        if expected!=set(tariff):raise ValueError('Tariff CSV must contain all 9 service x weight tier entries')
        # Treat imported tariff as full parcel charge; zero extra per-shipment cash charge.
        d['tier_fee']={key:v[0] for key,v in tariff.items()}
        d['ship_fee']={h:0 for h in d['H']}
        tariff_kind='EXTERNAL_DATED_TARIFF_ASSIGNED_TO_PARCELS'
    else:
        # Transparent synthetic contract pricing; not official tariffs.
        d['tier_fee']={('economy','light'):55,('economy','regular'):78,('economy','heavy'):115,
                       ('standard','light'):85,('standard','regular'):120,('standard','heavy'):170,
                       ('express','light'):145,('express','regular'):205,('express','heavy'):290}
        d['ship_fee']={'economy':15,'standard':25,'express':40}
        tariff_kind='SYNTHETIC_CONTRACT_TARIFF'
    # Delivery response is derived from synthetic distance bands; NOT reported carrier SLA.
    d['days']={(j,r,h): max(1, math.ceil(d['dist'][j,r]/400)+{'economy':2,'standard':1,'express':0}[h])
      for j in d['J'] for r in d['R'][j] for h in d['H']}
    # Keep v0.5 emissions inherited, explicitly uncalibrated.
    d['city_of_depot']=city_of_depot;d['category']=categories;d['reference_price']=references
    d['distance_meta']=distance_meta;d['tariff_kind']=tariff_kind
    d['geography']=geography;d['data_version']='TR-GEO-SHOP-v1.0'
    return d

def emit(d,out):
    out.mkdir(parents=True,exist_ok=True)
    fields={
       'products':(['item','category','demand_units','unit_mass_g','unit_volume_cm3','reference_price_tl','mass_source','price_source'],
          [dict(item=i,category=d['category'][i],demand_units=d['q'][i],unit_mass_g=d['weight'][i],unit_volume_cm3=d['volume'][i],reference_price_tl=d['reference_price'][i],mass_source='A03',price_source='A03') for i in d['I']]),
       'platforms':(['platform','free_shipping_threshold_tl','discount_threshold_tl','discount_rate','coupon_threshold_tl','coupon_tl','base_fee_tl','assumption_id'],
          [dict(platform=j,free_shipping_threshold_tl=d['free'][j],discount_threshold_tl=d['discount_limit'][j],discount_rate=d['rate'][j],coupon_threshold_tl=d['coupon_limit'][j],coupon_tl=d['fixed_coupon'][j],base_fee_tl=d['base_fee'][j],assumption_id='A04') for j in d['J']]),
       'depots':(['platform','depot','city','lat_city_center','lon_city_center','distance_km','distance_method','distance_source','distance_source_url','distance_retrieved_on','location_type'],
          [dict(platform=j,depot=r,city=d['city_of_depot'][j,r],lat_city_center=d['coords'][j,r][0],lon_city_center=d['coords'][j,r][1],distance_km=d['dist'][j,r],distance_method=d['distance_meta'][j,r][0],distance_source=d['distance_meta'][j,r][1],distance_source_url=d['distance_meta'][j,r][2],distance_retrieved_on=d['distance_meta'][j,r][3],location_type='CITY_CENTROID_NOT_WAREHOUSE') for j in d['J'] for r in d['R'][j]]),
       'offers':(['item','platform','unit_price_tl','category','source'],
          [dict(item=i,platform=j,unit_price_tl=d['price'][i,j],category=d['category'][i],source='A04') for i in d['I'] for j in d['J']]),
       'stocks':(['item','platform','depot','available_units','source'],
          [dict(item=i,platform=j,depot=r,available_units=d['stock'][i,j,r],source='A04') for i in d['I'] for j in d['J'] for r in d['R'][j]]),
       'delivery':(['platform','depot','service','lead_time_days','distance_km','source'],
          [dict(platform=j,depot=r,service=h,lead_time_days=d['days'][j,r,h],distance_km=d['dist'][j,r],source='A06') for j in d['J'] for r in d['R'][j] for h in d['H']]),
       'tariffs':(['service','weight_tier','minimum_grams','maximum_grams','parcel_charge_tl','extra_shipment_fee_tl','tariff_type','source'],
          [dict(service=h,weight_tier=name,minimum_grams=lo,maximum_grams=hi,parcel_charge_tl=d['tier_fee'][h,name],extra_shipment_fee_tl=d['ship_fee'][h],tariff_type=d['tariff_kind'],source='EXTERNAL_USER_SUPPLIED' if 'EXTERNAL_DATED' in d['tariff_kind'] else 'A06') for h in d['H'] for name,lo,hi in d['tiers']]),
       'carbon_assumptions':(['service','kg_co2e_per_kg_km','kg_co2e_per_shipment_km','factor_status','source'],
          [dict(service=h,kg_co2e_per_kg_km=d['kg_km'][h],kg_co2e_per_shipment_km=d['ship_km'][h],factor_status='UNCALIBRATED',source='A05') for h in d['H']])
    }
    for key,(cols,rows) in fields.items():write_csv(out/(key+'.csv'),rows,cols)
    meta={'benchmark':'TR-GEO-SHOP-v1.0','seed':d['seed'],'n_products':len(d['I']),
          'n_platforms':len(d['J']),'depots_per_platform':len(d['R'][0]),
          'geography':d['geography'],'consumer':'Eskisehir (city centroid; no personal address)',
          'distance_statuses':sorted(set(v[0] for v in d['distance_meta'].values())),
          'tariff_status':d['tariff_kind'],'emission_factors_verified':False,
          'operational_warehouse_locations_verified':False,
          'sources':SOURCES,'generated_files':sorted(key+'.csv' for key in fields)}
    (out/'manifest.json').write_text(json.dumps(meta,ensure_ascii=False,indent=2),encoding='utf-8')
    return meta

def main():
    p=argparse.ArgumentParser()
    p.add_argument('--n',type=int,default=10);p.add_argument('--m',type=int,default=5)
    p.add_argument('--seed',type=int,default=11)
    p.add_argument('--geography',choices=list(SCENARIOS),default='mixed')
    p.add_argument('--depots',type=int,default=2)
    p.add_argument('--parcels',type=int,default=5);p.add_argument('--shipments',type=int,default=4)
    p.add_argument('--road-csv',default=None);p.add_argument('--tariff-csv',default=None)
    p.add_argument('--out',default='turkiye_benchmark_output')
    p.add_argument('--solve',choices=['none','cost','carbon','time'],default='none')
    p.add_argument('--seconds',type=int,default=30)
    args=p.parse_args()
    road=load_road(args.road_csv);tariff=load_tariff(args.tariff_csv)
    d=make_instance(args.n,args.m,args.seed,args.geography,road,tariff,args.depots,args.parcels,args.shipments)
    out=Path(args.out);meta=emit(d,out)
    # Feasibility precheck: every item's demand is available from some single warehouse.
    for i in d['I']:
        assert max(d['stock'][i,j,r] for j in d['J'] for r in d['R'][j])>=d['q'][i]
    if args.solve!='none':
        import integrated_shopping_v05 as baseline
        result=baseline.solve(d,scenario='TR_benchmark_'+args.solve,obj=args.solve,seconds=args.seconds,secondary=None)
        row={k:v for k,v in result.items() if isinstance(v,(str,int,float,bool,type(None)))}
        write_csv(out/'solve_result.csv',[row],list(row))
        print('Gurobi:',row.get('status'),'objective',args.solve,'audit',row.get('audit_ok'))
    print(f"Wrote {out} | {args.n} products, {args.m} platforms, {args.depots} depots/platform, seed {args.seed}")
    print('Distance status:',meta['distance_statuses'],'Tariff status:',meta['tariff_status'])

if __name__=='__main__':main()
