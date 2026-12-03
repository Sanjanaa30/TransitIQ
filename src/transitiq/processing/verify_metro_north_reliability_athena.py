"""Register Metro-North service reliability Silver and reconcile Athena totals."""

import argparse
from collections import defaultdict
import hashlib
import json
import os
from pathlib import Path
import re

import boto3

from src.transitiq.athena_store import run_query
from src.transitiq.processing.verify_lirr_otp_athena import result_rows
from src.transitiq.s3_store import read_bytes


SQL_FILE = Path(__file__).resolve().parents[3] / "sql" / "metro_north_service_reliability.sql"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--bucket", default=os.getenv("TRANSITIQ_S3_BUCKET"))
    parser.add_argument("--profile", default=os.getenv("AWS_PROFILE", "transitiq"))
    parser.add_argument("--region", default=os.getenv("AWS_REGION", "us-east-1"))
    args = parser.parse_args()
    if not args.bucket or not re.fullmatch(r"[A-Za-z0-9_-]+", args.run_id):
        parser.error("Provide the bucket and exact Bronze run ID")

    session = boto3.Session(profile_name=args.profile, region_name=args.region)
    s3, athena, glue = session.client("s3"), session.client("athena"), session.client("glue")
    silver = (f"s3://{args.bucket}/silver/mta/reliability/"
              f"metro-north-service/version={args.run_id}/")
    quality_key = (f"quality/mta/reliability/metro-north-service/"
                   f"version={args.run_id}/report.json")
    gold_root = f"gold/reliability/metro-north-service/version={args.run_id}"
    quality = json.loads(read_bytes(s3, args.bucket, quality_key))
    manifest = json.loads(read_bytes(s3, args.bucket, gold_root + "/manifest.json"))
    metrics_body = read_bytes(s3, args.bucket, gold_root + "/metrics.json")
    if (quality.get("status") != "passed" or manifest.get("status") != "passed"
            or quality.get("bronze_run_id") != args.run_id
            or manifest.get("bronze_run_id") != args.run_id
            or manifest.get("silver_path") != silver + "records.parquet"
            or hashlib.sha256(metrics_body).hexdigest() != manifest.get("metrics_sha256")):
        raise ValueError("Silver, quality, and Gold do not approve the same version")
    metrics = json.loads(metrics_body)

    expected = defaultdict(lambda: [0, 0, 0, 0])
    for row in metrics["monthly_by_territory"]:
        totals = expected[row["service_territory"]]
        totals[0] += 1
        totals[1] += row["major_incidents"]
        totals[2] += row["trains_over_15_minutes_late"]
        totals[3] += row["short_trains"]
    if sum(values[0] for values in expected.values()) != quality["row_count"]:
        raise ValueError("Gold monthly count differs from the quality report")

    sql = "\n".join(line for line in SQL_FILE.read_text(encoding="utf-8").splitlines()
                    if not line.lstrip().startswith("--"))
    statements = [part.strip() for part in sql.replace("<bucket>", args.bucket)
                  .replace("<run_id>", args.run_id).split(";") if part.strip()]
    if len(statements) != 3:
        raise ValueError("Expected database, table, and reconciliation SQL")
    results = f"s3://{args.bucket}/athena-results/metro-north-service/"
    for statement in statements[:2]:
        run_query(athena, statement, results)
    table = glue.get_table(DatabaseName="transitiq_dev",
                           Name="metro_north_service_reliability")["Table"]
    location = table["StorageDescriptor"]["Location"].rstrip("/") + "/"
    if location != silver:
        raise ValueError(f"Athena table points to another version: {location}")

    execution = run_query(athena, statements[2], results)
    actual = {row[0]: tuple(map(int, row[1:]))
              for row in result_rows(athena, execution)}
    if set(actual) != {"East", "West"}:
        raise ValueError("Athena did not return both Metro-North territories")
    for territory, values in actual.items():
        if values[:4] != tuple(expected[territory]):
            raise ValueError(f"Athena counts differ from Gold for {territory}")
    if sum(values[4] for values in actual.values()) != quality["missing_4_to_6_min_delay_values"]:
        raise ValueError("Athena null-delay count differs from the quality report")
    print(f"PASS: Athena reads approved Metro-North service version {args.run_id}")
    print(f"Rows: {sum(values[0] for values in actual.values())}; territories: 2; "
          f"missing optional delay values: {quality['missing_4_to_6_min_delay_values']}")
    print(f"Data scanned: {execution['Statistics'].get('DataScannedInBytes', 0):,} bytes")


if __name__ == "__main__":
    main()
