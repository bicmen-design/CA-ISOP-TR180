"""Full solution export + independent re-evaluation.

decode_full(P, src)   builds an explicit solution from a source assignment: parcels (box type and contents,
                      packed exactly by MIP per depot), shipments (<= shipment capacity parcels each) and the
                      service of every shipment (fastest; ties -> cheapest fee).
recompute(d, sol)     re-checks every constraint and recomputes (cost, carbon, days) from the model's
                      definitions, without using the NSGA-II code. Raises AssertionError on any violation.

The JSON written by to_payload() is the format audit_gurobi.py expects (same as the v0.9 audit script).
"""
from packing import pack_exact


def fastest_service(d, j, r):
    return min(d['H'], key=lambda h: (d['days'][j, r, h], d['ship_fee'][h]))


def decode_full(P, src, time_limit=30):
    d = P.d
    by = {}
    for p, s in enumerate(src):
        by.setdefault(s, []).append(P.units[p])
    parcels, shipments = [], []
    cap = d['shipment_capacity']
    for s in sorted(by):
        j, r = P.S[s]
        res = pack_exact(d, by[s], P.K, time_limit=time_limit)
        if res[0] is None:
            return dict(feasible=False, reason=f'no packing found for depot {(j, r)}')
        bins = sorted(res[1], key=lambda b: -d['box_carbon'][b[0]])
        h = fastest_service(d, j, r)
        for k, (box, content) in enumerate(bins):
            l = k // cap
            items = [i for i, q in sorted(content.items()) for _ in range(q)]
            parcels.append(dict(platform=j, depot=r, parcel=k, box=box, shipment=l, items=items))
        for l in range((len(bins) + cap - 1) // cap):
            shipments.append(dict(platform=j, depot=r, shipment=l, service=h))
    return dict(feasible=True, parcels=parcels, shipments=shipments)


def recompute(d, sol):
    """Independent check of a decoded solution. Returns (cost, carbon, days)."""
    assert sol['feasible']
    bought = {}
    gross = {}
    for pc in sol['parcels']:
        j, r = pc['platform'], pc['depot']
        for i in pc['items']:
            bought[i, j, r] = bought.get((i, j, r), 0) + 1
            gross[j] = gross.get(j, 0.0) + d['price'][i, j]
    for i in d['I']:
        assert sum(v for (ii, _, _), v in bought.items() if ii == i) == d['q'][i], f'demand of item {i}'
    for (i, j, r), v in bought.items():
        assert v <= d['stock'][i, j, r], f'stock of item {i} at {(j, r)}'
    svc = {(s['platform'], s['depot'], s['shipment']): s['service'] for s in sol['shipments']}
    per_depot, per_ship = {}, {}
    packing_cost = tariff = 0.0
    carbon = 0.0
    for pc in sol['parcels']:
        j, r, k, b, l = pc['platform'], pc['depot'], pc['parcel'], pc['box'], pc['shipment']
        w = sum(d['weight'][i] for i in pc['items']); v = sum(d['volume'][i] for i in pc['items'])
        assert pc['items'] and w <= d['box_w'][b] and v <= d['box_v'][b], f'box capacity {(j, r, k)}'
        assert 0 <= k < len(d['K']) and 0 <= l < len(d['L']), f'slot index {(j, r, k, l)}'
        assert (j, r, l) in svc, f'shipment of parcel {(j, r, k)} missing'
        per_depot.setdefault((j, r), []).append(k)
        per_ship[j, r, l] = per_ship.get((j, r, l), 0) + 1
        h = svc[j, r, l]
        billable = max(w, d['box_dim'][b])
        tier = next(name for name, lo, hi in d['tiers'] if lo <= billable <= hi)
        packing_cost += d['box_fee'][b]
        tariff += d['tier_fee'][h, tier]
        carbon += d['box_carbon'][b]
        carbon += (d['linehaul_dist'][j, r] * d['linehaul_kg_km_factor'] +
                   d['urban_dist'][j, r] * d['lastmile_kg_km_factor']) * w / 1000
    for key, ks in per_depot.items():
        assert sorted(ks) == list(range(len(ks))), f'parcel ids of depot {key} not contiguous'
    for key, n in per_ship.items():
        assert n <= d['shipment_capacity'], f'shipment capacity {key}'
    ship_cost = sum(d['ship_fee'][h] for h in svc.values())
    days = max(d['days'][j, r, h] for (j, r, _), h in svc.items())
    cost = 0.0
    for j, g in gross.items():
        cost += g
        if g < d['free'][j]:
            cost += d['base_fee'][j]
        if g >= d['discount_limit'][j]:
            cost -= d['rate'][j] * g
        if g >= d['coupon_limit'][j]:
            cost -= d['fixed_coupon'][j]
    cost += packing_cost + ship_cost + tariff
    return cost, carbon, float(days)


def to_payload(instance, seed, src, decoded, fitness, search_fitness):
    return dict(instance=instance, seed=seed, fitness=list(fitness), search_fitness=list(search_fitness),
                source_assignment=list(src), decoded=decoded)
