"""Load the portable AUG-TR-v1 CSV schema into the v0.5 model dictionary."""
from __future__ import annotations

import csv
import json
from pathlib import Path


def rows(path):
    with Path(path).open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def as_int(value):
    return int(round(float(value)))


def load_instance(folder):
    folder = Path(folder)
    config = json.loads((folder / "instance.json").read_text(encoding="utf-8"))
    products = rows(folder / "products.csv")
    platforms = rows(folder / "platforms.csv")
    depots = rows(folder / "depots.csv")
    delivery = rows(folder / "delivery.csv")
    boxes = rows(folder / "boxes.csv")
    tariffs = rows(folder / "tariffs.csv")
    carbon = rows(folder / "carbon.csv")
    offers = rows(folder / "offers.csv")
    stocks = rows(folder / "stocks.csv")

    I = sorted(as_int(r["item"]) for r in products)
    J = sorted(as_int(r["platform"]) for r in platforms)
    R = {j: sorted(as_int(r["depot"]) for r in depots if as_int(r["platform"]) == j) for j in J}
    K = list(range(as_int(config["parcel_slots_per_depot"])))
    L = list(range(as_int(config["shipment_slots_per_depot"])))
    B = [r["box"] for r in boxes]
    H = list(dict.fromkeys(r["service"] for r in delivery))
    tier_names = list(dict.fromkeys(r["weight_tier"] for r in tariffs))
    tiers = []
    for name in tier_names:
        row = next(r for r in tariffs if r["weight_tier"] == name)
        tiers.append((name, as_int(row["minimum_grams"]), as_int(row["maximum_grams"])))

    d = {"I": I, "J": J, "R": R, "K": K, "L": L, "B": B, "H": H,
         "seed": as_int(config["seed"]), "tiers": tiers,
         "shipment_capacity": as_int(config["shipment_capacity_parcels"])}
    d["q"] = {as_int(r["item"]): as_int(r["demand_units"]) for r in products}
    d["weight"] = {as_int(r["item"]): as_int(r["unit_mass_g"]) for r in products}
    d["volume"] = {as_int(r["item"]): as_int(r["unit_volume_cm3"]) for r in products}
    d["price"] = {(as_int(r["item"]), as_int(r["platform"])): as_int(r["unit_price_tl"]) for r in offers}
    d["stock"] = {(as_int(r["item"]), as_int(r["platform"]), as_int(r["depot"])): as_int(r["available_units"]) for r in stocks}
    d["free"] = {as_int(r["platform"]): float(r["free_shipping_threshold_tl"]) for r in platforms}
    d["discount_limit"] = {as_int(r["platform"]): float(r["discount_threshold_tl"]) for r in platforms}
    d["rate"] = {as_int(r["platform"]): float(r["discount_rate"]) for r in platforms}
    d["coupon_limit"] = {as_int(r["platform"]): float(r["coupon_threshold_tl"]) for r in platforms}
    d["fixed_coupon"] = {as_int(r["platform"]): float(r["coupon_tl"]) for r in platforms}
    d["base_fee"] = {as_int(r["platform"]): float(r["base_fee_tl"]) for r in platforms}
    d["dist"] = {(as_int(r["platform"]), as_int(r["depot"])): float(r["distance_km"]) for r in depots}
    d["linehaul_dist"] = {(as_int(r["platform"]), as_int(r["depot"])): float(r["linehaul_distance_km"]) for r in depots}
    d["urban_dist"] = {(as_int(r["platform"]), as_int(r["depot"])): float(r["last_mile_distance_km"]) for r in depots}
    d["coords"] = {(as_int(r["platform"]), as_int(r["depot"])): (float(r["latitude"]), float(r["longitude"])) for r in depots}
    d["days"] = {(as_int(r["platform"]), as_int(r["depot"]), r["service"]): as_int(r["lead_time_days"]) for r in delivery}
    d["box_w"] = {r["box"]: as_int(r["weight_capacity_g"]) for r in boxes}
    d["box_v"] = {r["box"]: as_int(r["volume_capacity_cm3"]) for r in boxes}
    d["box_dim"] = {r["box"]: as_int(r["dimensional_weight_g"]) for r in boxes}
    d["box_fee"] = {r["box"]: float(r["box_fee_tl"]) for r in boxes}
    d["box_carbon"] = {r["box"]: float(r["box_carbon_kg"]) for r in boxes}
    d["tier_fee"] = {(r["service"], r["weight_tier"]): float(r["parcel_charge_tl"]) for r in tariffs}
    d["ship_fee"] = {h: float(next(r for r in tariffs if r["service"] == h)["extra_shipment_fee_tl"]) for h in H}
    d["kg_km"] = {r["service"]: float(r["kg_co2e_per_kg_km"]) for r in carbon}
    d["ship_km"] = {r["service"]: float(r["kg_co2e_per_shipment_km"]) for r in carbon}
    d["linehaul_kg_km_factor"] = float(carbon[0]["linehaul_kg_co2e_per_kg_km"])
    d["lastmile_kg_km_factor"] = float(carbon[0]["last_mile_kg_co2e_per_kg_km"])
    return d, config


def validate_instance(d):
    for i in d["I"]:
        assert d["q"][i] > 0 and d["weight"][i] > 0 and d["volume"][i] > 0
        assert max(d["stock"][i, j, r] for j in d["J"] for r in d["R"][j]) >= d["q"][i]
    assert set(d["price"]) == {(i, j) for i in d["I"] for j in d["J"]}
    return True
