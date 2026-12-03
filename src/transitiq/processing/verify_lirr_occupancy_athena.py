"""Register one approved LIRR occupancy month and reconcile its Athena rows."""

import argparse
import hashlib
import json
import os
import re

import boto3
from botocore.exceptions import ClientError

from src.transitiq.athena_store import run_query
from src.transitiq.s3_store import read_bytes


TABLES = {
    "trip": ("lirr_trip_occupancy", "73th-g5ad", """
        unique_trip string, service_date date, trip_id string, direction string,
        scheduled_start_local string, origin_station_name string,
        destination_station_name string, max_passengers bigint,
        max_occupancy_fraction decimal(38,20), car_count bigint,
        train_capacity bigint, max_stop_name string, model string,
        branch_id string, branch_name string, load_state string,
        source_id string, bronze_run_id string"""),
    "stop": ("lirr_stop_occupancy", "hb2b-cimm", """
        unique_trip string, service_date date, stop_order bigint,
        stop_code string, stop_name string, total_passengers bigint,
        train_occupancy_fraction decimal(38,20), train_capacity bigint,
        missing_load_data bigint, load_state string, source_id string,
        bronze_run_id string"""),
}


def query_values(client, execution: dict) -> list[str]:
    response = client.get_query_results(QueryExecutionId=execution["QueryExecutionId"])
    if response.get("NextToken") or len(response["ResultSet"]["Rows"]) != 2:
        raise ValueError("Expected exactly one Athena result row")
    return [cell.get("VarCharValue")
            for cell in response["ResultSet"]["Rows"][1]["Data"]]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kind", choices=TABLES, required=True)
    parser.add_argument("--month", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--bucket", default=os.getenv("TRANSITIQ_S3_BUCKET"))
    parser.add_argument("--profile", default=os.getenv("AWS_PROFILE", "transitiq"))
    parser.add_argument("--region", default=os.getenv("AWS_REGION", "us-east-1"))
    args = parser.parse_args()
    if (not args.bucket or not re.fullmatch(r"20\d\d-(0[1-9]|1[0-2])", args.month)
            or not re.fullmatch(r"[A-Za-z0-9_-]+", args.run_id)):
        parser.error("Pass a bucket, YYYY-MM month, and exact run ID")

    table, source_id, columns = TABLES[args.kind]
    session = boto3.Session(profile_name=args.profile, region_name=args.region)
    s3, glue, athena = (session.client(name) for name in ("s3", "glue", "athena"))
    base = f"mta/occupancy/lirr-{args.kind}/month={args.month}/version={args.run_id}"
    silver_key = f"silver/{base}/records.parquet"
    quality_key = f"quality/{base}/report.json"
    gold_root = f"gold/occupancy/lirr-{args.kind}/month={args.month}/version={args.run_id}"
    quality = json.loads(read_bytes(s3, args.bucket, quality_key))
    manifest = json.loads(read_bytes(s3, args.bucket, gold_root + "/manifest.json"))
    metrics_body = read_bytes(s3, args.bucket, gold_root + "/metrics.json")
    silver_body = read_bytes(s3, args.bucket, silver_key)
    if (quality.get("status") != "passed" or manifest.get("status") != "passed"
            or quality.get("source_id") != source_id
            or manifest.get("source_id") != source_id
            or quality.get("service_month") != args.month
            or manifest.get("service_month") != args.month
            or quality.get("bronze_run_id") != args.run_id
            or manifest.get("bronze_run_id") != args.run_id
            or manifest.get("silver_path") != f"s3://{args.bucket}/{silver_key}"
            or hashlib.sha256(silver_body).hexdigest() != quality.get("silver_sha256")
            or hashlib.sha256(metrics_body).hexdigest() != manifest.get("metrics_sha256")):
        raise ValueError("Occupancy Silver, quality, and Gold versions do not agree")
    metrics = json.loads(metrics_body)
    expected_rows = metrics["totals"]["trip_rows" if args.kind == "trip"
                                       else "stop_rows"]

    results = f"s3://{args.bucket}/athena-results/lirr-occupancy/"
    run_query(athena, "CREATE DATABASE IF NOT EXISTS transitiq_dev", results)
    root = f"s3://{args.bucket}/silver/mta/occupancy/lirr-{args.kind}/"
    run_query(athena, f"""CREATE EXTERNAL TABLE IF NOT EXISTS transitiq_dev.{table}
        ({columns}) PARTITIONED BY (service_month string)
        STORED AS PARQUET LOCATION '{root}'""", results)
    location = f"s3://{args.bucket}/silver/{base}/"
    try:
        existing = glue.get_partition(DatabaseName="transitiq_dev", TableName=table,
                                      PartitionValues=[args.month])["Partition"]
    except ClientError as error:
        if error.response["Error"]["Code"] != "EntityNotFoundException":
            raise
        existing = None
    if existing and existing["StorageDescriptor"]["Location"].rstrip("/") != location.rstrip("/"):
        raise ValueError("Athena month already points to another approved version")
    if not existing:
        run_query(athena, f"""ALTER TABLE transitiq_dev.{table}
            ADD IF NOT EXISTS PARTITION (service_month='{args.month}')
            LOCATION '{location}'""", results)
    partition = glue.get_partition(DatabaseName="transitiq_dev", TableName=table,
                                   PartitionValues=[args.month])["Partition"]
    if partition["StorageDescriptor"]["Location"].rstrip("/") != location.rstrip("/"):
        raise ValueError("Athena partition location differs from approved Silver")

    sql = (f"SELECT COUNT(*), SUM(CASE WHEN load_state = '"
           f"{'missing_maximum' if args.kind == 'trip' else 'unavailable'}'"
           f" THEN 1 ELSE 0 END) FROM transitiq_dev.{table} "
           f"WHERE service_month = '{args.month}'")
    execution = run_query(athena, sql, results)
    actual_rows, actual_missing = map(int, query_values(athena, execution))
    expected_missing = (metrics["totals"]["trips_missing_maximum"] if args.kind == "trip"
                        else metrics["totals"]["unavailable"])
    if (actual_rows, actual_missing) != (expected_rows, expected_missing):
        raise ValueError("Athena occupancy counts differ from approved Gold")
    print(f"PASS: Athena reads {actual_rows:,} approved LIRR {args.kind} rows "
          f"for {args.month}; unavailable: {actual_missing:,}")
    print(f"Data scanned: {execution['Statistics'].get('DataScannedInBytes', 0):,} bytes")


if __name__ == "__main__":
    main()
