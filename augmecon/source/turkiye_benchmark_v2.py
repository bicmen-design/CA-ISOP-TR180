"""Türkiye Benchmark v2 generator compatible with integrated_shopping_v05.

The 50-row product pool and shipping observations are calibration evidence, not a
transaction log. Missing model inputs are imputed only for generated scenarios and
are tagged as synthetic derivatives in every emitted row. The original observations
remain unchanged in data/product_calibration_pool.csv.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import random
from collections import defaultdict
from pathlib import Path

import benchmark_core_v1 as core

VERSION = "TR-GEO-SHOP-v2.1"
HERE = Path(__file__).resolve().parent
DATA = HERE / "data"

PLATFORM_PROFILES = [
    {"name": "Trendyol_observed_profile", "base_fee": 59.99, "free": 350.0, "source": "C01"},
    {"name": "Amazon_TR_observed_profile", "base_fee": 49.90, "free": 500.0, "source": "C02"},
    {"name": "Hepsiburada_seller_profile_A", "base_fee": 49.90, "free": 300.0, "source": "C03"},
    {"name": "Hepsiburada_seller_profile_B", "base_fee": 49.90, "free": 3000.0, "source": "C04"},
]

SEGMENT_FALLBACK = {
    "personal_care": (350, 1800), "cosmetics": (80, 500), "electronics": (450, 2500),
    "footwear": (700, 9000), "smartphone": (250, 1200), "phone_accessory": (120, 600),
    "kitchen": (650, 4500), "furniture": (4500, 25000), "decoration": (500, 3500),
    "home_accessory": (350, 1800), "storage": (1200, 12000), "textile": (900, 7000),
    "baby_textile": (700, 5000), "lighting": (1600, 12000),
}


def read_rows(path: Path):
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def numeric(value):
    if value in (None, "", "NA"):
        return None
    return float(value)


def load_product_pool(path: Path = DATA / "final_product_pool_50.csv"):
    rows = read_rows(path)
    if len(rows) != 50:
        raise ValueError(f"Expected 50 calibration products, found {len(rows)}")
    if len({r["product_id"] for r in rows}) != len(rows):
        raise ValueError("Duplicate product_id in calibration pool")
    return rows


def load_road_data(path: Path = DATA / "kgm_distances_eskisehir.csv"):
    rows = read_rows(path)
    values = {}
    for row in rows:
        km = numeric(row["km"])
        if row["destination"] != "Eskisehir":
            values[row["destination"]] = {
                "km": km,
                "source_url": row["source_url"],
                "retrieved_on": row["source_date"],
                "status": row["transcription_status"],
            }
    return values


def load_urban_scenarios(path: Path = DATA / "urban_distance_scenarios.csv"):
    rows = read_rows(path)
    return {row["scenario"]: float(row["urban_distance_km"]) for row in rows}


def _observed_volume(row):
    dims = [numeric(row[k]) for k in ("length_cm", "width_cm", "height_cm")]
    if any(v is None or v <= 0 for v in dims):
        return None
    return round(math.prod(dims))


def _median(values):
    vals = sorted(values)
    if not vals:
        return None
    mid = len(vals) // 2
    return vals[mid] if len(vals) % 2 else (vals[mid - 1] + vals[mid]) / 2


def calibrated_products(seed=11, pool_path: Path = DATA / "final_product_pool_50.csv"):
    """Return model-ready records without modifying the underlying observations."""
    pool = load_product_pool(pool_path)
    by_segment_mass = defaultdict(list)
    by_segment_volume = defaultdict(list)
    by_segment_price = defaultdict(list)
    all_prices = []
    for row in pool:
        mass = numeric(row["mass_g"])
        if mass is not None:
            if row["mass_basis"].startswith("single_shoe"):
                mass *= 2
            by_segment_mass[row["segment"]].append(mass)
        volume = _observed_volume(row)
        if volume is not None:
            by_segment_volume[row["segment"]].append(volume)
        price = numeric(row["observed_price_tl"])
        if price is not None:
            by_segment_price[row["segment"]].append(price)
            all_prices.append(price)
    global_price = _median(all_prices)
    rng = random.Random(seed * 1009 + 31)
    out = []
    for row in pool:
        segment = row["segment"]
        price = numeric(row["observed_price_tl"])
        if price is None:
            price = _median(by_segment_price[segment]) or global_price
            price_status = "SYNTHETIC_IMPUTED_SEGMENT_OR_GLOBAL_MEDIAN"
        else:
            price_status = "OBSERVED_CALIBRATION_VALUE"

        mass = numeric(row["mass_g"])
        if mass is not None and row["mass_basis"].startswith("single_shoe"):
            mass *= 2
            mass_status = "DERIVED_PAIR_FROM_SINGLE_SHOE"
        elif mass is not None:
            mass_status = "OBSERVED_NON_PARCEL_OR_PACKAGE_BASIS_AS_LABELED"
        else:
            mass = _median(by_segment_mass[segment])
            if mass is None:
                mass = SEGMENT_FALLBACK.get(segment, (500, 3000))[0]
                mass_status = "SYNTHETIC_SEGMENT_FALLBACK"
            else:
                mass_status = "SYNTHETIC_IMPUTED_SEGMENT_MEDIAN"

        volume = _observed_volume(row)
        if volume is not None:
            volume_status = "SOURCE_REPORTED_DIMENSIONS_AS_LABELED"
        else:
            volume = _median(by_segment_volume[segment])
            if volume is None:
                volume = SEGMENT_FALLBACK.get(segment, (500, 3000))[1]
                volume_status = "SYNTHETIC_SEGMENT_FALLBACK"
            else:
                volume_status = "SYNTHETIC_IMPUTED_SEGMENT_MEDIAN"

        # Add tiny deterministic jitter only to imputed physical values, avoiding
        # an artificial pile-up while retaining the empirical/fallback center.
        if mass_status.startswith("SYNTHETIC"):
            mass = max(1, round(mass * rng.uniform(0.9, 1.1)))
        if volume_status.startswith("SYNTHETIC"):
            volume = max(1, round(volume * rng.uniform(0.9, 1.1)))
        out.append({**row, "model_price_tl": round(price, 2), "model_price_status": price_status,
                    "model_mass_g": round(mass), "model_mass_status": mass_status,
                    "model_volume_cm3": round(volume), "model_volume_status": volume_status})
    return out


def make_instance(n=10, m=4, seed=11, geography="mixed", depots_per_platform=2,
                  parcel_slots=8, shipment_slots=5, urban_scenario="base"):
    if not 1 <= n <= 50:
        raise ValueError("n must be between 1 and 50")
    if not 1 <= m <= 10:
        raise ValueError("m must be between 1 and 10")
    urban_scenarios = load_urban_scenarios()
    if urban_scenario not in urban_scenarios:
        raise ValueError(f"urban_scenario must be one of {sorted(urban_scenarios)}")
    urban_km = urban_scenarios[urban_scenario]
    roads = load_road_data()
    d = core.make_instance(n, m, seed, geography, roads, {}, depots_per_platform,
                           parcel_slots, shipment_slots)
    calibrated = calibrated_products(seed)
    rng = random.Random(seed * 109 + 17)
    selected = calibrated[:]
    rng.shuffle(selected)
    selected = selected[:n]

    d["product_record"] = {}
    d["category"] = {}
    d["reference_price"] = {}
    d["weight"] = {}
    d["volume"] = {}
    for i, row in enumerate(selected):
        d["product_record"][i] = row
        d["category"][i] = row["segment"]
        d["reference_price"][i] = row["model_price_tl"]
        d["weight"][i] = row["model_mass_g"]
        d["volume"][i] = row["model_volume_cm3"]

    # Prices are anchored to observed Turkish reference prices. Platform effects
    # cycle through the agreed low/reference/mid/high profiles; SKU-platform noise
    # is lognormal with sigma=.06 and clipped to [80%, 125%] of the reference.
    platform_multipliers = [0.97, 1.00, 1.03, 1.06]
    d["price"] = {}
    for i in d["I"]:
        ref = d["reference_price"][i]
        for j in d["J"]:
            raw = ref * platform_multipliers[j % len(platform_multipliers)] * math.exp(rng.gauss(0, 0.06))
            d["price"][i, j] = round(min(1.25 * ref, max(0.80 * ref, raw)), 2)

    d["platform_profile"] = {}
    for j in d["J"]:
        if j < len(PLATFORM_PROFILES):
            profile = PLATFORM_PROFILES[j]
        else:
            profile = {"name": f"synthetic_profile_{j}", "base_fee": rng.choice([49.90, 59.99]),
                       "free": rng.choice([300.0, 350.0, 500.0, 3000.0]), "source": "SYNTHETIC_PROFILE"}
        d["platform_profile"][j] = profile
        d["base_fee"][j] = profile["base_fee"]
        d["free"][j] = profile["free"]
        d["rate"][j] = 0.0
        d["fixed_coupon"][j] = 0.0
        d["discount_limit"][j] = 10**12
        d["coupon_limit"][j] = 10**12

    # Availability is represented by stock, never by an artificial high price.
    # Guarantee at least two available platforms per SKU when m>=2.
    for i in d["I"]:
        available = [j for j in d["J"] if any(d["stock"][i, j, r] > 0 for r in d["R"][j])]
        for j in [x for x in d["J"] if x not in available][:max(0, min(2, m) - len(available))]:
            r = d["R"][j][0]
            d["stock"][i, j, r] = max(d["stock"][i, j, r], d["q"][i])

    # Add an explicit unbounded packaging alternative for products that exceed
    # the bounded standard boxes. Its carbon is the agreed 5% packaging-mass base
    # scenario evaluated conservatively at the 30 kg capacity.
    if "oversize" not in d["B"]:
        d["B"].append("oversize")
    d["box_w"]["oversize"] = 30000
    d["box_v"]["oversize"] = 250000
    d["box_dim"]["oversize"] = 50000
    d["box_fee"]["oversize"] = 0.0
    d["box_carbon"]["oversize"] = 30.0 * 0.05 * 1.20

    # KGM supplies the intercity component. The urban component is derived from six
    # user-captured Google Maps branch-to-destination routes dated 2026-10-22.
    for j in d["J"]:
        for r in d["R"][j]:
            city = d["city_of_depot"][j, r]
            if city == "Eskisehir":
                d["dist"][j, r] = urban_km
                d["distance_meta"][j, r] = ("KGM_INTERCITY_ZERO_PLUS_OBSERVED_URBAN_SCENARIO", "KGM_PLUS_GOOGLE_MAPS_SCREENSHOTS",
                                              "https://www.kgm.gov.tr/Sayfalar/KGM/SiteTr/Root/Uzakliklar.aspx", "2026-03-03")
            else:
                d["dist"][j, r] = roads[city]["km"] + urban_km
                d["distance_meta"][j, r] = ("KGM_INTERCITY_PLUS_OBSERVED_URBAN_SCENARIO",
                                              "KGM_CONVERSATION_TRANSCRIPTION_PLUS_GOOGLE_MAPS_SCREENSHOTS", roads[city]["source_url"],
                                              roads[city]["retrieved_on"])
            for h in d["H"]:
                d["days"][j, r, h] = max(1, math.ceil(d["dist"][j, r] / 400) +
                                             {"economy": 2, "standard": 1, "express": 0}[h])

    d["urban_dist"] = {(j, r): urban_km for j in d["J"] for r in d["R"][j]}
    d["linehaul_dist"] = {(j, r): max(0.0, d["dist"][j, r] - urban_km)
                           for j in d["J"] for r in d["R"][j]}
    d["linehaul_kg_km_factor"] = 0.000115  # 0.115 kg CO2e / tonne-km
    d["lastmile_kg_km_factor"] = 0.000800  # 0.800 kg CO2e / tonne-km

    # The frozen first set uses the consumer checkout perspective. Seller-carrier
    # tariffs and packaging procurement fees must not be added to consumer freight.
    d["tier_fee"] = {(h, name): 0.0 for h in d["H"] for name, _, _ in d["tiers"]}
    d["ship_fee"] = {h: 0.0 for h in d["H"]}
    d["box_fee"] = {b: 0.0 for b in d["B"]}

    d["data_version"] = VERSION
    d["geography"] = geography
    d["calibration_pool_size"] = 50
    d["urban_scenario"] = urban_scenario
    d["urban_distance_km"] = urban_km
    d["last_mile_status"] = "DERIVED_FROM_SIX_USER_CAPTURED_GOOGLE_MAPS_ROUTES"
    d["seller_tariff_status"] = "DATA_ONLY_NOT_ADDED_TO_CONSUMER_OBJECTIVE"
    return d


def write_csv(path, rows, fields):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def emit(d, out: Path):
    out.mkdir(parents=True, exist_ok=True)
    product_rows = []
    for i in d["I"]:
        row = d["product_record"][i]
        product_rows.append({
            "item": i, "product_id": row["product_id"], "product_name": row["product_name"],
            "category": d["category"][i], "demand_units": d["q"][i],
            "unit_mass_g": d["weight"][i], "unit_volume_cm3": d["volume"][i],
            "reference_price_tl": d["reference_price"][i],
            "mass_status": row["model_mass_status"], "volume_status": row["model_volume_status"],
            "price_status": row["model_price_status"], "source_url": row["source_url"],
        })
    write_csv(out / "products.csv", product_rows, list(product_rows[0]))

    offers = [{"item": i, "platform": j, "unit_price_tl": d["price"][i, j],
               "source": "SYNTHETIC_CROSS_PLATFORM_DISPERSION_FROM_CALIBRATED_REFERENCE"}
              for i in d["I"] for j in d["J"]]
    write_csv(out / "offers.csv", offers, list(offers[0]))

    stocks = [{"item": i, "platform": j, "depot": r, "available_units": d["stock"][i, j, r],
               "source": "SYNTHETIC_SCENARIO"}
              for i in d["I"] for j in d["J"] for r in d["R"][j]]
    write_csv(out / "stocks.csv", stocks, list(stocks[0]))

    platforms = [{"platform": j, "profile_name": d["platform_profile"][j]["name"],
                  "base_fee_tl": d["base_fee"][j], "free_shipping_threshold_tl": d["free"][j],
                  "evidence_source": d["platform_profile"][j]["source"],
                  "discount_rate": d["rate"][j], "coupon_tl": d["fixed_coupon"][j]}
                 for j in d["J"]]
    write_csv(out / "platforms.csv", platforms, list(platforms[0]))

    depots = []
    delivery = []
    for j in d["J"]:
        for r in d["R"][j]:
            meta = d["distance_meta"][j, r]
            depots.append({"platform": j, "depot": r, "city": d["city_of_depot"][j, r],
                           "distance_km": d["dist"][j, r], "distance_status": meta[0],
                           "source_url": meta[2], "source_date": meta[3],
                           "urban_scenario": d["urban_scenario"],
                           "urban_distance_km": d["urban_distance_km"],
                           "last_mile_status": d["last_mile_status"],
                           "location_type": "CITY_CENTER_NOT_OPERATIONAL_WAREHOUSE"})
            for h in d["H"]:
                delivery.append({"platform": j, "depot": r, "service": h,
                                 "lead_time_days": d["days"][j, r, h],
                                 "distance_km": d["dist"][j, r],
                                 "source": "SYNTHETIC_DISTANCE_BAND_RULE"})
    write_csv(out / "depots.csv", depots, list(depots[0]))
    write_csv(out / "delivery.csv", delivery, list(delivery[0]))

    tariffs = [{"service": h, "weight_tier": name, "minimum_grams": lo, "maximum_grams": hi,
                "parcel_charge_tl": d["tier_fee"][h, name], "extra_shipment_fee_tl": d["ship_fee"][h],
                "source": "SYNTHETIC_V05_COMPATIBLE_CONTRACT_TARIFF"}
               for h in d["H"] for name, lo, hi in d["tiers"]]
    write_csv(out / "tariffs.csv", tariffs, list(tariffs[0]))
    carbon = [{"service": h, "kg_co2e_per_kg_km": d["kg_km"][h],
               "kg_co2e_per_shipment_km": d["ship_km"][h],
               "factor_status": "UNCALIBRATED_INHERITED_FROM_V05"} for h in d["H"]]
    write_csv(out / "carbon_assumptions.csv", carbon, list(carbon[0]))

    manifest = {
        "benchmark": VERSION, "seed": d["seed"], "n_products": len(d["I"]),
        "n_platforms": len(d["J"]), "geography": d["geography"],
        "customer": "Tepebasi Municipality service building context; city-level KGM distances end at Eskisehir",
        "kgm_status": "conversation-transcribed from a prior user-uploaded workbook; original file absent from current attachments",
        "last_mile_status": d["last_mile_status"],
        "urban_scenario": d["urban_scenario"],
        "urban_distance_km": d["urban_distance_km"],
        "urban_route_evidence": "six Google Maps driving-route screenshots captured by the user on 2026-10-22",
        "product_pool": "50 discussed products with explicit missing-value and provenance labels",
        "cross_platform_prices": "synthetic dispersion because matched same-SKU multi-platform observations were unavailable",
        "stocks": "synthetic", "delivery_times": "synthetic distance-band rule",
        "carbon_factors": "uncalibrated inherited v0.5 scenario assumptions",
        "seller_tariffs": d["seller_tariff_status"],
        "model_compatibility": "integrated_shopping_v05.build_model dictionary schema",
    }
    (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest


def validate_instance(d):
    required = ["I", "J", "R", "K", "L", "B", "H", "q", "weight", "volume", "price",
                "stock", "dist", "free", "discount_limit", "rate", "fixed_coupon",
                "coupon_limit", "base_fee", "box_w", "box_v", "box_dim", "box_fee",
                "box_carbon", "tiers", "tier_fee", "days", "kg_km", "ship_km",
                "ship_fee", "shipment_capacity"]
    missing = [k for k in required if k not in d]
    if missing:
        raise ValueError(f"Missing v0.5 keys: {missing}")
    for i in d["I"]:
        if d["weight"][i] <= 0 or d["volume"][i] <= 0 or d["reference_price"][i] <= 0:
            raise ValueError(f"Non-positive model input for item {i}")
        if d["weight"][i] > max(d["box_w"].values()) or d["volume"][i] > max(d["box_v"].values()):
            raise ValueError(f"Item {i} exceeds all box capacities")
        if max(d["stock"][i, j, r] for j in d["J"] for r in d["R"][j]) < d["q"][i]:
            raise ValueError(f"Item {i} lacks a feasible single-depot stock option")
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--n", type=int, default=10)
    parser.add_argument("--m", type=int, default=4)
    parser.add_argument("--seed", type=int, default=11)
    parser.add_argument("--geography", choices=core.SCENARIOS, default="mixed")
    parser.add_argument("--depots", type=int, default=2)
    parser.add_argument("--parcels", type=int, default=8)
    parser.add_argument("--shipments", type=int, default=5)
    parser.add_argument("--urban-scenario", choices=load_urban_scenarios(), default="base")
    parser.add_argument("--out", default="generated_v2")
    args = parser.parse_args()
    d = make_instance(args.n, args.m, args.seed, args.geography, args.depots, args.parcels, args.shipments,
                      args.urban_scenario)
    validate_instance(d)
    emit(d, Path(args.out))
    print(f"Wrote {args.out}: {args.n} products, {args.m} platforms, seed={args.seed}")


if __name__ == "__main__":
    main()
