"""Register one approved monthly Silver version and reconcile it with Athena.

Run from the repository root with ``python -m src.transitiq.processing.verify_monthly_athena``.
Only the selected version is registered; a different existing table location is rejected.
"""

import argparse
from decimal import Decimal
import json
import os
from pathlib import Path
import re

import boto3
from src.transitiq.athena_store import run_query


SQL_FILE = Path(__file__).resolve().parents[3] / "sql" / "monthly_ridership.sql"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bucket", default=os.getenv("TRANSITIQ_S3_BUCKET"))
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--profile", default=os.getenv("AWS_PROFILE", "transitiq"))
    parser.add_argument("--region", default=os.getenv("AWS_REGION", "us-east-1"))
    args = parser.parse_args()
    if not args.bucket or not re.fullmatch(r"[A-Za-z0-9_-]+", args.run_id):
        parser.error("Provide a bucket and an exact alphanumeric Bronze run ID")

    session = boto3.Session(profile_name=args.profile, region_name=args.region)
    s3 = session.client("s3")
    athena = session.client("athena")
    glue = session.client("glue")
    silver_location = f"s3://{args.bucket}/silver/mta/monthly-ridership/version={args.run_id}/"
    quality_key = f"quality/mta/monthly-ridership/version={args.run_id}/report.json"
    gold_key = f"gold/monthly-ridership/version={args.run_id}/manifest.json"

    # The Gold manifest is written last, after Silver and the quality report.
    gold = json.loads(s3.get_object(Bucket=args.bucket, Key=gold_key)["Body"].read())
    report = json.loads(s3.get_object(Bucket=args.bucket, Key=quality_key)["Body"].read())
    if (gold.get("status") != "passed" or report.get("status") != "passed"
            or gold.get("bronze_run_id") != args.run_id
            or report.get("bronze_run_id") != args.run_id
            or gold.get("silver_path") != silver_location + "records.parquet"):
        raise ValueError("This Silver version has no matching complete Gold and quality approval")

    # The SQL file has three statements: database, version-specific table, and check.
    sql = "\n".join(line for line in SQL_FILE.read_text(encoding="utf-8").splitlines()
                    if not line.lstrip().startswith("--"))
    statements = [part.strip() for part in sql.replace("<bucket>", args.bucket)
                  .replace("<run_id>", args.run_id).split(";") if part.strip()]
    if len(statements) != 3:
        raise ValueError("Expected exactly three monthly Athena statements")
    result_location = f"s3://{args.bucket}/athena-results/monthly-ridership/"

    for statement in statements[:2]:
        run_query(athena, statement, result_location)
    table = glue.get_table(DatabaseName="transitiq_dev", Name="monthly_ridership")["Table"]
    actual_location = table["StorageDescriptor"]["Location"].rstrip("/") + "/"
    if actual_location != silver_location:
        raise ValueError(f"Athena table points to a different version: {actual_location}")

    execution = run_query(athena, statements[2], result_location)
    result = athena.get_query_results(QueryExecutionId=execution["QueryExecutionId"])
    actual = {}
    for item in result["ResultSet"]["Rows"][1:]:
        fields = [cell.get("VarCharValue") for cell in item["Data"]]
        actual[fields[0]] = (int(fields[1]), Decimal(fields[4]))
    expected = {service: (report["months_per_service"][service],
                          Decimal(report["estimate_total_per_service"][service]))
                for service in report["services"]}
    if actual != expected:
        raise ValueError(f"Athena totals differ from the quality report: {actual}")
    print(f"PASS: Athena table reads the approved monthly version {args.run_id}")
    print(f"Rows: {sum(count for count, _ in actual.values())}; services: {len(actual)}")
    print(f"Data scanned: {execution['Statistics'].get('DataScannedInBytes', 0):,} bytes")


if __name__ == "__main__":
    main()
