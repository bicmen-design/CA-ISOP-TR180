"""Create the immutable TR-CAL-v1 instance manifest and content hashes."""
from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA_FILES = ("instance.json", "products.csv", "offers.csv", "stocks.csv",
              "platforms.csv", "depots.csv", "delivery.csv", "boxes.csv",
              "tariffs.csv", "carbon.csv")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def tier(n):
    return "validation" if n == 5 else "small" if n == 10 else "medium" if n == 20 else "transition" if n == 30 else "large"


def main():
    rows = []
    problem_root = ROOT / "problem_sets_fixed_180"
    catalog_path = problem_root / "catalog.csv"
    with catalog_path.open(encoding="utf-8-sig", newline="") as handle:
        catalog = list(csv.DictReader(handle))
    for record in catalog:
        folder = problem_root / record["instance"]
        missing = [name for name in DATA_FILES if not (folder / name).exists()]
        if missing:
            raise FileNotFoundError(f"{record['instance']}: missing {missing}")
        file_hashes = {name: digest(folder / name) for name in DATA_FILES}
        combined = hashlib.sha256(json.dumps(file_hashes, sort_keys=True).encode()).hexdigest()
        n = int(record["n_products"])
        rows.append({**record, "family": "TR-CAL-FIXED-180-v1", "tier": tier(n),
                     "n_sources": int(record["n_platforms"]) * int(record["depots_per_platform"]),
                     "instance_sha256": combined,
                     "data_claim": "EMPIRICALLY_CALIBRATED_EXPLICITLY_PARTLY_SYNTHETIC"})
        (folder / "checksums.sha256").write_text(
            "".join(f"{value}  {name}\n" for name, value in file_hashes.items()), encoding="utf-8")
    fields = list(rows[0])
    with (ROOT / "FINAL_INSTANCE_MANIFEST_180.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader(); writer.writerows(rows)
    print(f"Wrote {len(rows)} frozen instances")


if __name__ == "__main__":
    main()
