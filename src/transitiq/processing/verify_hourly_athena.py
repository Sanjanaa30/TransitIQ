"""Register approved hourly Silver months and reconcile both Athena tables."""

import argparse
from datetime import date
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path

import boto3

from src.transitiq.athena_store import run_query
from src.transitiq.ingestion.backfill_hourly_month import month_windows
from src.transitiq.ingestion.hourly_aggregates import source_id_for
from src.transitiq.s3_store import read_bytes


SQL_FILE = Path(__file__).resolve().parents[3] / "sql" / "hourly_entries.sql"
TABLES = {"complex_hour": "hourly_complex_hour", "fare_month": "hourly_fare_month"}


def approved_month(s3, bucket: str, month: str, glue=None) -> tuple[dict, dict]:
    """Recheck the sole version, or the version both Athena partitions read."""
    source_id = source_id_for(*month_windows(month)[0])
    base = f"source_id={source_id}/month={month}"
    root = f"gold/hourly-entries/{base}/bronze_set_id="
    listed = s3.list_objects_v2(Bucket=bucket, Prefix=root, Delimiter="/")
    sets = listed.get("CommonPrefixes", [])
    if listed.get("IsTruncated") or not sets:
        raise ValueError(f"No completed hourly Gold set for {month}")
    if len(sets) > 1:
        if glue is None:
            raise ValueError(f"Multiple Gold versions for {month}; supply Glue to choose the active one")
        active = []
        for table in TABLES.values():
            path = existing_partition(glue, table, month)
            if path is None or "/bronze_set_id=" not in path:
                raise ValueError(f"No active Athena version for {table} {month}")
            active.append(path.rsplit("/bronze_set_id=", 1)[-1].rstrip("/"))
        if active[0] != active[1]:
            raise ValueError(f"Athena tables read different hourly versions for {month}")
        sets = [item for item in sets if item["Prefix"].rstrip("/").endswith(
            f"bronze_set_id={active[0]}")]
        if len(sets) != 1:
            raise ValueError(f"Active Athena version has no approved Gold set for {month}")
    gold_prefix = sets[0]["Prefix"].rstrip("/")
    set_id = gold_prefix.rsplit("bronze_set_id=", 1)[-1]
    data_root = f"{base}/bronze_set_id={set_id}"
    manifest = json.loads(read_bytes(s3, bucket, gold_prefix + "/manifest.json"))
    quality_key = f"quality/mta/hourly-entries/{data_root}/report.json"
    quality = json.loads(read_bytes(s3, bucket, quality_key))
    metrics_body = read_bytes(s3, bucket, gold_prefix + "/metrics.json")
    if (manifest.get("status") != "passed" or quality.get("status") != "passed"
            or manifest.get("source_id") != source_id or quality.get("source_id") != source_id
            or manifest.get("month") != month or quality.get("month") != month
            or manifest.get("bronze_set_id") != set_id
            or quality.get("bronze_set_id") != set_id
            or manifest.get("quality_path") != f"s3://{bucket}/{quality_key}"
            or hashlib.sha256(metrics_body).hexdigest() != manifest.get("metrics_sha256")):
        raise ValueError(f"Gold and quality do not approve the same hourly month: {month}")
    metrics = json.loads(metrics_body)
    if (metrics.get("source_id") != source_id or metrics.get("month") != month
            or metrics.get("bronze_set_id") != set_id):
        raise ValueError(f"Gold metrics describe a different month: {month}")
    locations = {}
    for kind, folder, hash_field in (
            ("complex_hour", "complex-hour", "complex_hour_sha256"),
            ("fare_month", "fare-month", "fare_month_sha256")):
        key = f"silver/mta/hourly-entries/{folder}/{data_root}/records.parquet"
        if manifest.get(f"{kind}_path") != f"s3://{bucket}/{key}":
            raise ValueError(f"Gold points to the wrong Silver file: {month} {kind}")
        if hashlib.sha256(read_bytes(s3, bucket, key)).hexdigest() != quality.get(hash_field):
            raise ValueError(f"Silver file differs from the quality report: {month} {kind}")
        locations[kind] = f"s3://{bucket}/{key.removesuffix('records.parquet')}"
    return quality, locations


def existing_partition(glue, table: str, month: str) -> str | None:
    try:
        item = glue.get_partition(DatabaseName="transitiq_dev", TableName=table,
                                  PartitionValues=[month])["Partition"]
    except glue.exceptions.EntityNotFoundException:
        return None
    return item["StorageDescriptor"]["Location"].rstrip("/") + "/"


def query_totals(athena, sql: str, output: str) -> tuple[dict, int]:
    execution = run_query(athena, sql, output)
    result = athena.get_query_results(QueryExecutionId=execution["QueryExecutionId"])
    totals = {}
    for row in result["ResultSet"]["Rows"][1:]:
        cells = [item.get("VarCharValue") for item in row["Data"]]
        totals[cells[0]] = (int(cells[1]), Decimal(cells[2]), int(cells[3]))
    return totals, execution["Statistics"].get("DataScannedInBytes", 0)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--year", required=True, type=int)
    parser.add_argument("--first-month", type=int, default=1)
    parser.add_argument("--last-month", type=int, default=12)
    parser.add_argument("--bucket", default=os.getenv("TRANSITIQ_S3_BUCKET"))
    parser.add_argument("--profile", default=os.getenv("AWS_PROFILE", "transitiq"))
    parser.add_argument("--region", default=os.getenv("AWS_REGION", "us-east-1"))
    args = parser.parse_args()
    if not args.bucket or not 1 <= args.first_month <= args.last_month <= 12:
        parser.error("Provide a bucket and an ordered month range within one year")
    months = [f"{args.year}-{number:02d}" for number in range(args.first_month, args.last_month + 1)]
    if date.fromisoformat(months[-1] + "-01") >= date.today():
        parser.error("Register only completed past months")

    session = boto3.Session(profile_name=args.profile, region_name=args.region)
    s3, athena, glue = session.client("s3"), session.client("athena"), session.client("glue")
    expected = {kind: {} for kind in TABLES}
    locations = {kind: {} for kind in TABLES}
    # Check every requested month before changing either Athena table.
    for month in months:
        quality, paths = approved_month(s3, args.bucket, month, glue)
        for kind in TABLES:
            count = quality["complex_hour_rows" if kind == "complex_hour" else "fare_month_rows"]
            expected[kind][month] = (count, Decimal(quality["entry_estimate"]),
                                     quality["source_rows"])
            locations[kind][month] = paths[kind]
        print(f"Approved: {month}; {quality['complex_hour_rows']:,} complex-hours; "
              f"{quality['fare_month_rows']:,} fare groups")

    sql = "\n".join(line for line in SQL_FILE.read_text(encoding="utf-8").splitlines()
                    if not line.lstrip().startswith("--"))
    statements = [part.strip() for part in sql.replace("<bucket>", args.bucket)
                  .replace("<first_month>", months[0])
                  .replace("<last_month>", months[-1]).split(";") if part.strip()]
    if len(statements) != 5:
        raise ValueError("Expected database, two table definitions, and two checks")
    output = f"s3://{args.bucket}/athena-results/hourly-entries/"
    for statement in statements[:3]:
        run_query(athena, statement, output)
    for kind, table in TABLES.items():
        details = glue.get_table(DatabaseName="transitiq_dev", Name=table)["Table"]
        root = f"s3://{args.bucket}/silver/mta/hourly-entries/"
        root += "complex-hour/" if kind == "complex_hour" else "fare-month/"
        if (details["StorageDescriptor"]["Location"].rstrip("/") + "/" != root
                or [field["Name"] for field in details["PartitionKeys"]] != ["period_month"]):
            raise ValueError(f"Athena table has an unexpected location or partition key: {table}")
        missing = []
        for month in months:
            current = existing_partition(glue, table, month)
            if current is not None and current != locations[kind][month]:
                raise ValueError(f"Existing {table} partition points to another version: {month}")
            if current is None:
                missing.append(month)
        if missing:
            parts = " ".join(f"PARTITION (period_month='{month}') "
                             f"LOCATION '{locations[kind][month]}'" for month in missing)
            run_query(athena, f"ALTER TABLE transitiq_dev.{table} ADD IF NOT EXISTS {parts}", output)
        for month in months:
            if existing_partition(glue, table, month) != locations[kind][month]:
                raise ValueError(f"Athena partition was not registered correctly: {table} {month}")

    for kind, statement in zip(TABLES, statements[3:]):
        actual, scanned = query_totals(athena, statement, output)
        if actual != expected[kind]:
            raise ValueError(f"Athena {kind} totals differ from approved quality reports: {actual}")
        print(f"PASS: {kind}; {len(months)} months; "
              f"{sum(value[0] for value in actual.values()):,} rows; scanned {scanned:,} bytes")
    print(f"PASS: both hourly Athena tables reconcile for {months[0]} through {months[-1]}")


if __name__ == "__main__":
    main()
