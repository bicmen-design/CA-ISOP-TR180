"""Generate portable CSV problem sets from Türkiye Benchmark v2.1."""
from __future__ import annotations

import csv
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SOURCE = ROOT / "source"
sys.path.insert(0, str(SOURCE))

import turkiye_benchmark_v2 as benchmark

SIZES = [5, 10, 20, 30, 40, 50]
PLATFORM_LEVELS = [3, 5, 10]
DEPOT_LEVELS = [1, 2]
SEEDS = [11, 23, 37, 53, 71]
INSTANCE_BUDGET_SECONDS = {5: 120, 10: 300, 20: 900, 30: 1800, 40: 3600, 50: 7200}
SUBPROBLEM_BUDGET_SECONDS = {5: 10, 10: 25, 20: 75, 30: 150, 40: 300, 50: 600}


def write_csv(path, rows, fields=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = list(rows)
    if fields is None:
        fields = list(rows[0])
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def dimensions(n):
    parcel_slots = min(12, max(4, math.ceil(n / 5) + 2))
    shipment_slots = math.ceil(parcel_slots / 2)
    return parcel_slots, shipment_slots


def serialize_instance(d, out):
    out.mkdir(parents=True, exist_ok=True)
    write_csv(out / "products.csv", (
        {"item": i, "product_id": d["product_record"][i]["product_id"],
         "product_name": d["product_record"][i]["product_name"], "category": d["category"][i],
         "demand_units": d["q"][i], "unit_mass_g": d["weight"][i],
         "unit_volume_cm3": d["volume"][i], "reference_price_tl": d["reference_price"][i],
         "mass_status": d["product_record"][i]["model_mass_status"],
         "volume_status": d["product_record"][i]["model_volume_status"],
         "price_status": d["product_record"][i]["model_price_status"]}
        for i in d["I"]
    ))
    write_csv(out / "offers.csv", (
        {"item": i, "platform": j, "unit_price_tl": d["price"][i, j],
         "availability": "AVAILABLE" if any(d["stock"][i, j, r] > 0 for r in d["R"][j]) else "NOT_AVAILABLE",
         "status": "SYNTHETIC_CALIBRATED_LOGNORMAL_SIGMA_0.06_CLIPPED_0.80_1.25"}
        for i in d["I"] for j in d["J"]
    ))
    write_csv(out / "stocks.csv", (
        {"item": i, "platform": j, "depot": r, "available_units": d["stock"][i, j, r],
         "status": "SYNTHETIC_SCENARIO"}
        for i in d["I"] for j in d["J"] for r in d["R"][j]
    ))
    write_csv(out / "platforms.csv", (
        {"platform": j, "profile_name": d["platform_profile"][j]["name"],
         "base_fee_tl": d["base_fee"][j], "free_shipping_threshold_tl": d["free"][j],
         "discount_threshold_tl": d["discount_limit"][j], "discount_rate": d["rate"][j],
         "coupon_threshold_tl": d["coupon_limit"][j], "coupon_tl": d["fixed_coupon"][j],
         "evidence_source": d["platform_profile"][j]["source"]}
        for j in d["J"]
    ))
    write_csv(out / "depots.csv", (
        {"platform": j, "depot": r, "city": d["city_of_depot"][j, r],
         "distance_km": d["dist"][j, r], "latitude": d["coords"][j, r][0],
         "longitude": d["coords"][j, r][1], "location_type": "CITY_CENTER_NOT_WAREHOUSE",
         "linehaul_distance_km": d["linehaul_dist"][j, r],
         "last_mile_distance_km": d["urban_dist"][j, r],
         "distance_status": d["distance_meta"][j, r][0]}
        for j in d["J"] for r in d["R"][j]
    ))
    write_csv(out / "delivery.csv", (
        {"platform": j, "depot": r, "service": h, "lead_time_days": d["days"][j, r, h]}
        for j in d["J"] for r in d["R"][j] for h in d["H"]
    ))
    write_csv(out / "boxes.csv", (
        {"box": b, "weight_capacity_g": d["box_w"][b], "volume_capacity_cm3": d["box_v"][b],
         "dimensional_weight_g": d["box_dim"][b], "box_fee_tl": d["box_fee"][b],
         "box_carbon_kg": d["box_carbon"][b]}
        for b in d["B"]
    ))
    write_csv(out / "tariffs.csv", (
        {"service": h, "weight_tier": name, "minimum_grams": lo, "maximum_grams": hi,
         "parcel_charge_tl": d["tier_fee"][h, name], "extra_shipment_fee_tl": d["ship_fee"][h],
         "status": "ZERO_NOT_IN_CONSUMER_CHECKOUT_OBJECTIVE"}
        for h in d["H"] for name, lo, hi in d["tiers"]
    ))
    write_csv(out / "carbon.csv", (
        {"service": h, "kg_co2e_per_kg_km": d["kg_km"][h],
         "kg_co2e_per_shipment_km": d["ship_km"][h],
         "linehaul_kg_co2e_per_kg_km": d["linehaul_kg_km_factor"],
         "last_mile_kg_co2e_per_kg_km": d["lastmile_kg_km_factor"],
         "status": "GLEC_V3_EUROPE_SOUTH_AMERICA_WTW_PROXY_NOT_TURKEY_MEASURED"}
        for h in d["H"]
    ))
    config = {
        "schema_version": "AUG-TR-v1",
        "benchmark_version": d["data_version"],
        "seed": d["seed"],
        "geography": d["geography"],
        "n_products": len(d["I"]),
        "n_platforms": len(d["J"]),
        "depots_per_platform": len(d["R"][0]),
        "parcel_slots_per_depot": len(d["K"]),
        "shipment_slots_per_depot": len(d["L"]),
        "shipment_capacity_parcels": d["shipment_capacity"],
        "urban_scenario": d["urban_scenario"],
        "urban_distance_km": d["urban_distance_km"],
        "objective_order": ["cost", "carbon", "time"],
        "augmecon_design": {"primary": "cost", "carbon_levels": 3, "time_levels": 3,
                             "payoff_solves": 3, "grid_solves": 9},
        "time_budget": {"instance_seconds": INSTANCE_BUDGET_SECONDS[len(d["I"])],
                         "subproblem_seconds": SUBPROBLEM_BUDGET_SECONDS[len(d["I"])]},
        "data_limitations": {
            "stocks": "synthetic",
            "cross_platform_prices": "observed-reference anchored lognormal scenarios; sigma=.06; clipped [.80,1.25]",
            "delivery_times": "synthetic distance-band rule",
            "carbon_factors": "linehaul and last-mile WTW proxies separated; not Turkey-measured",
            "kgm_distances": "conversation-transcribed; original workbook absent",
            "urban_distance": "derived from six user-captured Google Maps routes"
        }
    }
    (out / "instance.json").write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")


def main():
    root = ROOT / "problem_sets_fixed_180"
    catalog = []
    for n in SIZES:
        k, l = dimensions(n)
        for m in PLATFORM_LEVELS:
            for depots in DEPOT_LEVELS:
                for seed in SEEDS:
                    name = f"tr_n{n:02d}_m{m:02d}_r{depots}_k{k}_l{l}_s{seed}"
                    d = benchmark.make_instance(n=n, m=m, seed=seed, geography="mixed",
                                                depots_per_platform=depots, parcel_slots=k,
                                                shipment_slots=l, urban_scenario="base")
                    benchmark.validate_instance(d)
                    serialize_instance(d, root / name)
                    catalog.append({"instance": name, "n_products": n, "n_platforms": m,
                                    "depots_per_platform": depots, "parcel_slots": k,
                                    "shipment_slots": l, "seed": seed, "geography": "mixed",
                                    "carbon_levels": 3, "time_levels": 3,
                                    "payoff_solves": 3, "grid_solves": 9,
                                    "instance_time_limit_s": INSTANCE_BUDGET_SECONDS[n],
                                    "subproblem_time_limit_s": SUBPROBLEM_BUDGET_SECONDS[n],
                                    "recommended_phase": "exact" if n <= 20 else "transition" if n == 30 else "time_limited_exact"})
                    print(name)
    write_csv(root / "catalog.csv", catalog)


if __name__ == "__main__":
    main()
