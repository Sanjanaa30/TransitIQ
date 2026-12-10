"""Export one checked LIRR trip/stop month for the Ridership page.

Reads approved Gold manifests, quality reports, and compact Silver Parquet.
AWS is read only. Run from the repository root after AWS login.
"""

import argparse
from collections import defaultdict
from decimal import Decimal
import hashlib
from io import BytesIO
import json
from pathlib import Path
from urllib.parse import urlparse

import boto3
import pyarrow.parquet as pq

from src.transitiq.s3_store import read_bytes


OUTPUT = Path("web/public/data/ridership-occupancy.json")
SOURCE_IDS = {"trip": "73th-g5ad", "stop": "hb2b-cimm"}


def months_between(first: str, last: str):
    year, month = map(int, first.split("-"))
    end_year, end_month = map(int, last.split("-"))
    while (year, month) <= (end_year, end_month):
        yield f"{year:04d}-{month:02d}"
        month += 1
        if month == 13:
            year, month = year + 1, 1


def checked_month(s3, glue, bucket: str, kind: str, month: str):
    root = f"gold/occupancy/lirr-{kind}/month={month}/version="
    listed = s3.list_objects_v2(Bucket=bucket, Prefix=root, Delimiter="/")
    versions = [item["Prefix"].rstrip("/").rsplit("version=", 1)[-1]
                for item in listed.get("CommonPrefixes", [])]
    if listed.get("IsTruncated") or not versions:
        raise ValueError(f"No approved {kind} month: {month}")
    try:
        partition = glue.get_partition(DatabaseName="transitiq_dev",
                                       TableName=f"lirr_{kind}_occupancy",
                                       PartitionValues=[month])["Partition"]
    except glue.exceptions.EntityNotFoundException:
        if len(versions) != 1:
            raise ValueError(f"Multiple {kind} versions and no active Athena partition")
        version = versions[0]
    else:
        location = partition["StorageDescriptor"]["Location"]
        version = location.rsplit("version=", 1)[-1].strip("/") if "version=" in location else ""
        if version not in versions:
            raise ValueError(f"Athena {kind} partition points outside approved versions")
    base = f"mta/occupancy/lirr-{kind}/month={month}/version={version}"
    gold = f"gold/occupancy/lirr-{kind}/month={month}/version={version}"
    manifest = json.loads(read_bytes(s3, bucket, gold + "/manifest.json"))
    quality = json.loads(read_bytes(s3, bucket, "quality/" + base + "/report.json"))
    metrics_body = read_bytes(s3, bucket, gold + "/metrics.json")
    path = urlparse(manifest["silver_path"])
    expected_silver = "silver/" + base + "/records.parquet"
    if (manifest.get("status") != "passed" or quality.get("status") != "passed"
            or manifest.get("source_id") != SOURCE_IDS[kind]
            or quality.get("source_id") != SOURCE_IDS[kind]
            or manifest.get("service_month") != month or quality.get("service_month") != month
            or manifest.get("bronze_run_id") != version
            or quality.get("bronze_run_id") != version
            or path.scheme != "s3" or path.netloc != bucket
            or path.path.lstrip("/") != expected_silver
            or hashlib.sha256(metrics_body).hexdigest() != manifest.get("metrics_sha256")):
        raise ValueError(f"Gold, quality and Silver scope disagree for {kind} {month}")
    silver_body = read_bytes(s3, bucket, expected_silver)
    if hashlib.sha256(silver_body).hexdigest() != quality.get("silver_sha256"):
        raise ValueError(f"Silver {kind} hash differs from quality report")
    rows = pq.read_table(BytesIO(silver_body)).to_pylist()
    metrics = json.loads(metrics_body)
    if len(rows) != metrics["totals"]["trip_rows" if kind == "trip" else "stop_rows"]:
        raise ValueError(f"Silver {kind} row count differs from Gold")
    return rows, metrics, version


def build(trips: list[dict], stops: list[dict], trip_metrics: dict,
          stop_metrics: dict, month: str, versions: dict) -> dict:
    by_trip = defaultdict(list)
    for row in stops:
        by_trip[row["unique_trip"]].append(row)
    ranked = sorted((row for row in trips if row["max_occupancy_fraction"] is not None
                     and row["unique_trip"] in by_trip),
                    key=lambda row: (-row["max_occupancy_fraction"], row["unique_trip"]))
    selected = []
    for trip in ranked[:30]:
        trip_stops = sorted(by_trip[trip["unique_trip"]], key=lambda row: row["stop_order"])
        selected.append({
            "id": trip["unique_trip"], "date": trip["service_date"].isoformat(),
            "branch": trip["branch_name"], "origin": trip["origin_station_name"],
            "destination": trip["destination_station_name"],
            "scheduledStart": (trip["scheduled_start_local"].split("T", 1)[-1][:5]
                               if trip["scheduled_start_local"] else None),
            "maxOccupancyPct": float(trip["max_occupancy_fraction"] * 100),
            "maxPassengers": trip["max_passengers"],
            "maxStop": trip["max_stop_name"],
            "stops": [{"name": row["stop_name"], "order": row["stop_order"],
                       "passengers": row["total_passengers"],
                       "occupancyPct": (float(row["train_occupancy_fraction"] * 100)
                                        if row["train_occupancy_fraction"] is not None else None),
                       "state": row["load_state"]} for row in trip_stops],
        })
    if not selected:
        raise ValueError("No measured trip joins to the selected stop month")
    trip_totals = trip_metrics["totals"]
    stop_totals = stop_metrics["totals"]
    if (trip_totals["trip_rows"] != len(trips) or stop_totals["stop_rows"] != len(stops)
            or trip_totals["trips_missing_maximum"] != sum(
                row["max_occupancy_fraction"] is None for row in trips)
            or any(stop_totals[state] != sum(row["load_state"] == state for row in stops)
                   for state in ("reported", "flagged_estimate", "unavailable"))
            or trip_totals["trips_above_80_pct"] != sum(
                row["max_occupancy_fraction"] is not None
                and row["max_occupancy_fraction"] > Decimal("0.8") for row in trips)):
        raise ValueError("Trip/stop totals do not reconcile")
    return {"status": "approved", "month": month, "versions": versions,
            "sourceRevisions": {"trip": trip_metrics["source_rows_updated_at_utc"],
                                "stop": stop_metrics["source_rows_updated_at_utc"]},
            "tripTotals": trip_totals, "stopTotals": stop_totals,
            "topMeasuredTripsWithStops": selected}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bucket", required=True)
    parser.add_argument("--start-month", default="2024-01")
    parser.add_argument("--end-month", default="2026-09")
    parser.add_argument("--profile", default="transitiq")
    parser.add_argument("--region", default="us-east-1")
    args = parser.parse_args()
    months = list(months_between(args.start_month, args.end_month))
    if not months or months[0] > months[-1]:
        parser.error("Choose an ordered month range")
    session = boto3.Session(profile_name=args.profile, region_name=args.region)
    s3, glue = session.client("s3"), session.client("glue")
    results = []
    for month in months:
        trips, trip_metrics, trip_version = checked_month(s3, glue, args.bucket, "trip", month)
        stops, stop_metrics, stop_version = checked_month(s3, glue, args.bucket, "stop", month)
        result = build(trips, stops, trip_metrics, stop_metrics, month,
                       {"trip": trip_version, "stop": stop_version})
        results.append(result)
        print(f"Checked {month}: {len(trips):,} trips; {len(stops):,} stops; "
              f"{len(result['topMeasuredTripsWithStops'])} examples", flush=True)
    output = {"status": "approved", "coverage": {"startMonth": months[0],
                                                  "endMonth": months[-1]},
              "months": results}
    OUTPUT.write_text(json.dumps(output, ensure_ascii=False, separators=(",", ":")) + "\n",
                      encoding="utf-8")
    print(f"PASS: {len(results)} checked trip/stop months -> {OUTPUT}")


if __name__ == "__main__":
    main()
