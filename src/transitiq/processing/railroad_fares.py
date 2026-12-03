"""Extract checked adult zone fares from one immutable Bronze PDF snapshot.

This is a zone table, not a station fare calculator. Station-to-zone mappings
and fare rules must be checked separately before showing a trip price.
"""

import argparse
from decimal import Decimal
import hashlib
from io import BytesIO
import json
import os
import re

from pypdf import PdfReader

from src.transitiq.s3_store import put_immutable, read_bytes, s3_client, split_s3_uri


LIRR_ZONES = (1, 3, 4, 7, 9, 10, 12, 14)
HUDSON_ZONES = tuple(range(1, 11))
NEW_HAVEN_ZONES = (11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 31, 41, 42, 51)
MONEY = re.compile(r"\$?\s*(\d+\.\d{2})")
LIRR_PRODUCTS = {"Monthly": "monthly", "Weekly": "weekly",
                 "One-Way Peak": "one_way_peak", "One-Way Off-Peak": "one_way_off_peak"}


def money_values(line: str) -> list[Decimal]:
    """Read printed dollar values without using binary floating point."""
    return [Decimal(value) for value in MONEY.findall(line)]


def pdf_text(body: bytes) -> str:
    """Read text from the exact PDF bytes approved by the Bronze manifest."""
    return "\n".join(page.extract_text() or "" for page in PdfReader(BytesIO(body)).pages)


def lirr_rows(text: str) -> list[dict]:
    """Read the four adult products from the eight-by-eight LIRR zone chart."""
    lines = text.splitlines()
    if "Effective:  January 4, 2026" not in text:
        raise ValueError("LIRR fare effective date changed; review the PDF")
    headings = next((line for line in lines if line.startswith("TICKET  TYPES")), "")
    if tuple(map(int, re.findall(r"\d+", headings))) != LIRR_ZONES:
        raise ValueError("LIRR destination zone headings changed")
    rows, origin = [], None
    for line in lines:
        line = line.strip()
        if line.isdigit() and int(line) in LIRR_ZONES:
            origin = int(line)
            continue
        if origin is None:
            continue
        for label, product in LIRR_PRODUCTS.items():
            if not line.startswith(label + " "):
                continue
            values = money_values(line[len(label):])
            if len(values) != len(LIRR_ZONES):
                raise ValueError(f"LIRR {origin} {label}: expected eight prices")
            rows.extend({"railroad": "LIRR", "fare_table": "lirr_station_fares",
                         "origin_zone": origin, "destination_zone": destination,
                         "product": product, "price_usd": str(price),
                         "effective_date": "2026-01-04"}
                        for destination, price in zip(LIRR_ZONES, values))
            break
    if len(rows) != 8 * 8 * 4:
        raise ValueError(f"LIRR price count changed: {len(rows)}")
    prices = {(row["origin_zone"], row["destination_zone"], row["product"]):
              row["price_usd"] for row in rows}
    for (origin_zone, destination_zone, product), price in prices.items():
        if prices.get((destination_zone, origin_zone, product)) != price:
            raise ValueError(f"LIRR fare matrix is asymmetric: {origin_zone}, {destination_zone}, {product}")
    return rows


def terminal_rows(text: str, railroad: str, table: str, zones: tuple[int, ...]) -> list[dict]:
    """Read adult prices by destination zone for Grand Central/Harlem-125th."""
    if "Grand Central" not in text:
        raise ValueError(f"{table}: terminal fare heading missing")
    if table == "mnr_new_haven_terminal" and (
            "Effective January 4, 2026" not in text or "July 1, 2026" not in text):
        raise ValueError("New Haven terminal section dates changed")
    rows, zone, found = [], None, set()
    for line in text.splitlines():
        line = line.strip()
        marker = re.match(r"^ZONE(?:ZONE)?\s*(\d+)\s*(?:ZONE\s*\d+)?\s+Adult\b", line)
        if marker:
            printed = marker.group(1)
            zone = int(printed[0]) if zones == HUDSON_ZONES and len(printed) == 2 and printed[0] == printed[1] else int(printed)
            if zone not in zones or zone in found:
                raise ValueError(f"{table}: unexpected or repeated zone {zone}")
            found.add(zone)
            continue
        if zone is None:
            continue
        products = []
        if line.startswith("Monthly "):
            products = [("monthly", money_values(line))]
        elif line.startswith("Weekly "):
            products = [("weekly", money_values(line))]
        elif line.startswith("One-Way "):
            prices = money_values(line)
            if len(prices) == 2 and not any(row["destination_zone"] == zone and row["product"] == "one_way_peak" for row in rows):
                products = [("one_way_peak", prices[:1]), ("one_way_off_peak", prices[1:])]
        for product, prices in products:
            if len(prices) != 1:
                raise ValueError(f"{table}: {zone} {product} has no single price")
            effective = None
            if table == "mnr_new_haven_terminal":
                effective = "2026-01-04" if zone in (11, 12, 13, 14) else "2026-07-01"
            rows.append({"railroad": railroad, "fare_table": table,
                         "origin_zone": 1, "destination_zone": zone,
                         "product": product, "price_usd": str(prices[0]),
                         "effective_date": effective})
    if found != set(zones) or len(rows) != len(zones) * 4:
        raise ValueError(f"{table}: incomplete zones or adult products: {len(rows)}")
    return rows


def checked_snapshot(client, bucket: str, prefix: str) -> tuple[list[dict], dict]:
    """Verify every Bronze file against its manifest before extracting fares."""
    manifest = json.loads(read_bytes(client, bucket, prefix + "/manifest.json"))
    if (not prefix.startswith("bronze/mta/fares/railroad-tables/run_id=")
            or manifest.get("status") != "passed" or manifest.get("document_count") != 5
            or manifest.get("run_id") != prefix.rsplit("run_id=", 1)[-1]):
        raise ValueError("Expected a completed five-document railroad fare snapshot")
    texts = {}
    for document in manifest["documents"]:
        name = document["file"]
        body = read_bytes(client, bucket, prefix + "/" + name)
        if len(body) != document["bytes"] or hashlib.sha256(body).hexdigest() != document["sha256"]:
            raise ValueError(f"Bronze PDF differs from its manifest: {name}")
        texts[name] = pdf_text(body)
    rows = lirr_rows(texts["lirr_station_fares.pdf"])
    rows += terminal_rows(texts["mnr_hudson_harlem_zone1.pdf"], "Metro-North",
                          "mnr_hudson_harlem_terminal", HUDSON_ZONES)
    rows += terminal_rows(texts["mnr_new_haven_zone1.pdf"], "Metro-North",
                          "mnr_new_haven_terminal", NEW_HAVEN_ZONES)
    pdf_for_table = {"lirr_station_fares": "lirr_station_fares.pdf",
                     "mnr_hudson_harlem_terminal": "mnr_hudson_harlem_zone1.pdf",
                     "mnr_new_haven_terminal": "mnr_new_haven_zone1.pdf"}
    documents = {doc["file"]: doc for doc in manifest["documents"]}
    for row in rows:
        doc = documents[pdf_for_table[row["fare_table"]]]
        row.update({"source_url": doc["source_url"], "source_pdf_sha256": doc["sha256"],
                    "bronze_run_id": manifest["run_id"],
                    "retrieved_at_utc": manifest["retrieved_at_utc"]})
    keys = [(r["fare_table"], r["origin_zone"], r["destination_zone"], r["product"]) for r in rows]
    if len(set(keys)) != len(rows) or any(Decimal(r["price_usd"]) <= 0 for r in rows):
        raise ValueError("Duplicate fare key or invalid price")
    # Check the three values already reviewed against their printed PDF tables.
    expected = {("lirr_station_fares", 1, 9, "one_way_peak"): "18.25",
                ("mnr_hudson_harlem_terminal", 1, 4, "one_way_peak"): "13.75",
                ("mnr_new_haven_terminal", 1, 16, "one_way_peak"): "17.75"}
    lookup = {key: row["price_usd"] for key, row in zip(keys, rows)}
    if any(lookup.get(key) != value for key, value in expected.items()):
        raise ValueError("A reviewed fare differs from the current PDF")
    return rows, manifest


def parquet_bytes(rows: list[dict]) -> bytes:
    """Save typed cents as decimals for compact SQL reads."""
    import pyarrow as pa
    import pyarrow.parquet as pq

    typed = [{**row, "price_usd": Decimal(row["price_usd"])} for row in rows]
    schema = pa.schema([
        ("railroad", pa.string()), ("fare_table", pa.string()),
        ("origin_zone", pa.int32()), ("destination_zone", pa.int32()),
        ("product", pa.string()), ("price_usd", pa.decimal128(10, 2)),
        ("effective_date", pa.string()), ("source_url", pa.string()),
        ("source_pdf_sha256", pa.string()), ("bronze_run_id", pa.string()),
        ("retrieved_at_utc", pa.string()),
    ])
    output = BytesIO()
    pq.write_table(pa.Table.from_pylist(typed, schema=schema), output, compression="snappy")
    return output.getvalue()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bronze-run", required=True)
    parser.add_argument("--profile", default=os.getenv("AWS_PROFILE", "transitiq"))
    parser.add_argument("--region", default=os.getenv("AWS_REGION", "us-east-1"))
    parser.add_argument("--publish", action="store_true")
    args = parser.parse_args()
    bucket, prefix = split_s3_uri(args.bronze_run.rstrip("/"))
    client = s3_client(args.profile, args.region)
    rows, bronze = checked_snapshot(client, bucket, prefix)
    body = parquet_bytes(rows)
    counts = {table: sum(row["fare_table"] == table for row in rows)
              for table in sorted({row["fare_table"] for row in rows})}
    print(f"PASS: {len(rows)} adult zone fare prices extracted: {counts}")
    print("Scope: LIRR zone matrix and Metro-North terminal zones; intermediate tables are a separate Silver file")
    if not args.publish:
        print("Preview only. Add --publish to save checked Silver fares and quality report.")
        return
    run_id = bronze["run_id"]
    version = f"{run_id}-r2"  # Section dates add a new immutable processing version.
    silver_key = f"silver/mta/fares/railroad-zone-prices/version={version}/records.parquet"
    report_key = f"quality/mta/fares/railroad-zone-prices/version={version}/report.json"
    report = {"status": "passed", "bronze_run_id": run_id,
              "processing_version": version,
              "bronze_manifest": args.bronze_run.rstrip("/") + "/manifest.json",
              "row_count": len(rows), "rows_by_table": counts,
              "silver_sha256": hashlib.sha256(body).hexdigest(),
              "limits": ["No station-to-zone mapping yet", "Intermediate trips not extracted",
                         "Metro-North effective dates need separate confirmation"]}
    put_immutable(client, bucket, silver_key, body, "application/octet-stream")
    put_immutable(client, bucket, report_key,
                  (json.dumps(report, indent=2, sort_keys=True) + "\n").encode(),
                  "application/json")
    print(f"PASS: s3://{bucket}/{silver_key}")
    print(f"PASS: s3://{bucket}/{report_key}")


if __name__ == "__main__":
    main()
