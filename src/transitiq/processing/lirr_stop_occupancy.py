"""Turn one approved LIRR stop month into compact Silver and checked Gold."""

import argparse
from collections import defaultdict
from datetime import date
from decimal import Decimal
import gzip
import hashlib
from io import BytesIO
import json
import os

from src.transitiq.ingestion.lirr_stop_occupancy import SOURCE_ID, check_page
from src.transitiq.processing.lirr_trip_occupancy import json_bytes
from src.transitiq.s3_store import put_immutable, read_bytes, s3_client, split_s3_uri


def read_bronze(client, bucket: str, prefix: str) -> tuple[list[dict], dict]:
    """Trust only complete pages whose sizes and hashes match the manifest."""
    manifest = json.loads(read_bytes(client, bucket, prefix + "/manifest.json"))
    month, run_id = manifest["service_month"], manifest["run_id"]
    expected = (f"bronze/mta/occupancy/lirr-stop/source_id={SOURCE_ID}/"
                f"month={month}/run_id={run_id}")
    if (prefix != expected or manifest["status"] != "passed"
            or manifest["source_id"] != SOURCE_ID):
        raise ValueError("Bronze manifest does not approve this stop month")
    rows, seen = [], set()
    counts = {name: 0 for name in ("reported", "flagged_estimate", "unavailable",
                                  "inconsistent_flag", "missing_stop_code")}
    largest_difference = Decimal(0)
    for page in manifest["pages"]:
        stored = read_bytes(client, bucket, prefix + "/" + page["file"])
        if len(stored) != page["stored_bytes"]:
            raise ValueError("Stored stop page size differs from its manifest")
        body = gzip.decompress(stored)
        if (len(body) != page["response_bytes"]
                or hashlib.sha256(body).hexdigest() != page["response_sha256"]):
            raise ValueError("Stop page content differs from its manifest")
        page_rows = json.loads(body)
        if len(page_rows) != page["row_count"]:
            raise ValueError("Stop page row count differs from its manifest")
        observed = check_page(page_rows, month, seen)
        for name in counts:
            counts[name] += observed[name]
        largest_difference = max(
            largest_difference, Decimal(observed["largest_load_capacity_ratio_difference"]))
        rows.extend(page_rows)
    if (len(rows) != manifest["row_count"] or counts != manifest["load_states"]
            or largest_difference != Decimal(
                manifest["largest_load_capacity_ratio_difference"])):
        raise ValueError("Stop rows do not reconcile with the Bronze manifest")
    return rows, manifest


def clean_rows(raw: list[dict], run_id: str) -> list[dict]:
    """Keep one row per trip stop, including unavailable and estimated loads."""
    clean = []
    for row in raw:
        has_load = row.get("total_passengers") is not None
        flag = int(row["missing_load_data"])
        state = ("unavailable" if not has_load else
                 "flagged_estimate" if flag else "reported")
        clean.append({
            "unique_trip": row["unique_trip"],
            "service_date": date.fromisoformat(row["service_date"][:10]),
            "stop_order": int(row["stop_order"]),
            "stop_code": row.get("stop_code"),
            "stop_name": row.get("stop_name"),
            "total_passengers": int(row["total_passengers"]) if has_load else None,
            "train_occupancy_fraction": (Decimal(row["train_occupancy"])
                                         if has_load else None),
            "train_capacity": int(row["train_capacity"]),
            "missing_load_data": flag,
            "load_state": state,
            "source_id": SOURCE_ID,
            "bronze_run_id": run_id,
        })
    clean.sort(key=lambda row: (row["service_date"], row["unique_trip"],
                                row["stop_order"]))
    return clean


def silver_parquet(rows: list[dict]) -> bytes:
    import pyarrow as pa
    import pyarrow.parquet as pq

    schema = pa.schema([
        ("unique_trip", pa.string()), ("service_date", pa.date32()),
        ("stop_order", pa.int64()), ("stop_code", pa.string()),
        ("stop_name", pa.string()), ("total_passengers", pa.int64()),
        ("train_occupancy_fraction", pa.decimal128(38, 20)),
        ("train_capacity", pa.int64()), ("missing_load_data", pa.int64()),
        ("load_state", pa.string()), ("source_id", pa.string()),
        ("bronze_run_id", pa.string()),
    ])
    output = BytesIO()
    pq.write_table(pa.Table.from_pylist(rows, schema=schema), output,
                   compression="snappy")
    return output.getvalue()


def gold_metrics(rows: list[dict], manifest: dict) -> dict:
    """Count stop observations; onboard passengers are never summed across stops."""
    by_stop = defaultdict(lambda: {"stop_rows": 0, "reported": 0,
                                   "flagged_estimate": 0, "unavailable": 0,
                                   "above_80_pct_reported": 0,
                                   "above_80_pct_flagged": 0})
    ranked = []
    for row in rows:
        group = by_stop[(row["stop_code"], row["stop_name"])]
        group["stop_rows"] += 1
        state = row["load_state"]
        group[state] += 1
        if state != "unavailable":
            above = row["train_occupancy_fraction"] > Decimal("0.8")
            group["above_80_pct_" + ("reported" if state == "reported"
                                      else "flagged")] += above
            ranked.append(row)
    stops = [{"stop_code": code, "stop_name": name, **values}
             for (code, name), values in sorted(
                 by_stop.items(), key=lambda item: ((item[0][1] or ""),
                                                   (item[0][0] or "")))]
    highest = sorted(ranked, key=lambda row: (
        -row["train_occupancy_fraction"], row["service_date"],
        row["unique_trip"], row["stop_order"]))[:20]
    return {
        "source_id": SOURCE_ID, "source_url": manifest["source_url"],
        "bronze_run_id": manifest["run_id"],
        "service_month": manifest["service_month"],
        "source_rows_updated_at_utc": manifest["source_rows_updated_at_utc"],
        "retrieved_at_utc": manifest["retrieved_at_utc"],
        "measure": "onboard train occupancy after departure from each stop",
        "note": "One row is one trip stop. Onboard passengers must not be added across stops. Flagged estimates and unavailable loads remain visible separately.",
        "totals": {"stop_rows": len(rows), "distinct_trips": len({r["unique_trip"] for r in rows}),
                   **{state: sum(r["load_state"] == state for r in rows)
                      for state in ("reported", "flagged_estimate", "unavailable")}},
        "by_stop": stops,
        "highest_published_stop_loads": [{
            "unique_trip": row["unique_trip"],
            "service_date": row["service_date"].isoformat(),
            "stop_order": row["stop_order"], "stop_name": row["stop_name"],
            "occupancy_pct": format(row["train_occupancy_fraction"] * 100, ".2f"),
            "total_passengers": row["total_passengers"],
            "train_capacity": row["train_capacity"],
            "load_state": row["load_state"],
        } for row in highest],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bronze-run", required=True)
    parser.add_argument("--profile", default=os.getenv("AWS_PROFILE", "transitiq"))
    parser.add_argument("--region", default=os.getenv("AWS_REGION", "us-east-1"))
    parser.add_argument("--publish", action="store_true")
    args = parser.parse_args()
    bucket, prefix = split_s3_uri(args.bronze_run.rstrip("/"))
    client = s3_client(args.profile, args.region)
    raw, manifest = read_bronze(client, bucket, prefix)
    rows = clean_rows(raw, manifest["run_id"])
    if manifest["load_states"]["inconsistent_flag"]:
        raise ValueError("A source row has no load despite claiming no missing load data")
    if Decimal(manifest["largest_load_capacity_ratio_difference"]) > Decimal("0.01"):
        raise ValueError("Published occupancy differs materially from load/capacity")
    metrics = gold_metrics(rows, manifest)
    parquet = silver_parquet(rows)
    if (sum(item["stop_rows"] for item in metrics["by_stop"]) != len(rows)
            or sum(metrics["totals"][state] for state in
                   ("reported", "flagged_estimate", "unavailable")) != len(rows)):
        raise ValueError("Stop summary does not reconcile with Silver")
    month, run_id = manifest["service_month"], manifest["run_id"]
    silver_key = (f"silver/mta/occupancy/lirr-stop/month={month}/"
                  f"version={run_id}/records.parquet")
    quality_key = (f"quality/mta/occupancy/lirr-stop/month={month}/"
                   f"version={run_id}/report.json")
    gold_prefix = f"gold/occupancy/lirr-stop/month={month}/version={run_id}"
    metrics_body = json_bytes(metrics)
    quality = {"status": "passed", "service_month": month, "source_id": SOURCE_ID,
               "bronze_run_id": run_id, "silver_rows": len(rows),
               "load_states": manifest["load_states"],
               "silver_sha256": hashlib.sha256(parquet).hexdigest(),
               "largest_load_capacity_ratio_difference":
                   manifest["largest_load_capacity_ratio_difference"]}
    gold_manifest = {"status": "passed", "source_id": SOURCE_ID,
                     "service_month": month, "bronze_run_id": run_id,
                     "silver_path": f"s3://{bucket}/{silver_key}",
                     "quality_path": f"s3://{bucket}/{quality_key}",
                     "metrics_file": "metrics.json",
                     "metrics_sha256": hashlib.sha256(metrics_body).hexdigest(),
                     "stop_rows": len(rows)}
    print(f"PASS: {len(rows):,} stop rows; {metrics['totals']['distinct_trips']:,} trips")
    print(f"Load states: {manifest['load_states']}")
    print(f"Compact Silver Parquet: {len(parquet):,} bytes")
    if not args.publish:
        print("Checked only. Add --publish to save Silver, quality, and Gold.")
        return
    put_immutable(client, bucket, silver_key, parquet, "application/octet-stream")
    put_immutable(client, bucket, quality_key, json_bytes(quality), "application/json")
    put_immutable(client, bucket, f"{gold_prefix}/metrics.json", metrics_body,
                  "application/json")
    put_immutable(client, bucket, f"{gold_prefix}/manifest.json",
                  json_bytes(gold_manifest), "application/json")
    print(f"PASS: complete version at s3://{bucket}/{gold_prefix}/manifest.json")


if __name__ == "__main__":
    main()
