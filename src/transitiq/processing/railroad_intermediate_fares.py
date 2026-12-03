"""Read checked Metro-North intermediate zone fares from Bronze PDF grids."""

import argparse
from calendar import month_name
from datetime import date
from decimal import Decimal
import hashlib
from io import BytesIO
import json
import os
import re

import pdfplumber

from src.transitiq.processing.railroad_fares import parquet_bytes
from src.transitiq.s3_store import put_immutable, read_bytes, s3_client, split_s3_uri


TABLES = {
    "mnr_hudson_harlem_intermediate.pdf": {
        "name": "mnr_hudson_harlem_intermediate",
        "zones": tuple(range(2, 11)),
        "effective_date": "2026-01-04",
        "expected_rows": 243,
    },
    "mnr_new_haven_intermediate.pdf": {
        "name": "mnr_new_haven_intermediate",
        "zones": (11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 31, 41, 42, 51),
        "effective_date": "2026-07-01",
        "expected_rows": 669,
    },
}
PRODUCTS = {"Monthly": "monthly", "Weekly": "weekly", "One-Way\nOnboard": "one_way"}


def printed_zone(cell: str) -> int:
    """PDF heading duplicates each digit: '1166' means zone 16."""
    digits = re.sub(r"\D", "", cell)
    if len(digits) % 2 or any(digits[i] != digits[i + 1] for i in range(0, len(digits), 2)):
        raise ValueError(f"Unrecognized origin zone heading: {cell!r}")
    return int(digits[::2])


def extract_grid(pdf: bytes, name: str, zones: tuple[int, ...],
                 effective_date: str, expected_rows: int) -> list[dict]:
    """Use actual table columns, because plain PDF text shifts some prices."""
    with pdfplumber.open(BytesIO(pdf)) as document:
        tables = [page.extract_table() for page in document.pages]
    if not tables or any(table is None for table in tables):
        raise ValueError(f"{name}: missing fare grid")
    header = tables[0][1 if name == "mnr_hudson_harlem_intermediate" else 3]
    if tuple(int(cell.removeprefix("Zone ")) for cell in header[3:]) != zones:
        raise ValueError(f"{name}: destination zone columns changed")
    parsed_date = date.fromisoformat(effective_date)
    printed_date = f"{month_name[parsed_date.month]} {parsed_date.day}, {parsed_date.year}"
    if printed_date not in (tables[0][0][0] or "") + (tables[0][0][1] or ""):
        raise ValueError(f"{name}: effective date changed")

    rows, seen_zones, origin = [], set(), None
    for table in tables:
        for cells in table:
            if len(cells) != len(zones) + 3:
                raise ValueError(f"{name}: fare grid width changed")
            zone_heading = (cells[0] or "") + (cells[1] or "")
            if "ZZOONNEE" in zone_heading or "ZZOONNEESS" in zone_heading:
                origin = printed_zone(cells[1] or "")
                if origin not in zones or origin in seen_zones:
                    raise ValueError(f"{name}: unexpected or repeated origin zone {origin}")
                seen_zones.add(origin)
                continue
            product = PRODUCTS.get(cells[2] or "")
            if origin is None or not product:
                continue
            for destination, cell in zip(zones, cells[3:]):
                if not cell or not cell.strip():
                    if origin != destination:
                        raise ValueError(f"{name}: missing fare for zones {origin} to {destination}")
                    continue  # The publisher leaves some same-zone fares blank.
                prices = re.findall(r"\$\s*(\d+\.\d{2})", cell)
                # Onboard fares may spill into the next PDF row; the first
                # amount is the ordinary one-way price in this table.
                if not prices or (product != "one_way" and len(prices) != 1):
                    raise ValueError(f"{name}: unreadable {product} for {origin} to {destination}: {cell!r}")
                rows.append({"railroad": "Metro-North", "fare_table": name,
                             "origin_zone": origin, "destination_zone": destination,
                             "product": product, "price_usd": str(Decimal(prices[0])),
                             "effective_date": effective_date})
    if seen_zones != set(zones):
        raise ValueError(f"{name}: missing origin zones: {set(zones) - seen_zones}")
    keys = [(row["origin_zone"], row["destination_zone"], row["product"]) for row in rows]
    if len(set(keys)) != len(rows) or len(rows) != expected_rows:
        raise ValueError(f"{name}: incomplete or duplicate fare rows")
    prices = {(row["origin_zone"], row["destination_zone"], row["product"]):
              row["price_usd"] for row in rows}
    for (origin_zone, destination_zone, product), price in prices.items():
        if (Decimal(price) <= 0 or
                prices.get((destination_zone, origin_zone, product)) != price):
            raise ValueError(f"{name}: invalid or asymmetric price for {origin_zone} to {destination_zone}")
    return rows


def read_bronze(client, bucket: str, prefix: str) -> tuple[list[dict], dict]:
    manifest = json.loads(read_bytes(client, bucket, prefix + "/manifest.json"))
    if (not prefix.startswith("bronze/mta/fares/railroad-tables/run_id=")
            or manifest.get("status") != "passed" or manifest.get("document_count") != 5
            or manifest.get("run_id") != prefix.rsplit("run_id=", 1)[-1]):
        raise ValueError("Expected a completed five-document railroad fare snapshot")
    documents = {doc["file"]: doc for doc in manifest["documents"]}
    rows = []
    for filename, specification in TABLES.items():
        document = documents[filename]
        body = read_bytes(client, bucket, prefix + "/" + filename)
        if len(body) != document["bytes"] or hashlib.sha256(body).hexdigest() != document["sha256"]:
            raise ValueError(f"Bronze PDF differs from its manifest: {filename}")
        extracted = extract_grid(body, **specification)
        for row in extracted:
            row.update({"source_url": document["source_url"],
                        "source_pdf_sha256": document["sha256"],
                        "bronze_run_id": manifest["run_id"],
                        "retrieved_at_utc": manifest["retrieved_at_utc"]})
        rows.extend(extracted)
    lookup = {(row["fare_table"], row["origin_zone"], row["destination_zone"], row["product"]):
              row["price_usd"] for row in rows}
    examples = {("mnr_hudson_harlem_intermediate", 4, 6, "one_way"): "6.50",
                ("mnr_hudson_harlem_intermediate", 4, 6, "weekly"): "39.50",
                ("mnr_new_haven_intermediate", 16, 17, "one_way"): "3.50",
                ("mnr_new_haven_intermediate", 16, 17, "monthly"): "69.50"}
    if any(lookup.get(key) != value for key, value in examples.items()):
        raise ValueError("A reviewed intermediate fare differs from its PDF")
    return rows, manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bronze-run", required=True)
    parser.add_argument("--profile", default=os.getenv("AWS_PROFILE", "transitiq"))
    parser.add_argument("--region", default=os.getenv("AWS_REGION", "us-east-1"))
    parser.add_argument("--publish", action="store_true")
    args = parser.parse_args()
    bucket, prefix = split_s3_uri(args.bronze_run.rstrip("/"))
    client = s3_client(args.profile, args.region)
    rows, manifest = read_bronze(client, bucket, prefix)
    counts = {name: sum(row["fare_table"] == name for row in rows)
              for name in (item["name"] for item in TABLES.values())}
    print(f"PASS: {len(rows)} intermediate zone prices: {counts}")
    if not args.publish:
        print("Preview only. Add --publish to save Silver Parquet and a quality report.")
        return
    body = parquet_bytes(rows)
    version = manifest["run_id"]
    silver_key = f"silver/mta/fares/railroad-intermediate-zone-prices/version={version}/records.parquet"
    report_key = f"quality/mta/fares/railroad-intermediate-zone-prices/version={version}/report.json"
    report = {"status": "passed", "bronze_run_id": version, "row_count": len(rows),
              "rows_by_table": counts, "silver_sha256": hashlib.sha256(body).hexdigest(),
              "limits": ["Zone prices only; station-to-zone mapping still pending",
                         "No fare-rule or ticket recommendation engine yet"]}
    put_immutable(client, bucket, silver_key, body, "application/octet-stream")
    put_immutable(client, bucket, report_key,
                  (json.dumps(report, indent=2, sort_keys=True) + "\n").encode(), "application/json")
    print(f"PASS: s3://{bucket}/{silver_key}")
    print(f"PASS: s3://{bucket}/{report_key}")


if __name__ == "__main__":
    main()
