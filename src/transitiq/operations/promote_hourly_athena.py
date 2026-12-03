"""Switch one reviewed hourly month in both Athena tables, with rollback."""

import argparse
from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal
import json
import os
import re
from uuid import uuid4

import boto3

from src.transitiq.athena_store import run_query
from src.transitiq.ingestion.backfill_hourly_month import month_windows
from src.transitiq.ingestion.hourly_aggregates import source_id_for
from src.transitiq.operations.compare_hourly_versions import approved_rows
from src.transitiq.s3_store import put_immutable


KINDS = {"complex-hour": "hourly_complex_hour", "fare-month": "hourly_fare_month"}


def partition(glue, table, month):
    return glue.get_partition(DatabaseName="transitiq_dev", TableName=table,
                              PartitionValues=[month])["Partition"]


def location(bucket, source_id, month, set_id, kind):
    return (f"s3://{bucket}/silver/mta/hourly-entries/{kind}/source_id={source_id}/"
            f"month={month}/bronze_set_id={set_id}/")


def set_location(glue, table, month, new_location):
    """Change only this month partition's S3 folder in the Glue catalog."""
    saved = partition(glue, table, month)
    descriptor = deepcopy(saved["StorageDescriptor"])
    descriptor["Location"] = new_location
    glue.update_partition(DatabaseName="transitiq_dev", TableName=table,
                          PartitionValueList=[month],
                          PartitionInput={"Values": [month], "StorageDescriptor": descriptor,
                                          "Parameters": saved.get("Parameters", {})})
    actual = partition(glue, table, month)["StorageDescriptor"]["Location"].rstrip("/") + "/"
    if actual != new_location:
        raise ValueError(f"{table} partition did not retain the selected location")


def verify_sql(athena, bucket, table, month, expected):
    query = (f"SELECT COUNT(*), SUM(entry_estimate), SUM(source_rows), "
             f"COUNT(DISTINCT bronze_set_id), MIN(bronze_set_id) "
             f"FROM transitiq_dev.{table} WHERE period_month = '{month}'")
    execution = run_query(athena, query, f"s3://{bucket}/athena-results/hourly-entries/")
    rows = athena.get_query_results(QueryExecutionId=execution["QueryExecutionId"])[
        "ResultSet"]["Rows"]
    values = [cell.get("VarCharValue") for cell in rows[1]["Data"]]
    actual = int(values[0]), Decimal(values[1]), int(values[2]), int(values[3]), values[4]
    if actual != expected:
        raise ValueError(f"{table} SQL totals differ: {actual} != {expected}")
    print(f"PASS: {table}; {actual[0]:,} rows; {actual[1]} estimated entries; "
          f"scanned {execution['Statistics'].get('DataScannedInBytes', 0):,} bytes")


def record(s3, bucket, month, old_id, new_id, status, error=None):
    attempt = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid4().hex[:8]
    key = f"operations/promotions/hourly-entries/month={month}/attempt_id={attempt}/record.json"
    body = {"status": status, "month": month, "old_bronze_set_id": old_id,
            "new_bronze_set_id": new_id, "checked_at_utc": datetime.now(timezone.utc).isoformat(),
            "error": None if error is None else str(error)[-800:]}
    put_immutable(s3, bucket, key, (json.dumps(body, indent=2, sort_keys=True) + "\n").encode(),
                  "application/json")
    print(f"Operation record: s3://{bucket}/{key}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--month", required=True)
    parser.add_argument("--old", required=True)
    parser.add_argument("--new", required=True)
    parser.add_argument("--bucket", default=os.getenv("TRANSITIQ_S3_BUCKET"))
    parser.add_argument("--profile", default=os.getenv("AWS_PROFILE", "transitiq"))
    parser.add_argument("--region", default=os.getenv("AWS_REGION", "us-east-1"))
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    if (not args.bucket or not re.fullmatch(r"[a-z0-9.-]+", args.bucket)
            or args.old == args.new or any(not re.fullmatch(r"[a-z0-9]+", value)
                                           for value in (args.old, args.new))):
        parser.error("Provide a bucket and two different exact Bronze set IDs")

    source_id = source_id_for(*month_windows(args.month)[0])
    session = boto3.Session(profile_name=args.profile, region_name=args.region)
    s3, glue, athena = session.client("s3"), session.client("glue"), session.client("athena")
    expected = {}
    for kind, table in KINDS.items():
        versions = {}
        for set_id in (args.old, args.new):
            rows = approved_rows(s3, args.bucket, source_id, args.month, set_id, kind)
            keys = ((row["source_mode"], row["station_complex_id"], row["local_hour"])
                    if kind == "complex-hour" else
                    (row["source_mode"], row["station_complex_id"], row["payment_method"],
                     row["fare_class_category"]) for row in rows)
            keys = set(keys)
            if len(keys) != len(rows):
                raise ValueError(f"Repeated {kind} keys in {set_id}")
            versions[set_id] = (keys, (len(rows),
                                         sum((row["entry_estimate"] for row in rows), Decimal(0)),
                                         sum(row["source_rows"] for row in rows), 1, set_id))
        if versions[args.old][0] != versions[args.new][0]:
            raise ValueError(f"{kind} gained or lost keys; review before promotion")
        if versions[args.old][1][2] != versions[args.new][1][2]:
            raise ValueError(f"{kind} source-row count changed; review before promotion")
        expected[table] = {set_id: versions[set_id][1] for set_id in (args.old, args.new)}

    current = {}
    for kind, table in KINDS.items():
        current[table] = partition(glue, table, args.month)["StorageDescriptor"]["Location"].rstrip("/") + "/"
        old_location = location(args.bucket, source_id, args.month, args.old, kind)
        new_location = location(args.bucket, source_id, args.month, args.new, kind)
        if current[table] not in {old_location, new_location}:
            raise ValueError(f"{table} points to an unexpected location: {current[table]}")
        if current[table] == old_location:
            verify_sql(athena, args.bucket, table, args.month, expected[table][args.old])
    if all(current[table] == location(args.bucket, source_id, args.month, args.new, kind)
           for kind, table in KINDS.items()):
        for table in KINDS.values():
            verify_sql(athena, args.bucket, table, args.month, expected[table][args.new])
        print("Both Athena partitions already point to the approved candidate.")
        return
    if any(current[table] != location(args.bucket, source_id, args.month, args.old, kind)
           for kind, table in KINDS.items()):
        raise ValueError("The Athena partitions point to different versions")
    if not args.apply:
        print(f"Ready: switch both {args.month} Athena partitions from {args.old} to {args.new}.")
        return

    try:
        for kind, table in KINDS.items():
            set_location(glue, table, args.month,
                         location(args.bucket, source_id, args.month, args.new, kind))
        for table in KINDS.values():
            verify_sql(athena, args.bucket, table, args.month, expected[table][args.new])
        record(s3, args.bucket, args.month, args.old, args.new, "passed")
        print(f"PASS: both {args.month} Athena partitions read the new approved version")
    except Exception as error:
        for kind, table in KINDS.items():
            old_location = location(args.bucket, source_id, args.month, args.old, kind)
            if partition(glue, table, args.month)["StorageDescriptor"]["Location"].rstrip("/") + "/" != old_location:
                set_location(glue, table, args.month, old_location)
        for table in KINDS.values():
            verify_sql(athena, args.bucket, table, args.month, expected[table][args.old])
        record(s3, args.bucket, args.month, args.old, args.new, "failed", error)
        raise


if __name__ == "__main__":
    main()
