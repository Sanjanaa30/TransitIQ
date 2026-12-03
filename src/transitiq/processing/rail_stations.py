"""Snapshot MTA rail stations and save a checked station-to-fare-zone reference."""

import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
from io import BytesIO
import json
import os
from urllib.request import Request, urlopen
from uuid import uuid4

from src.transitiq.s3_store import put_immutable, s3_client


SOURCE_ID = "wxmd-5cpm"
SOURCE_URL = f"https://data.ny.gov/resource/{SOURCE_ID}.json?%24limit=1000"
METADATA_URL = f"https://data.ny.gov/api/views/{SOURCE_ID}.json"
EXPECTED_STATIONS = {
    ("LIRR", "NYK"): (1, "City Terminal Zone"),
    ("LIRR", "BTA"): (9, "Babylon"),
    ("MNR", "0NY"): (1, "City Terminal Zone"),
    ("MNR", "1WP"): (4, "Harlem"),
    ("MNR", "1MK"): (6, "Harlem"),
    ("MNR", "2SM"): (16, "New Haven"),
    ("MNR", "2SN"): (17, "New Haven"),
}
ALLOWED_ZONES = {
    "LIRR": {1, 3, 4, 7, 9, 10, 12, 14},
    "MNR": {1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17,
            18, 19, 20, 21, 31, 41, 42, 51},
}


def fetch(url: str) -> bytes:
    """Read a bounded public response without changing the publisher data."""
    request = Request(url, headers={"User-Agent": "TransitIQ/1.0"})
    with urlopen(request, timeout=40) as response:
        body = response.read(2_000_001)
    if len(body) > 2_000_000:
        raise ValueError("Rail-station response exceeded the expected size")
    return body


def clean(raw: list[dict]) -> list[dict]:
    """Keep stable code, branch, zone, name, and location fields."""
    if not 200 <= len(raw) < 1000:
        raise ValueError(f"Unexpected rail-station count: {len(raw)}")
    rows, seen = [], set()
    for item in raw:
        railroad = item.get("railroad")
        code = item.get("code")
        if railroad not in ALLOWED_ZONES or not code:
            raise ValueError("Missing or unsupported railroad station code")
        key = railroad, code
        if key in seen:
            raise ValueError(f"Repeated railroad station code: {key}")
        seen.add(key)
        zone = int(item["zone"])
        if zone not in ALLOWED_ZONES[railroad]:
            raise ValueError(f"Unexpected fare zone for {key}: {zone}")
        name, branch = item.get("station_name"), item.get("branch")
        if not name or not branch:
            raise ValueError(f"Missing name or branch for {key}")
        rows.append({"railroad": railroad, "station_code": code,
                     "station_name": name, "branch": branch, "fare_zone": zone,
                     "latitude": float(item["latitude"]),
                     "longitude": float(item["longitude"])})
    by_code = {(row["railroad"], row["station_code"]): row for row in rows}
    for key, (zone, branch) in EXPECTED_STATIONS.items():
        row = by_code.get(key)
        if row is None or (row["fare_zone"], row["branch"]) != (zone, branch):
            raise ValueError(f"Reviewed station mapping changed: {key}")
    return sorted(rows, key=lambda row: (row["railroad"], row["station_code"]))


def parquet_bytes(rows: list[dict]) -> bytes:
    import pyarrow as pa
    import pyarrow.parquet as pq

    schema = pa.schema([
        ("railroad", pa.string()), ("station_code", pa.string()),
        ("station_name", pa.string()), ("branch", pa.string()),
        ("fare_zone", pa.int32()), ("latitude", pa.float64()),
        ("longitude", pa.float64()),
    ])
    output = BytesIO()
    pq.write_table(pa.Table.from_pylist(rows, schema=schema), output, compression="snappy")
    return output.getvalue()


def json_bytes(value: dict) -> bytes:
    return (json.dumps(value, indent=2, sort_keys=True) + "\n").encode()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bucket", default=os.getenv("TRANSITIQ_S3_BUCKET"))
    parser.add_argument("--profile", default=os.getenv("AWS_PROFILE", "transitiq"))
    parser.add_argument("--region", default=os.getenv("AWS_REGION", "us-east-1"))
    parser.add_argument("--publish", action="store_true")
    args = parser.parse_args()
    if args.publish and not args.bucket:
        parser.error("Pass --bucket before --publish")

    raw_body = fetch(SOURCE_URL)
    metadata = json.loads(fetch(METADATA_URL))
    rows = clean(json.loads(raw_body))
    counts = dict(sorted(Counter(row["railroad"] for row in rows).items()))
    if metadata.get("id") != SOURCE_ID or not metadata.get("rowsUpdatedAt"):
        raise ValueError("Rail-station publisher revision metadata is missing")
    revision = datetime.fromtimestamp(metadata["rowsUpdatedAt"], timezone.utc).isoformat()
    silver = parquet_bytes(rows)
    print(f"PASS: {len(rows)} unique rail stations with fare zones: {counts}")
    print(f"Publisher revision: {revision}")
    if not args.publish:
        print("Preview only. Add --publish to save Bronze, Silver, and quality report.")
        return

    client = s3_client(args.profile, args.region)
    client.head_bucket(Bucket=args.bucket)
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid4().hex[:8]
    bronze = f"bronze/mta/references/rail-stations/source_id={SOURCE_ID}/run_id={run_id}"
    silver_key = f"silver/mta/references/rail-stations/version={run_id}/records.parquet"
    report_key = f"quality/mta/references/rail-stations/version={run_id}/report.json"
    manifest = {"status": "passed", "source_id": SOURCE_ID, "run_id": run_id,
                "source_url": SOURCE_URL, "metadata_url": METADATA_URL,
                "source_rows_updated_at_utc": revision,
                "retrieved_at_utc": datetime.now(timezone.utc).isoformat(),
                "row_count": len(rows), "response_file": "response.json",
                "response_bytes": len(raw_body),
                "response_sha256": hashlib.sha256(raw_body).hexdigest()}
    report = {"status": "passed", "source_id": SOURCE_ID, "bronze_run_id": run_id,
              "row_count": len(rows), "railroad_counts": counts,
              "reviewed_station_codes": len(EXPECTED_STATIONS),
              "silver_sha256": hashlib.sha256(silver).hexdigest(),
              "source_rows_updated_at_utc": revision}
    put_immutable(client, args.bucket, f"{bronze}/response.json", raw_body, "application/json")
    put_immutable(client, args.bucket, f"{bronze}/manifest.json", json_bytes(manifest),
                  "application/json")
    put_immutable(client, args.bucket, silver_key, silver, "application/octet-stream")
    put_immutable(client, args.bucket, report_key, json_bytes(report), "application/json")
    print(f"PASS: s3://{args.bucket}/{bronze}/manifest.json")
    print(f"PASS: s3://{args.bucket}/{silver_key}")
    print(f"PASS: s3://{args.bucket}/{report_key}")


if __name__ == "__main__":
    main()
