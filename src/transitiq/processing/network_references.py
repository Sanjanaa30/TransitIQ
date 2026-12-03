"""Snapshot Subway complexes, physical stations, and rail branch map references."""

import argparse
from collections import Counter
from datetime import datetime, timezone
import gzip
import hashlib
from io import BytesIO
import json
import os
from urllib.request import Request, urlopen
from uuid import uuid4

import pyarrow as pa
import pyarrow.parquet as pq

from src.transitiq.s3_store import put_immutable, s3_client


SOURCES = {
    "subway-complexes": "5f5g-n3cz",
    "subway-stations": "39hk-dx4f",
    "rail-branches": "2vcb-zrh4",
}


def fetch(url: str, limit: int) -> bytes:
    """Bound each public API response; the branch map includes large geometry."""
    request = Request(url, headers={"User-Agent": "TransitIQ/1.0"})
    with urlopen(request, timeout=90) as response:
        body = response.read(limit + 1)
    if len(body) > limit:
        raise ValueError(f"Reference response exceeds {limit:,} bytes: {url}")
    return body


def source_snapshot(name: str, source_id: str) -> tuple[bytes, list[dict], dict]:
    url = f"https://data.ny.gov/resource/{source_id}.json?%24limit=1000"
    metadata_url = f"https://data.ny.gov/api/views/{source_id}.json"
    body = fetch(url, 12_000_000 if name == "rail-branches" else 2_000_000)
    metadata = json.loads(fetch(metadata_url, 2_000_000))
    rows = json.loads(body)
    if (not isinstance(rows, list) or len(rows) >= 1000
            or metadata.get("id") != source_id or not metadata.get("rowsUpdatedAt")):
        raise ValueError(f"Reference source or revision changed: {name}")
    info = {"source_id": source_id, "source_url": url,
            "metadata_url": metadata_url,
            "source_rows_updated_at_utc": datetime.fromtimestamp(
                metadata["rowsUpdatedAt"], timezone.utc).isoformat(),
            "row_count": len(rows), "response_bytes": len(body),
            "response_sha256": hashlib.sha256(body).hexdigest()}
    return body, rows, info


def clean_sources(source_rows: dict[str, list[dict]]) -> tuple[dict[str, list[dict]], dict]:
    """Check published IDs and keep one bridge row per distinct station ID."""
    complexes = source_rows["subway-complexes"]
    stations = source_rows["subway-stations"]
    branches = source_rows["rail-branches"]
    if not (400 <= len(complexes) <= 500 and 450 <= len(stations) <= 550
            and 15 <= len(branches) <= 30):
        raise ValueError("Reference source row counts changed materially")

    complex_rows, membership = [], set()
    for item in complexes:
        complex_id = item["complex_id"]
        ids = {value.strip() for value in item["station_ids"].split(";")}
        if not ids or "" in ids or not complex_id.isdigit():
            raise ValueError(f"Invalid complex membership: {complex_id}")
        membership.update((complex_id, station_id) for station_id in ids)
        borough = item["borough"]
        complex_rows.append({
            "complex_id": complex_id,
            "stop_name": item["stop_name"],
            "display_name": item.get("display_name"),
            "borough": borough,
            "service_id": "sir" if borough == "SI" else "subway",
            "published_station_count": int(item["number_of_stations_in_complex"]),
            "is_complex": item["is_complex"] == "true",
            "daytime_routes": item.get("daytime_routes"),
            "latitude": float(item["latitude"]),
            "longitude": float(item["longitude"]),
        })
    by_complex = {row["complex_id"]: row for row in complex_rows}
    if len(by_complex) != len(complex_rows):
        raise ValueError("Repeated complex ID")

    station_rows, gtfs_ids, station_ids, line_keys = [], set(), set(), set()
    for item in stations:
        complex_id, station_id = item["complex_id"], item["station_id"]
        key = (station_id, item["line"])
        gtfs_id = item["gtfs_stop_id"]
        if (complex_id not in by_complex or (complex_id, station_id) not in membership
                or key in line_keys or gtfs_id in gtfs_ids):
            raise ValueError(f"Station and complex IDs do not join uniquely: {key}")
        line_keys.add(key)
        gtfs_ids.add(gtfs_id)
        station_ids.add(station_id)
        station_rows.append({
            "station_id": station_id, "complex_id": complex_id,
            "gtfs_stop_id": gtfs_id, "stop_name": item["stop_name"],
            "division": item["division"], "line": item["line"],
            "borough": item["borough"],
            "service_id": by_complex[complex_id]["service_id"],
            "daytime_routes": item.get("daytime_routes"),
            "latitude": float(item["gtfs_latitude"]),
            "longitude": float(item["gtfs_longitude"]),
        })
    if membership != {(row["complex_id"], row["station_id"]) for row in station_rows}:
        raise ValueError("A listed complex member has no physical-station row")
    bridge_rows = [{"complex_id": complex_id, "station_id": station_id}
                   for complex_id, station_id in sorted(membership)]

    branch_rows = []
    for item in branches:
        object_id = item["object_id"]
        railroad = object_id.split("_", 1)[0]
        if (railroad not in {"LIRR", "MNR"} or not item.get("geometry")
                or not item.get("route_name") or not item.get("route_code")):
            raise ValueError(f"Incomplete rail branch map feature: {object_id}")
        branch_rows.append({
            "object_id": object_id, "railroad": railroad,
            "route_name": item["route_name"], "route_code": item["route_code"],
            "map_grouping": ("non_passenger_grouping" if item["route_code"] in {"CTZ", "CEN"}
                             else "rail_line_or_branch"),
        })
    if len({row["object_id"] for row in branch_rows}) != len(branch_rows):
        raise ValueError("Repeated rail branch map object ID")

    quality = {
        "complex_rows": len(complex_rows),
        "physical_station_rows": len(station_rows),
        "distinct_station_ids": len(station_ids),
        "station_line_duplicates_of_id": len(station_rows) - len(station_ids),
        "membership_rows": len(bridge_rows),
        "rail_branch_map_features": len(branch_rows),
        "physical_stations_by_service": dict(Counter(row["service_id"] for row in station_rows)),
        "note": "Three station IDs have two valid line rows. Rail map features include non-passenger groupings and lines not covered by the rail-station list.",
    }
    if (quality["station_line_duplicates_of_id"] != 3
            or quality["physical_stations_by_service"].get("sir") != 21):
        raise ValueError("Known station-line or SIR membership changed")
    tables = {"subway-complexes": complex_rows, "subway-stations": station_rows,
              "subway-complex-membership": bridge_rows, "rail-branches": branch_rows}
    return tables, quality


def parquet_bytes(name: str, rows: list[dict]) -> bytes:
    schemas = {
        "subway-complexes": pa.schema([
            ("complex_id", pa.string()), ("stop_name", pa.string()),
            ("display_name", pa.string()), ("borough", pa.string()),
            ("service_id", pa.string()), ("published_station_count", pa.int32()),
            ("is_complex", pa.bool_()), ("daytime_routes", pa.string()),
            ("latitude", pa.float64()), ("longitude", pa.float64()),
        ]),
        "subway-stations": pa.schema([
            ("station_id", pa.string()), ("complex_id", pa.string()),
            ("gtfs_stop_id", pa.string()), ("stop_name", pa.string()),
            ("division", pa.string()), ("line", pa.string()),
            ("borough", pa.string()), ("service_id", pa.string()),
            ("daytime_routes", pa.string()), ("latitude", pa.float64()),
            ("longitude", pa.float64()),
        ]),
        "subway-complex-membership": pa.schema([
            ("complex_id", pa.string()), ("station_id", pa.string()),
        ]),
        "rail-branches": pa.schema([
            ("object_id", pa.string()), ("railroad", pa.string()),
            ("route_name", pa.string()), ("route_code", pa.string()),
            ("map_grouping", pa.string()),
        ]),
    }
    output = BytesIO()
    pq.write_table(pa.Table.from_pylist(rows, schema=schemas[name]), output, compression="snappy")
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

    snapshots = {name: source_snapshot(name, source_id)
                 for name, source_id in SOURCES.items()}
    tables, checks = clean_sources({name: item[1] for name, item in snapshots.items()})
    parquet = {name: parquet_bytes(name, rows) for name, rows in tables.items()}
    print(f"PASS: network references: {checks}")
    if not args.publish:
        print("Preview only. Add --publish to save Bronze, Silver, and quality report.")
        return

    client = s3_client(args.profile, args.region)
    client.head_bucket(Bucket=args.bucket)
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid4().hex[:8]
    for name, (body, rows, info) in snapshots.items():
        prefix = f"bronze/mta/references/{name}/source_id={SOURCES[name]}/run_id={run_id}"
        compressed = gzip.compress(body)
        manifest = {**info, "status": "passed", "run_id": run_id,
                    "response_file": "response.json.gz",
                    "stored_bytes": len(compressed),
                    "stored_sha256": hashlib.sha256(compressed).hexdigest()}
        put_immutable(client, args.bucket, f"{prefix}/response.json.gz",
                      compressed, "application/gzip")
        put_immutable(client, args.bucket, f"{prefix}/manifest.json",
                      json_bytes(manifest), "application/json")
    for name, body in parquet.items():
        key = f"silver/mta/references/{name}/version={run_id}/records.parquet"
        put_immutable(client, args.bucket, key, body, "application/octet-stream")
    report = {"status": "passed", "run_id": run_id,
              "retrieved_at_utc": datetime.now(timezone.utc).isoformat(),
              "source_revisions": {name: item[2]["source_rows_updated_at_utc"]
                                   for name, item in snapshots.items()},
              "table_rows": {name: len(rows) for name, rows in tables.items()},
              "parquet_sha256": {name: hashlib.sha256(body).hexdigest()
                                 for name, body in parquet.items()}, **checks}
    report_key = f"quality/mta/references/network/version={run_id}/report.json"
    put_immutable(client, args.bucket, report_key, json_bytes(report), "application/json")
    print(f"PASS: network reference version {run_id}")
    print(f"PASS: s3://{args.bucket}/{report_key}")


if __name__ == "__main__":
    main()
