"""Clean one approved LIRR trip month and publish occupancy summaries."""

import argparse
from collections import defaultdict
from datetime import date
from decimal import Decimal
import gzip
import hashlib
from io import BytesIO
import json
import os

from src.transitiq.ingestion.lirr_trip_occupancy import SOURCE_ID, check_page
from src.transitiq.s3_store import put_immutable, read_bytes, s3_client, split_s3_uri


RATIO_WARNING_LIMIT = Decimal("0.01")


def json_bytes(value: dict) -> bytes:
    return (json.dumps(value, indent=2, sort_keys=True) + "\n").encode()


def read_bronze(client, bucket: str, prefix: str) -> tuple[list[dict], dict]:
    """Read every page listed in the completed Bronze manifest."""
    manifest = json.loads(read_bytes(client, bucket, prefix + "/manifest.json"))
    run_id = prefix.rsplit("/", 1)[-1].removeprefix("run_id=")
    month = manifest["service_month"]
    expected = (f"bronze/mta/occupancy/lirr-trip/source_id={SOURCE_ID}/"
                f"month={month}/run_id={run_id}")
    if (prefix != expected or manifest.get("status") != "passed"
            or manifest.get("source_id") != SOURCE_ID or manifest.get("run_id") != run_id):
        raise ValueError("Bronze manifest does not approve this trip month")
    rows, seen = [], set()
    missing_load = missing_branch = 0
    largest_difference = Decimal(0)
    for page in manifest["pages"]:
        stored = read_bytes(client, bucket, prefix + "/" + page["file"])
        if len(stored) != page["stored_bytes"]:
            raise ValueError("Compressed trip page size differs from its manifest")
        body = gzip.decompress(stored)
        if (len(body) != page["response_bytes"]
                or hashlib.sha256(body).hexdigest() != page["response_sha256"]):
            raise ValueError("Trip response page differs from its manifest")
        page_rows = json.loads(body)
        if len(page_rows) != page["row_count"]:
            raise ValueError("Trip response row count differs from its manifest")
        missing, branch_missing, difference = check_page(page_rows, month, seen)
        missing_load += missing
        missing_branch += branch_missing
        largest_difference = max(largest_difference, difference)
        rows.extend(page_rows)
    if (len(rows) != manifest["row_count"]
            or missing_load != manifest["missing_max_load_rows"]
            or missing_branch != manifest["missing_branch_name_rows"]
            or largest_difference != Decimal(manifest["largest_load_capacity_ratio_difference"])):
        raise ValueError("Trip page measurements differ from the Bronze manifest")
    return rows, manifest


def clean_rows(raw: list[dict], manifest: dict) -> list[dict]:
    """Keep analysis fields and missing maxima; leave verbose source text in Bronze."""
    rows = []
    for item in raw:
        has_maximum = item.get("max_occupancy") is not None
        rows.append({
            "unique_trip": item["unique_trip"],
            "service_date": date.fromisoformat(item["service_date"][:10]),
            "trip_id": item.get("trip_id"),
            "direction": item.get("direction"),
            "scheduled_start_local": item.get("scheduled_time_start"),
            "origin_station_name": item.get("trip_origin_station_name"),
            "destination_station_name": item.get("trip_destination_station"),
            "max_passengers": (int(item["max_passengers"]) if has_maximum else None),
            "max_occupancy_fraction": (Decimal(item["max_occupancy"])
                                       if has_maximum else None),
            "car_count": int(item["car_count"]) if item.get("car_count") else None,
            "train_capacity": int(item["train_capacity"]),
            "max_stop_name": item.get("max_stop_name"),
            "model": item.get("model"),
            "branch_id": item.get("branch_id"),
            "branch_name": item.get("branch_name"),
            "load_state": "published_maximum" if has_maximum else "missing_maximum",
            "source_id": SOURCE_ID, "bronze_run_id": manifest["run_id"],
        })
    rows.sort(key=lambda row: (row["service_date"], row["unique_trip"]))
    return rows


def silver_parquet(rows: list[dict]) -> bytes:
    import pyarrow as pa
    import pyarrow.parquet as pq

    schema = pa.schema([
        ("unique_trip", pa.string()), ("service_date", pa.date32()),
        ("trip_id", pa.string()), ("direction", pa.string()),
        ("scheduled_start_local", pa.string()),
        ("origin_station_name", pa.string()), ("destination_station_name", pa.string()),
        ("max_passengers", pa.int64()),
        ("max_occupancy_fraction", pa.decimal128(38, 20)),
        ("car_count", pa.int64()), ("train_capacity", pa.int64()),
        ("max_stop_name", pa.string()), ("model", pa.string()),
        ("branch_id", pa.string()), ("branch_name", pa.string()),
        ("load_state", pa.string()),
        ("source_id", pa.string()), ("bronze_run_id", pa.string()),
    ])
    buffer = BytesIO()
    pq.write_table(pa.Table.from_pylist(rows, schema=schema), buffer, compression="snappy")
    return buffer.getvalue()


def gold_metrics(rows: list[dict], manifest: dict) -> dict:
    """Count trips by published load state and rank measured maxima only."""
    groups = defaultdict(lambda: [0, 0, 0, 0])
    measured = []
    for row in rows:
        group = groups[(row["branch_id"], row["branch_name"])]
        group[0] += 1
        if row["load_state"] == "missing_maximum":
            group[2] += 1
            continue
        group[1] += 1
        fraction = row["max_occupancy_fraction"]
        group[3] += fraction > Decimal("0.8")
        measured.append(row)
    branches = [{
        "branch_id": branch_id, "branch_name": branch_name,
        "trip_rows": values[0], "trips_with_published_maximum": values[1],
        "trips_missing_maximum": values[2], "trips_above_80_pct": values[3],
    } for (branch_id, branch_name), values in sorted(
        groups.items(), key=lambda item: ((item[0][1] or ""), (item[0][0] or "")))]
    top = sorted(measured, key=lambda row: (
        -row["max_occupancy_fraction"], row["unique_trip"]))[:20]
    top_trips = [{
        "unique_trip": row["unique_trip"],
        "service_date": row["service_date"].isoformat(),
        "branch_name": row["branch_name"],
        "max_occupancy_pct": format(row["max_occupancy_fraction"] * 100, ".2f"),
        "max_passengers": row["max_passengers"],
        "train_capacity": row["train_capacity"],
        "max_stop_name": row["max_stop_name"],
    } for row in top]
    return {
        "source_id": SOURCE_ID, "source_url": manifest["source_url"],
        "bronze_run_id": manifest["run_id"],
        "source_rows_updated_at_utc": manifest["source_rows_updated_at_utc"],
        "retrieved_at_utc": manifest["retrieved_at_utc"],
        "service_month": manifest["service_month"],
        "measure": "published maximum onboard occupancy per supported trip",
        "note": "Occupancy is onboard load divided by capacity, not station boardings. A trip maximum may depend on estimated stop loads; that status needs the stop-level source. Missing maxima are excluded from the above-80% count.",
        "totals": {
            "trip_rows": len(rows),
            "trips_with_published_maximum": len(measured),
            "trips_missing_maximum": len(rows) - len(measured),
            "trips_above_80_pct": sum(item["trips_above_80_pct"] for item in branches),
        },
        "by_branch": branches, "top_trips": top_trips,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bronze-run", required=True, help="S3 folder ending in run_id=...")
    parser.add_argument("--profile", default=os.getenv("AWS_PROFILE", "transitiq"))
    parser.add_argument("--region", default=os.getenv("AWS_REGION", "us-east-1"))
    parser.add_argument("--publish", action="store_true")
    args = parser.parse_args()
    bucket, prefix = split_s3_uri(args.bronze_run.rstrip("/"))
    if not prefix.rsplit("/", 1)[-1].startswith("run_id="):
        parser.error("--bronze-run must end with run_id=...")
    client = s3_client(args.profile, args.region)
    raw, manifest = read_bronze(client, bucket, prefix)
    rows = clean_rows(raw, manifest)
    parquet = silver_parquet(rows)
    gold = gold_metrics(rows, manifest)
    totals = gold["totals"]
    if (totals["trip_rows"] != manifest["row_count"]
            or totals["trips_missing_maximum"] != manifest["missing_max_load_rows"]
            or sum(row["trip_rows"] for row in gold["by_branch"]) != len(rows)):
        raise ValueError("Gold counts differ from approved Bronze")
    if Decimal(manifest["largest_load_capacity_ratio_difference"]) > RATIO_WARNING_LIMIT:
        raise ValueError("Published occupancy differs materially from load/capacity")
    run_id, month = manifest["run_id"], manifest["service_month"]
    silver_key = (f"silver/mta/occupancy/lirr-trip/month={month}/"
                  f"version={run_id}/records.parquet")
    quality_key = (f"quality/mta/occupancy/lirr-trip/month={month}/"
                   f"version={run_id}/report.json")
    gold_prefix = f"gold/occupancy/lirr-trip/month={month}/version={run_id}"
    report = {"status": "passed", "source_id": SOURCE_ID, "bronze_run_id": run_id,
              "service_month": month, "silver_sha256": hashlib.sha256(parquet).hexdigest(),
              "trip_rows": len(rows), "missing_maximum": totals["trips_missing_maximum"],
              "missing_branch_name": manifest["missing_branch_name_rows"],
              "trips_above_80_pct": totals["trips_above_80_pct"],
              "largest_load_capacity_ratio_difference":
                  manifest["largest_load_capacity_ratio_difference"]}
    metrics_body = json_bytes(gold)
    gold_manifest = {
        "status": "passed", "source_id": SOURCE_ID, "bronze_run_id": run_id,
        "service_month": month, "silver_path": f"s3://{bucket}/{silver_key}",
        "quality_path": f"s3://{bucket}/{quality_key}",
        "metrics_file": "metrics.json",
        "metrics_sha256": hashlib.sha256(metrics_body).hexdigest(),
        "trip_rows": len(rows), "branch_groups": len(gold["by_branch"]),
    }
    print(f"PASS: {len(rows):,} Silver trip rows; "
          f"{totals['trips_missing_maximum']:,} missing maxima; "
          f"{totals['trips_above_80_pct']:,} above 80%")
    print(f"Compact Silver Parquet: {len(parquet):,} bytes")
    if not args.publish:
        print("Checked only. Add --publish to save Silver, quality, and Gold.")
        return
    put_immutable(client, bucket, silver_key, parquet, "application/octet-stream")
    put_immutable(client, bucket, quality_key, json_bytes(report), "application/json")
    put_immutable(client, bucket, f"{gold_prefix}/metrics.json", metrics_body, "application/json")
    put_immutable(client, bucket, f"{gold_prefix}/manifest.json", json_bytes(gold_manifest),
                  "application/json")
    print(f"PASS: complete version at s3://{bucket}/{gold_prefix}/manifest.json")


if __name__ == "__main__":
    main()
