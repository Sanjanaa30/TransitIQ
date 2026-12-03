"""Register the approved daily Parquet version and reconcile it with Athena."""

import argparse
from decimal import Decimal
import json
import os
from pathlib import Path
import re

import boto3

from src.transitiq.athena_store import run_query


SQL_FILE = Path(__file__).resolve().parents[3] / "sql" / "daily_ridership.sql"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--bucket", default=os.getenv("TRANSITIQ_S3_BUCKET"))
    parser.add_argument("--profile", default=os.getenv("AWS_PROFILE", "transitiq"))
    parser.add_argument("--region", default=os.getenv("AWS_REGION", "us-east-1"))
    args = parser.parse_args()
    if not args.bucket or not re.fullmatch(r"[A-Za-z0-9_-]+", args.run_id):
        parser.error("Provide the S3 bucket and exact Bronze run ID")

    session = boto3.Session(profile_name=args.profile, region_name=args.region)
    s3, athena, glue = session.client("s3"), session.client("athena"), session.client("glue")
    silver_location = f"s3://{args.bucket}/silver/mta/daily-ridership/version={args.run_id}/"
    quality_key = f"quality/mta/daily-ridership/version={args.run_id}/report.json"
    gold_key = f"gold/daily-ridership/version={args.run_id}/manifest.json"
    quality = json.loads(s3.get_object(Bucket=args.bucket, Key=quality_key)["Body"].read())
    gold = json.loads(s3.get_object(Bucket=args.bucket, Key=gold_key)["Body"].read())
    if (quality.get("status") != "passed" or gold.get("status") != "passed"
            or quality.get("bronze_run_id") != args.run_id
            or gold.get("bronze_run_id") != args.run_id
            or gold.get("silver_path") != silver_location + "records.parquet"):
        raise ValueError("Daily version lacks matching quality and Gold approval")

    sql = "\n".join(line for line in SQL_FILE.read_text(encoding="utf-8").splitlines()
                    if not line.lstrip().startswith("--"))
    statements = [part.strip() for part in sql.replace("<bucket>", args.bucket)
                  .replace("<run_id>", args.run_id).split(";") if part.strip()]
    if len(statements) != 3:
        raise ValueError("Expected exactly three Athena statements")
    results = f"s3://{args.bucket}/athena-results/daily-ridership/"
    for statement in statements[:2]:
        run_query(athena, statement, results)
    table = glue.get_table(DatabaseName="transitiq_dev", Name="daily_ridership")["Table"]
    location = table["StorageDescriptor"]["Location"].rstrip("/") + "/"
    if location != silver_location:
        raise ValueError(f"Athena table points to another version: {location}")
    execution = run_query(athena, statements[2], results)
    result = athena.get_query_results(QueryExecutionId=execution["QueryExecutionId"])
    actual = {}
    for row in result["ResultSet"]["Rows"][1:]:
        cells = [cell.get("VarCharValue") for cell in row["Data"]]
        actual[cells[0]] = (int(cells[1]), int(cells[2]), Decimal(cells[5]))
    expected = {service: (values["days"], values["missing_days"],
                          Decimal(values["estimate_total"]))
                for service, values in quality["by_service"].items()}
    if actual != expected:
        raise ValueError(f"Athena disagrees with the quality report: {actual}")
    print(f"PASS: Athena reads approved daily version {args.run_id}")
    print(f"Rows: {sum(v[0] for v in actual.values()):,}; missing: {sum(v[1] for v in actual.values())}")
    print(f"Data scanned: {execution['Statistics'].get('DataScannedInBytes', 0):,} bytes")


if __name__ == "__main__":
    main()
