"""Build the frozen 50-product calibration pool from verified project records."""
from __future__ import annotations

import csv
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PROJECT_DATA = ROOT.parent / "benchmark_v2_package" / "Turkiye_Benchmark_v2" / "data"
OUT = ROOT / "source" / "data" / "final_product_pool_50.csv"
OLD_KEEP = {"P001", "P002", "P003", "P004", "P005", "P007",
            "P032", "P033", "P034", "P035", "P036", "P040"}
EXCLUDE_CANDIDATES = {"C046"}  # secondary/manual mirror; retained outside the frozen strict pool


def read(path):
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def main():
    old = [r for r in read(PROJECT_DATA / "product_calibration_pool.csv")
           if r["product_id"] in OLD_KEEP]
    candidates = [r for r in read(PROJECT_DATA / "product_candidate_additions.csv")
                  if r["completeness_status"] != "INCOMPLETE"
                  and r["candidate_id"] not in EXCLUDE_CANDIDATES]
    rows = []
    for r in old:
        rows.append({
            "source_record_id": r["product_id"], "retailer": r["retailer"],
            "segment": r["segment"], "product_name": r["product_name"],
            "observed_price_tl": r["observed_price_tl"], "price_status": r["price_status"],
            "mass_g": r["mass_g"], "mass_basis": r["mass_basis"],
            "length_cm": r["length_cm"], "width_cm": r["width_cm"], "height_cm": r["height_cm"],
            "dimensions_basis": r["dimensions_basis"], "observation_date": r["observation_date"],
            "source_url": r["source_url"], "provenance_status": r["provenance_status"],
            "packaging_class": "STANDARD", "notes": r["notes"],
        })
    for r in candidates:
        oversize = "OVERSIZE" in r["completeness_status"]
        rows.append({
            "source_record_id": r["candidate_id"], "retailer": r["retailer"],
            "segment": r["segment"], "product_name": r["product_name"],
            "observed_price_tl": r["observed_price_tl"], "price_status": r["price_status"],
            "mass_g": r["mass_g"], "mass_basis": r["mass_basis"],
            "length_cm": r["length_cm"], "width_cm": r["width_cm"], "height_cm": r["height_cm"],
            "dimensions_basis": r["dimensions_basis"], "observation_date": r["observation_date"],
            "source_url": r["source_url"], "provenance_status": r["completeness_status"],
            "packaging_class": "OVERSIZE" if oversize else "STANDARD", "notes": r["notes"],
        })
    if len(rows) != 50:
        raise ValueError(f"Frozen pool must contain 50 products, found {len(rows)}")
    fields = ["product_id", "source_record_id", "retailer", "segment", "product_name",
              "observed_price_tl", "price_status", "mass_g", "mass_basis", "length_cm",
              "width_cm", "height_cm", "dimensions_basis", "observation_date", "source_url",
              "provenance_status", "packaging_class", "notes"]
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with OUT.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for idx, row in enumerate(rows, 1):
            writer.writerow({"product_id": f"F{idx:03d}", **row})
    print(f"Wrote {OUT}: {len(rows)} products")


if __name__ == "__main__":
    main()
