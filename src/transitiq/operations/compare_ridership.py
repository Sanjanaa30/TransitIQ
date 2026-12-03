"""Compare two approved ridership versions before changing an Athena table."""

import argparse
import hashlib
from io import BytesIO
import json
import os

import pyarrow.parquet as pq

from src.transitiq.s3_store import read_bytes, s3_client


def approved_rows(s3, bucket, family, run_id):
    """Read a Silver version only when its quality and Gold approvals agree."""
    gold_key = f"gold/{family}/version={run_id}/manifest.json"
    quality_key = f"quality/mta/{family}/version={run_id}/report.json"
    gold = json.loads(read_bytes(s3, bucket, gold_key))
    quality = json.loads(read_bytes(s3, bucket, quality_key))
    expected_path = f"s3://{bucket}/silver/mta/{family}/version={run_id}/records.parquet"
    if (gold.get("status") != "passed" or quality.get("status") != "passed"
            or gold.get("bronze_run_id") != run_id
            or quality.get("bronze_run_id") != run_id
            or gold.get("silver_path") != expected_path):
        raise ValueError(f"Version {run_id} lacks a matching Gold and quality approval")
    body = read_bytes(s3, bucket, expected_path.removeprefix(f"s3://{bucket}/"))
    if hashlib.sha256(body).hexdigest() != quality["silver_sha256"]:
        raise ValueError(f"Version {run_id} Silver file differs from its quality report")
    rows = pq.read_table(BytesIO(body)).to_pylist()
    if len(rows) != quality["row_count"]:
        raise ValueError(f"Version {run_id} row count differs from its quality report")
    date_field = "travel_date" if family == "daily-ridership" else "month_start"
    values = {(row[date_field], row["service_id"]): row["ridership_estimate"] for row in rows}
    if len(values) != len(rows):
        raise ValueError(f"Version {run_id} has repeated service and date keys")
    return values


def compare_versions(s3, bucket, family, old_id, new_id):
    """Count additions and revisions; reject lost service-date keys."""
    old = approved_rows(s3, bucket, family, old_id)
    new = approved_rows(s3, bucket, family, new_id)
    removed = sorted(old.keys() - new.keys())
    added = sorted(new.keys() - old.keys())
    changed = sorted(key for key in old.keys() & new.keys() if old[key] != new[key])
    print(f"{family}: {len(old):,} earlier rows; {len(new):,} candidate rows")
    print(f"Overlap: {len(old.keys() & new.keys()):,}; added: {len(added):,}; "
          f"changed: {len(changed):,}; removed: {len(removed):,}")
    for day, service in changed[:5]:
        print(f"Changed {day} {service}: {old[(day, service)]} -> {new[(day, service)]}")
    if removed:
        raise ValueError(f"Candidate removed previously approved dates, starting with {removed[0]}")
    print("PASS: candidate retains every previously approved service-date key")
    return {"old_rows": len(old), "new_rows": len(new), "added": len(added),
            "changed": len(changed), "removed": len(removed)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--family", choices=("monthly", "daily"), required=True)
    parser.add_argument("--old", required=True, help="Earlier approved run ID")
    parser.add_argument("--new", required=True, help="Candidate approved run ID")
    parser.add_argument("--bucket", default=os.getenv("TRANSITIQ_S3_BUCKET"))
    parser.add_argument("--profile", default=os.getenv("AWS_PROFILE", "transitiq"))
    parser.add_argument("--region", default=os.getenv("AWS_REGION", "us-east-1"))
    args = parser.parse_args()
    if not args.bucket or args.old == args.new:
        parser.error("Provide the bucket and two different approved run IDs")
    family = f"{args.family}-ridership"
    s3 = s3_client(args.profile, args.region)
    compare_versions(s3, args.bucket, family, args.old, args.new)


if __name__ == "__main__":
    main()
