"""Register Metro-North Silver in Athena and reconcile its territory results."""

import argparse
from collections import defaultdict
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import re

import boto3

from src.transitiq.athena_store import run_query
from src.transitiq.processing.verify_lirr_otp_athena import result_rows
from src.transitiq.s3_store import read_bytes


SQL_FILE = Path(__file__).resolve().parents[3] / "sql" / "metro_north_otp.sql"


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
    silver = f"s3://{args.bucket}/silver/mta/reliability/metro-north-otp/version={args.run_id}/"
    quality_key = f"quality/mta/reliability/metro-north-otp/version={args.run_id}/report.json"
    gold_root = f"gold/reliability/metro-north-otp/version={args.run_id}"
    quality = json.loads(read_bytes(s3, args.bucket, quality_key))
    manifest = json.loads(read_bytes(s3, args.bucket, gold_root + "/manifest.json"))
    metrics_body = read_bytes(s3, args.bucket, gold_root + "/metrics.json")
    if (quality.get("status") != "passed" or manifest.get("status") != "passed"
            or quality.get("bronze_run_id") != args.run_id
            or manifest.get("bronze_run_id") != args.run_id
            or manifest.get("silver_path") != silver + "records.parquet"
            or hashlib.sha256(metrics_body).hexdigest() != manifest.get("metrics_sha256")):
        raise ValueError("Silver, quality, and Gold do not approve the same Metro-North version")
    metrics = json.loads(metrics_body)

    expected = defaultdict(lambda: [0, 0, 0, 0])
    for row in metrics["monthly_by_label"]:
        totals = expected[row["branch_line"]]
        totals[0] += 1
        totals[1] += row["am_peak_pct"] is None
        totals[2] += row["pm_peak_pct"] is None
        totals[3] += row["off_peak_pct"] is None
    if (sum(values[0] for values in expected.values()) != quality["row_count"]
            or sum(values[1] for values in expected.values())
            != quality["missing_by_field"]["am_peak_fraction"]
            or sum(values[2] for values in expected.values())
            != quality["missing_by_field"]["pm_peak_fraction"]
            or sum(values[3] for values in expected.values())
            != quality["missing_by_field"]["off_peak_fraction"]):
        raise ValueError("Gold row counts or nulls differ from the quality report")

    sql = "\n".join(line for line in SQL_FILE.read_text(encoding="utf-8").splitlines()
                    if not line.lstrip().startswith("--"))
    statements = [part.strip() for part in sql.replace("<bucket>", args.bucket)
                  .replace("<run_id>", args.run_id).split(";") if part.strip()]
    if len(statements) != 4:
        raise ValueError("Expected database, table, and two reconciliation queries")
    results = f"s3://{args.bucket}/athena-results/metro-north-otp/"
    for statement in statements[:2]:
        run_query(athena, statement, results)
    table = glue.get_table(DatabaseName="transitiq_dev", Name="metro_north_otp")["Table"]
    location = table["StorageDescriptor"]["Location"].rstrip("/") + "/"
    if location != silver:
        raise ValueError(f"Athena table points to another Metro-North version: {location}")

    groups_query = run_query(athena, statements[2], results)
    actual = {row[0]: tuple(map(int, row[1:]))
              for row in result_rows(athena, groups_query)}
    if actual != {key: tuple(values) for key, values in expected.items()}:
        raise ValueError("Athena label counts or missing values differ from Gold")

    territory_query = run_query(athena, statements[3], results)
    territories = {(row[0][:7], row[1]): Decimal(row[2])
                   for row in result_rows(athena, territory_query)}
    expected_territories = {
        (row["month"], row["branch_line"]): Decimal(row["published_otp_pct"]) / 100
        for row in metrics["territory_monthly"]}
    if (territories != expected_territories
            or len(territories) != quality["territory_rows"]):
        raise ValueError("Athena territory percentages differ from Gold")
    print(f"PASS: Athena reads approved Metro-North OTP version {args.run_id}")
    print(f"Rows: {sum(values[0] for values in actual.values())}; "
          f"territory months: {len(territories)}")
    scanned = (groups_query["Statistics"].get("DataScannedInBytes", 0)
               + territory_query["Statistics"].get("DataScannedInBytes", 0))
    print(f"Data scanned: {scanned:,} bytes")


if __name__ == "__main__":
    main()
