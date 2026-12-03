"""Register approved journey Silver and reconcile Athena line/period totals."""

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


SQL_FILE = Path(__file__).resolve().parents[3] / "sql" / "subway_customer_journey.sql"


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
              f"subway-customer-journey/version={args.run_id}/")
    quality_key = (f"quality/mta/reliability/subway-customer-journey/"
                   f"version={args.run_id}/report.json")
    gold_root = f"gold/reliability/subway-customer-journey/version={args.run_id}"
    quality = json.loads(read_bytes(s3, args.bucket, quality_key))
    manifest = json.loads(read_bytes(s3, args.bucket, gold_root + "/manifest.json"))
    metrics_body = read_bytes(s3, args.bucket, gold_root + "/metrics.json")
    if (quality.get("status") != "passed" or manifest.get("status") != "passed"
            or quality.get("bronze_run_id") != args.run_id
            or manifest.get("bronze_run_id") != args.run_id
            or manifest.get("silver_path") != silver + "records.parquet"
            or hashlib.sha256(metrics_body).hexdigest() != manifest.get("metrics_sha256")):
        raise ValueError("Silver, quality, and Gold do not approve the same journey version")
    metrics = json.loads(metrics_body)

    expected = defaultdict(lambda: [0, Decimal(0), Decimal(0), 0])
    for row in metrics["monthly_by_line_period"]:
        key = (row["division"], row["line"], row["period"])
        totals = expected[key]
        totals[0] += 1
        totals[1] += Decimal(row["estimated_passenger_journeys"])
        totals[2] += Decimal(row["estimated_journeys_over_5_minutes"])
    if (sum(values[0] for values in expected.values()) != quality["row_count"]
            or len(expected) != quality["line_period_groups"]):
        raise ValueError("Gold row counts differ from the quality report")

    sql = "\n".join(line for line in SQL_FILE.read_text(encoding="utf-8").splitlines()
                    if not line.lstrip().startswith("--"))
    statements = [part.strip() for part in sql.replace("<bucket>", args.bucket)
                  .replace("<run_id>", args.run_id).split(";") if part.strip()]
    if len(statements) != 3:
        raise ValueError("Expected database, table, and reconciliation SQL")
    results = f"s3://{args.bucket}/athena-results/subway-customer-journey/"
    for statement in statements[:2]:
        run_query(athena, statement, results)
    table = glue.get_table(DatabaseName="transitiq_dev", Name="subway_customer_journey")["Table"]
    location = table["StorageDescriptor"]["Location"].rstrip("/") + "/"
    if location != silver:
        raise ValueError(f"Athena table points to another journey version: {location}")

    execution = run_query(athena, statements[2], results)
    actual = {}
    for row in result_rows(athena, execution):
        key = tuple(row[:3])
        actual[key] = (int(row[3]), Decimal(row[4]), Decimal(row[5]), int(row[6]))
    for key, values in actual.items():
        if key not in expected or values[:3] != tuple(expected[key][:3]):
            raise ValueError(f"Athena journey totals differ from Gold for {key}")
    if (len(actual) != len(expected)
            or sum(values[3] for values in actual.values())
            != quality["negative_additional_time_rows"]):
        raise ValueError("Athena journey groups or signed-time count differ from quality")
    print(f"PASS: Athena reads approved Subway journey version {args.run_id}")
    print(f"Rows: {sum(values[0] for values in actual.values()):,}; "
          f"line/period groups: {len(actual)}; signed-time rows: "
          f"{quality['negative_additional_time_rows']}")
    print(f"Data scanned: {execution['Statistics'].get('DataScannedInBytes', 0):,} bytes")


if __name__ == "__main__":
    main()
