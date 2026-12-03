"""Clean approved Metro-North service reliability Bronze and publish counts."""

import argparse
from datetime import date
from decimal import Decimal
import hashlib
from io import BytesIO
import json
import os

from src.transitiq.ingestion.metro_north_reliability import SOURCE_ID, checked_rows
from src.transitiq.s3_store import put_immutable, read_bytes, s3_client, split_s3_uri


def json_bytes(value: dict) -> bytes:
    return (json.dumps(value, indent=2, sort_keys=True) + "\n").encode()


def read_bronze(client, bucket: str, prefix: str) -> tuple[list[dict], dict]:
    """Verify the source response and manifest describe the same completed run."""
    manifest = json.loads(read_bytes(client, bucket, prefix + "/manifest.json"))
    run_id = prefix.rsplit("/", 1)[-1].removeprefix("run_id=")
    expected = (f"bronze/mta/reliability/metro-north-service/source_id={SOURCE_ID}/"
                f"period={manifest['requested_start_month']}_to_"
                f"{manifest['requested_end_month']}/run_id={run_id}")
    if (prefix != expected or manifest.get("status") != "passed"
            or manifest.get("source_id") != SOURCE_ID or manifest.get("run_id") != run_id
            or manifest.get("response_file") != "response.json"):
        raise ValueError("Bronze manifest does not approve this reliability run")
    body = read_bytes(client, bucket, prefix + "/response.json")
    if (len(body) != manifest.get("response_bytes")
            or hashlib.sha256(body).hexdigest() != manifest.get("response_sha256")):
        raise ValueError("Bronze response differs from its manifest")
    raw = json.loads(body)
    observed = checked_rows(raw, manifest["requested_start_month"],
                            manifest["requested_end_month"])
    if any(manifest.get(key) != value for key, value in observed.items()):
        raise ValueError("Bronze source counts differ from its manifest")
    return raw, manifest


def clean_rows(raw: list[dict], manifest: dict) -> list[dict]:
    """Keep both territories and preserve the source's optional delay field."""
    rows = []
    for item in raw:
        optional = item.get("_4mto6mtraindelays")
        rows.append({
            "month_start": date.fromisoformat(item["month"][:10]),
            "service_territory": item["service_territory"],
            "major_incidents": int(item["majorincidents"]),
            "four_to_six_minute_delay_fraction": (
                Decimal(optional) if optional is not None else None),
            "published_average_delay_per_late_train": Decimal(
                item["avgdelayperlatetrain"]),
            "trains_over_15_minutes_late": int(item["nooftrainsover15minslate"]),
            "short_trains": int(item["noofshorttrains"]),
            "source_id": SOURCE_ID, "bronze_run_id": manifest["run_id"],
            "bronze_sha256": manifest["response_sha256"],
            "source_revision_utc": manifest["source_rows_updated_at_utc"],
            "retrieved_at_utc": manifest["retrieved_at_utc"],
        })
    rows.sort(key=lambda row: (row["month_start"], row["service_territory"]))
    return rows


def silver_parquet(rows: list[dict]) -> bytes:
    import pyarrow as pa
    import pyarrow.parquet as pq

    schema = pa.schema([
        ("month_start", pa.date32()), ("service_territory", pa.string()),
        ("major_incidents", pa.int64()),
        ("four_to_six_minute_delay_fraction", pa.decimal128(38, 18)),
        ("published_average_delay_per_late_train", pa.decimal128(38, 18)),
        ("trains_over_15_minutes_late", pa.int64()), ("short_trains", pa.int64()),
        ("source_id", pa.string()), ("bronze_run_id", pa.string()),
        ("bronze_sha256", pa.string()), ("source_revision_utc", pa.string()),
        ("retrieved_at_utc", pa.string()),
    ])
    buffer = BytesIO()
    pq.write_table(pa.Table.from_pylist(rows, schema=schema), buffer, compression="snappy")
    return buffer.getvalue()


def gold_metrics(rows: list[dict], manifest: dict) -> dict:
    """Publish directly comparable counts for each territory and month."""
    monthly = [{
        "month": row["month_start"].strftime("%Y-%m"),
        "service_territory": row["service_territory"],
        "major_incidents": row["major_incidents"],
        "trains_over_15_minutes_late": row["trains_over_15_minutes_late"],
        "short_trains": row["short_trains"],
    } for row in rows]
    return {
        "source_id": SOURCE_ID, "source_url": manifest["source_url"],
        "bronze_run_id": manifest["run_id"],
        "source_rows_updated_at_utc": manifest["source_rows_updated_at_utc"],
        "retrieved_at_utc": manifest["retrieved_at_utc"],
        "coverage": {"first_month": manifest["first_observed_month"],
                     "last_month": manifest["last_observed_month"],
                     "observed_months": manifest["observed_months"]},
        "note": "East and West are separate territories. Counts are published monthly; they are not alert events. The publisher's average-delay field is retained in Silver without assigning an unconfirmed unit.",
        "monthly_by_territory": monthly,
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
    missing = sum(row["four_to_six_minute_delay_fraction"] is None for row in rows)
    if (len(gold["monthly_by_territory"]) != len(rows)
            or missing != manifest["missing_4_to_6_min_delay_values"]):
        raise ValueError("Gold rows or null delay values differ from approved Bronze")
    run_id = manifest["run_id"]
    silver_key = f"silver/mta/reliability/metro-north-service/version={run_id}/records.parquet"
    quality_key = f"quality/mta/reliability/metro-north-service/version={run_id}/report.json"
    gold_prefix = f"gold/reliability/metro-north-service/version={run_id}"
    report = {"status": "passed", "source_id": SOURCE_ID, "bronze_run_id": run_id,
              "bronze_sha256": manifest["response_sha256"],
              "silver_sha256": hashlib.sha256(parquet).hexdigest(),
              "row_count": len(rows), "territory_months": manifest["observed_months"],
              "missing_4_to_6_min_delay_values": missing,
              "coverage": gold["coverage"]}
    metrics_body = json_bytes(gold)
    gold_manifest = {
        "status": "passed", "source_id": SOURCE_ID, "bronze_run_id": run_id,
        "silver_path": f"s3://{bucket}/{silver_key}",
        "quality_path": f"s3://{bucket}/{quality_key}",
        "metrics_file": "metrics.json",
        "metrics_sha256": hashlib.sha256(metrics_body).hexdigest(),
        "monthly_rows": len(gold["monthly_by_territory"]),
        "coverage": gold["coverage"],
    }
    print(f"PASS: {len(rows)} cleaned Metro-North service reliability rows")
    print(f"Missing optional 4-to-6-minute delay values preserved: {missing}")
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
