"""Register approved LIRR Silver in Athena and reconcile published results."""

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
from src.transitiq.s3_store import read_bytes


SQL_FILE = Path(__file__).resolve().parents[3] / "sql" / "lirr_otp.sql"


def result_rows(client, execution: dict) -> list[list[str]]:
    """Read a small Athena result, checking for unexpected pagination."""
    response = client.get_query_results(QueryExecutionId=execution["QueryExecutionId"])
    if response.get("NextToken"):
        raise ValueError("Athena result exceeded one page")
    return [[cell.get("VarCharValue") for cell in item["Data"]]
            for item in response["ResultSet"]["Rows"][1:]]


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
    silver = f"s3://{args.bucket}/silver/mta/reliability/lirr-otp/version={args.run_id}/"
    quality_key = f"quality/mta/reliability/lirr-otp/version={args.run_id}/report.json"
    gold_root = f"gold/reliability/lirr-otp/version={args.run_id}"
    quality = json.loads(read_bytes(s3, args.bucket, quality_key))
    manifest = json.loads(read_bytes(s3, args.bucket, gold_root + "/manifest.json"))
    metrics_body = read_bytes(s3, args.bucket, gold_root + "/metrics.json")
    if (quality.get("status") != "passed" or manifest.get("status") != "passed"
            or quality.get("bronze_run_id") != args.run_id
            or manifest.get("bronze_run_id") != args.run_id
            or manifest.get("silver_path") != silver + "records.parquet"
            or hashlib.sha256(metrics_body).hexdigest() != manifest.get("metrics_sha256")):
        raise ValueError("Silver, quality, and Gold do not approve the same LIRR version")
    metrics = json.loads(metrics_body)

    expected = defaultdict(lambda: [0, 0, 0])
    for row in metrics["monthly_by_branch"]:
        totals = expected[row["branch_line"]]
        totals[0] += 1
        totals[1] += row["am_peak_pct"] is None
        totals[2] += row["pm_peak_pct"] is None
    if (sum(values[0] for values in expected.values()) != quality["row_count"]
            or sum(values[1] + values[2] for values in expected.values())
            != quality["missing_peak_values"]):
        raise ValueError("Gold counts differ from the quality report")

    sql = "\n".join(line for line in SQL_FILE.read_text(encoding="utf-8").splitlines()
                    if not line.lstrip().startswith("--"))
    statements = [part.strip() for part in sql.replace("<bucket>", args.bucket)
                  .replace("<run_id>", args.run_id).split(";") if part.strip()]
    if len(statements) != 4:
        raise ValueError("Expected database, table, and two reconciliation queries")
    results = f"s3://{args.bucket}/athena-results/lirr-otp/"
    for statement in statements[:2]:
        run_query(athena, statement, results)
    table = glue.get_table(DatabaseName="transitiq_dev", Name="lirr_otp")["Table"]
    location = table["StorageDescriptor"]["Location"].rstrip("/") + "/"
    if location != silver:
        raise ValueError(f"Athena table points to another LIRR version: {location}")

    groups_query = run_query(athena, statements[2], results)
    actual = {row[0]: tuple(map(int, row[1:]))
              for row in result_rows(athena, groups_query)}
    if actual != {key: tuple(values) for key, values in expected.items()}:
        raise ValueError("Athena branch counts or missing peak values differ from Gold")

    system_query = run_query(athena, statements[3], results)
    system = {row[0][:7]: Decimal(row[1]) for row in result_rows(athena, system_query)}
    expected_system = {row["month"]: Decimal(row["published_otp_pct"]) / 100
                       for row in metrics["system_monthly"]}
    if system != expected_system or len(system) != quality["system_months"]:
        raise ValueError("Athena published System Total percentages differ from Gold")
    print(f"PASS: Athena reads approved LIRR OTP version {args.run_id}")
    print(f"Rows: {sum(values[0] for values in actual.values()):,}; "
          f"system months: {len(system)}; missing peak values: {quality['missing_peak_values']}")
    scanned = (groups_query["Statistics"].get("DataScannedInBytes", 0)
               + system_query["Statistics"].get("DataScannedInBytes", 0))
    print(f"Data scanned: {scanned:,} bytes")


if __name__ == "__main__":
    main()
