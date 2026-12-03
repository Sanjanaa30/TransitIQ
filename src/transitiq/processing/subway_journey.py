"""Clean approved Subway journey Bronze data and publish monthly metrics."""

import argparse
from collections import defaultdict
from datetime import date
from decimal import Decimal
import hashlib
from io import BytesIO
import json
import os

from src.transitiq.ingestion.subway_journey import SOURCE_ID, checked_rows
from src.transitiq.s3_store import put_immutable, read_bytes, s3_client, split_s3_uri


NUMBERS = ("num_passengers", "additional_platform_time", "additional_train_time",
           "total_apt", "total_att", "over_five_mins", "over_five_mins_perc",
           "customer_journey_time")


def json_bytes(value: dict) -> bytes:
    return (json.dumps(value, indent=2, sort_keys=True) + "\n").encode()


def read_bronze(client, bucket: str, prefix: str) -> tuple[list[dict], dict]:
    """Accept only the source response approved by this run's manifest."""
    manifest = json.loads(read_bytes(client, bucket, prefix + "/manifest.json"))
    run_id = prefix.rsplit("/", 1)[-1].removeprefix("run_id=")
    expected = (f"bronze/mta/reliability/subway-customer-journey/source_id={SOURCE_ID}/"
                f"period={manifest['requested_start_month']}_to_"
                f"{manifest['requested_end_month']}/run_id={run_id}")
    if (prefix != expected or manifest.get("status") != "passed"
            or manifest.get("source_id") != SOURCE_ID or manifest.get("run_id") != run_id
            or manifest.get("response_file") != "response.json"):
        raise ValueError("Bronze manifest does not approve this journey run")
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
    """Parse numeric measures and retain signed extra-time values."""
    rows = []
    for item in raw:
        row = {
            "month_start": date.fromisoformat(item["month"][:10]),
            "division": item["division"], "line": item["line"],
            "period": item["period"],
            "source_id": SOURCE_ID, "bronze_run_id": manifest["run_id"],
            "bronze_sha256": manifest["response_sha256"],
            "source_revision_utc": manifest["source_rows_updated_at_utc"],
            "retrieved_at_utc": manifest["retrieved_at_utc"],
        }
        row.update({name: Decimal(item[name]) for name in NUMBERS})
        rows.append(row)
    rows.sort(key=lambda row: (row["month_start"], row["division"],
                               row["line"], row["period"]))
    return rows


def silver_parquet(rows: list[dict]) -> bytes:
    import pyarrow as pa
    import pyarrow.parquet as pq

    schema = pa.schema([
        ("month_start", pa.date32()), ("division", pa.string()),
        ("line", pa.string()), ("period", pa.string()),
        *((name, pa.decimal128(38, 20)) for name in NUMBERS),
        ("source_id", pa.string()), ("bronze_run_id", pa.string()),
        ("bronze_sha256", pa.string()), ("source_revision_utc", pa.string()),
        ("retrieved_at_utc", pa.string()),
    ])
    buffer = BytesIO()
    pq.write_table(pa.Table.from_pylist(rows, schema=schema), buffer, compression="snappy")
    return buffer.getvalue()


def gold_metrics(rows: list[dict], manifest: dict) -> dict:
    """Show published monthly line/period values with their exact units."""
    monthly = []
    line_months = defaultdict(set)
    for row in rows:
        month = row["month_start"].strftime("%Y-%m")
        line_months[(row["division"], row["line"], row["period"])].add(month)
        monthly.append({
            "month": month, "division": row["division"],
            "line": row["line"], "period": row["period"],
            "estimated_passenger_journeys": str(row["num_passengers"]),
            "additional_platform_minutes": str(row["additional_platform_time"]),
            "additional_train_minutes": str(row["additional_train_time"]),
            "estimated_journeys_over_5_minutes": str(row["over_five_mins"]),
            "published_over_5_minutes_pct": format(
                row["over_five_mins_perc"] * 100, ".2f"),
            "published_customer_journey_pct": format(
                row["customer_journey_time"] * 100, ".2f"),
        })
    coverage = [{"division": division, "line": line, "period": period,
                 "observed_months": len(months),
                 "first_month": min(months), "last_month": max(months)}
                for (division, line, period), months in sorted(line_months.items())]
    return {
        "source_id": SOURCE_ID, "source_url": manifest["source_url"],
        "bronze_run_id": manifest["run_id"],
        "source_rows_updated_at_utc": manifest["source_rows_updated_at_utc"],
        "retrieved_at_utc": manifest["retrieved_at_utc"],
        "coverage": {"first_month": manifest["first_observed_month"],
                     "last_month": manifest["last_observed_month"],
                     "observed_months": manifest["observed_months"]},
        "note": "Customer journey performance is a passenger-journey percentage, distinct from train terminal OTP. Additional time is in minutes and can be negative in published records. Do not add line percentages.",
        "monthly_by_line_period": monthly, "line_period_coverage": coverage,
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
    negative = sum(row["additional_platform_time"] < 0
                   or row["additional_train_time"] < 0 for row in rows)
    if (len(gold["monthly_by_line_period"]) != len(rows)
            or negative != manifest["negative_additional_time_rows"]):
        raise ValueError("Gold rows or signed time values differ from approved Bronze")
    run_id = manifest["run_id"]
    silver_key = f"silver/mta/reliability/subway-customer-journey/version={run_id}/records.parquet"
    quality_key = f"quality/mta/reliability/subway-customer-journey/version={run_id}/report.json"
    gold_prefix = f"gold/reliability/subway-customer-journey/version={run_id}"
    report = {"status": "passed", "source_id": SOURCE_ID, "bronze_run_id": run_id,
              "bronze_sha256": manifest["response_sha256"],
              "silver_sha256": hashlib.sha256(parquet).hexdigest(),
              "row_count": len(rows), "negative_additional_time_rows": negative,
              "line_period_groups": len(gold["line_period_coverage"]),
              "coverage": gold["coverage"]}
    metrics_body = json_bytes(gold)
    gold_manifest = {
        "status": "passed", "source_id": SOURCE_ID, "bronze_run_id": run_id,
        "silver_path": f"s3://{bucket}/{silver_key}",
        "quality_path": f"s3://{bucket}/{quality_key}",
        "metrics_file": "metrics.json",
        "metrics_sha256": hashlib.sha256(metrics_body).hexdigest(),
        "monthly_rows": len(gold["monthly_by_line_period"]),
        "line_period_groups": len(gold["line_period_coverage"]),
        "coverage": gold["coverage"],
    }
    print(f"PASS: {len(rows):,} cleaned journey rows; "
          f"{len(gold['line_period_coverage'])} line/period groups")
    print(f"Negative published additional-time rows preserved: {negative}")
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
