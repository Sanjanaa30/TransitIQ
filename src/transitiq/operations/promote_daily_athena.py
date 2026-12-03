"""Point Athena at one reviewed daily Silver version, with rollback on failure."""

import argparse
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from uuid import uuid4

import boto3

from src.transitiq.athena_store import run_query
from src.transitiq.operations.audit_core import audit_ridership
from src.transitiq.operations.compare_ridership import compare_versions
from src.transitiq.s3_store import put_immutable


TABLE = "transitiq_dev.daily_ridership"


def table_location(glue):
    """Read the current Athena catalog pointer before changing it."""
    table = glue.get_table(DatabaseName="transitiq_dev", Name="daily_ridership")["Table"]
    if table.get("TableType") != "EXTERNAL_TABLE" or table.get("PartitionKeys"):
        raise ValueError("Daily table is no longer the expected unpartitioned external table")
    return table["StorageDescriptor"]["Location"].rstrip("/") + "/"


def verify_sql(bucket, profile, region, run_id):
    """Use the existing Athena reconciliation query after a location change."""
    command = [sys.executable, "-m", "src.transitiq.processing.verify_daily_athena",
               "--bucket", bucket, "--profile", profile, "--region", region,
               "--run-id", run_id]
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    if result.returncode:
        raise RuntimeError(f"Athena reconciliation failed: {(result.stderr or result.stdout)[-1000:]}")
    print(result.stdout, end="")


def change_location(athena, result_bucket, location):
    """Change only the S3 folder that this external Athena table reads."""
    sql = f"ALTER TABLE {TABLE} SET LOCATION '{location}'"
    run_query(athena, sql, f"s3://{result_bucket}/athena-results/daily-ridership/")


def record_operation(s3, bucket, old_id, new_id, status, comparison, error=None):
    """Keep a small immutable record of the attempted catalog switch."""
    attempt_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid4().hex[:8]
    record = {"status": status, "table": TABLE, "old_run_id": old_id,
              "new_run_id": new_id, "checked_at_utc": datetime.now(timezone.utc).isoformat(),
              "comparison": comparison, "error": None if error is None else str(error)[-800:]}
    key = f"operations/promotions/daily-ridership/attempt_id={attempt_id}/record.json"
    put_immutable(s3, bucket, key, (json.dumps(record, indent=2, sort_keys=True) + "\n").encode(),
                  "application/json")
    print(f"Operation record: s3://{bucket}/{key}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bucket", default=os.getenv("TRANSITIQ_S3_BUCKET"))
    parser.add_argument("--old", required=True, help="Currently active approved run ID")
    parser.add_argument("--new", required=True, help="Candidate approved run ID")
    parser.add_argument("--profile", default=os.getenv("AWS_PROFILE", "transitiq"))
    parser.add_argument("--region", default=os.getenv("AWS_REGION", "us-east-1"))
    parser.add_argument("--apply", action="store_true", help="Change the Athena location")
    args = parser.parse_args()
    if not args.bucket or not re.fullmatch(r"[a-z0-9.-]+", args.bucket):
        parser.error("Provide a valid TransitIQ S3 bucket")
    if args.old == args.new or any(not re.fullmatch(r"[A-Za-z0-9_-]+", value)
                                   for value in (args.old, args.new)):
        parser.error("Provide two different exact run IDs")

    session = boto3.Session(profile_name=args.profile, region_name=args.region)
    s3, glue, athena = session.client("s3"), session.client("glue"), session.client("athena")
    audit_ridership(s3, args.bucket, "daily-ridership")
    comparison = compare_versions(s3, args.bucket, "daily-ridership", args.old, args.new)
    if comparison["changed"]:
        raise ValueError("Previously saved estimates changed; review them before promotion")
    old_location = (f"s3://{args.bucket}/silver/mta/daily-ridership/"
                    f"version={args.old}/")
    new_location = (f"s3://{args.bucket}/silver/mta/daily-ridership/"
                    f"version={args.new}/")
    current = table_location(glue)
    if current == new_location:
        print("Athena already points to the candidate; no change needed.")
        verify_sql(args.bucket, args.profile, args.region, args.new)
        return
    if current != old_location:
        raise ValueError(f"Athena points to an unexpected version: {current}")
    print(f"Current Athena location: {old_location}")
    print(f"Approved candidate: {new_location}")
    if not args.apply:
        print("Ready; add --apply to change the table and run SQL reconciliation.")
        return

    try:
        change_location(athena, args.bucket, new_location)
        if table_location(glue) != new_location:
            raise ValueError("Athena did not retain the candidate location")
        verify_sql(args.bucket, args.profile, args.region, args.new)
        record_operation(s3, args.bucket, args.old, args.new, "passed", comparison)
        print(f"PASS: {TABLE} now reads approved version {args.new}")
    except Exception as error:
        # Restore the old pointer if our attempt reached the candidate location.
        current = table_location(glue)
        if current == new_location:
            change_location(athena, args.bucket, old_location)
            if table_location(glue) != old_location:
                raise RuntimeError("Rollback did not restore the old Athena location") from error
            verify_sql(args.bucket, args.profile, args.region, args.old)
            print("Restored and verified the previous Athena version.", file=sys.stderr)
        record_operation(s3, args.bucket, args.old, args.new, "failed", comparison, error)
        raise


if __name__ == "__main__":
    main()
