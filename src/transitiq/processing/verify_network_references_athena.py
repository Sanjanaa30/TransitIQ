"""Register checked network references and verify an hourly complex join in SQL."""

import argparse
import hashlib
import json
import os

import boto3

from src.transitiq.athena_store import run_query
from src.transitiq.processing.verify_hourly_athena import approved_month
from src.transitiq.s3_store import read_bytes


REFERENCE_VERSION = "20261202T192729Z-43911a62"
TABLES = {
    "subway-complexes": ("mta_subway_complexes", """
        complex_id string, stop_name string, display_name string,
        borough string, service_id string, published_station_count int,
        is_complex boolean, daytime_routes string, latitude double,
        longitude double"""),
    "subway-stations": ("mta_subway_stations", """
        station_id string, complex_id string, gtfs_stop_id string,
        stop_name string, division string, line string, borough string,
        service_id string, daytime_routes string, latitude double,
        longitude double"""),
    "subway-complex-membership": ("mta_subway_complex_membership", """
        complex_id string, station_id string"""),
    "rail-branches": ("mta_rail_branch_map", """
        object_id string, railroad string, route_name string,
        route_code string, map_grouping string"""),
}


def one_row(client, execution: dict) -> list[int]:
    response = client.get_query_results(QueryExecutionId=execution["QueryExecutionId"])
    if response.get("NextToken") or len(response["ResultSet"]["Rows"]) != 2:
        raise ValueError("Expected exactly one Athena result row")
    return [int(cell["VarCharValue"]) for cell in response["ResultSet"]["Rows"][1]["Data"]]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bucket", required=True)
    parser.add_argument("--profile", default=os.getenv("AWS_PROFILE", "transitiq"))
    parser.add_argument("--region", default=os.getenv("AWS_REGION", "us-east-1"))
    args = parser.parse_args()
    session = boto3.Session(profile_name=args.profile, region_name=args.region)
    s3, athena, glue = (session.client(name) for name in ("s3", "athena", "glue"))
    quality_key = f"quality/mta/references/network/version={REFERENCE_VERSION}/report.json"
    report = json.loads(read_bytes(s3, args.bucket, quality_key))
    if report.get("status") != "passed" or report.get("run_id") != REFERENCE_VERSION:
        raise ValueError("Network reference report is not approved")
    output = f"s3://{args.bucket}/athena-results/network-references/"
    run_query(athena, "CREATE DATABASE IF NOT EXISTS transitiq_dev", output)

    for name, (table, columns) in TABLES.items():
        prefix = f"silver/mta/references/{name}/version={REFERENCE_VERSION}/"
        body = read_bytes(s3, args.bucket, prefix + "records.parquet")
        if hashlib.sha256(body).hexdigest() != report["parquet_sha256"][name]:
            raise ValueError(f"Reference Parquet differs from quality report: {name}")
        location = f"s3://{args.bucket}/{prefix}"
        run_query(athena, f"""CREATE EXTERNAL TABLE IF NOT EXISTS transitiq_dev.{table}
            ({columns}) STORED AS PARQUET LOCATION '{location}'""", output)
        registered = glue.get_table(DatabaseName="transitiq_dev", Name=table)["Table"]
        if registered["StorageDescriptor"]["Location"].rstrip("/") != location.rstrip("/"):
            raise ValueError(f"Athena reference table points to another version: {table}")
        execution = run_query(athena, f"SELECT COUNT(*) FROM transitiq_dev.{table}", output)
        if one_row(athena, execution)[0] != report["table_rows"][name]:
            raise ValueError(f"Athena reference row count differs: {table}")
        print(f"PASS: {table}: {report['table_rows'][name]} rows")

    # The existing hourly job must have approved and registered this month.
    hourly_quality, _ = approved_month(s3, args.bucket, "2025-04")
    partition = glue.get_partition(DatabaseName="transitiq_dev", TableName="hourly_complex_hour",
                                   PartitionValues=["2025-04"])["Partition"]
    if not partition["StorageDescriptor"]["Location"].startswith(
            f"s3://{args.bucket}/silver/mta/hourly-entries/complex-hour/"):
        raise ValueError("Hourly Athena month points outside approved Silver")
    sql = """
        SELECT COUNT(*), COUNT(ref.complex_id)
        FROM transitiq_dev.hourly_complex_hour AS hourly
        LEFT JOIN transitiq_dev.mta_subway_complexes AS ref
          ON hourly.service_id = ref.service_id
         AND hourly.station_complex_id = ref.complex_id
        WHERE hourly.period_month = '2025-04'
    """
    execution = run_query(athena, sql, output)
    total, matched = one_row(athena, execution)
    if total != hourly_quality["complex_hour_rows"] or matched != total:
        raise ValueError(f"Hourly-reference join is incomplete: {matched}/{total}")
    print(f"PASS: Athena joins all {matched:,} April 2025 complex-hour rows to references")
    print(f"Join data scanned: {execution['Statistics'].get('DataScannedInBytes', 0):,} bytes")


if __name__ == "__main__":
    main()
