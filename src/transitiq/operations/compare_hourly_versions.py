"""Compare two approved hourly Silver versions for one month, without writes."""

import argparse
from decimal import Decimal
import hashlib
from io import BytesIO
import json
import os

from src.transitiq.ingestion.backfill_hourly_month import month_windows
from src.transitiq.ingestion.hourly_aggregates import source_id_for
from src.transitiq.s3_store import read_bytes, s3_client


KINDS = {
    "complex-hour": ("source_mode", "station_complex_id", "local_hour"),
    "fare-month": ("source_mode", "station_complex_id", "payment_method", "fare_class_category"),
}


def approved_rows(s3, bucket, source_id, month, set_id, kind):
    """Read a Parquet file only when its Gold and quality hashes approve it."""
    import pyarrow.parquet as pq

    base = f"source_id={source_id}/month={month}/bronze_set_id={set_id}"
    gold = json.loads(read_bytes(s3, bucket, f"gold/hourly-entries/{base}/manifest.json"))
    quality = json.loads(read_bytes(s3, bucket, f"quality/mta/hourly-entries/{base}/report.json"))
    field = "complex_hour" if kind == "complex-hour" else "fare_month"
    key = f"silver/mta/hourly-entries/{kind}/{base}/records.parquet"
    body = read_bytes(s3, bucket, key)
    if (gold.get("status") != "passed" or quality.get("status") != "passed"
            or gold.get("bronze_set_id") != set_id or quality.get("bronze_set_id") != set_id
            or gold.get(f"{field}_path") != f"s3://{bucket}/{key}"
            or hashlib.sha256(body).hexdigest() != quality.get(f"{field}_sha256")):
        raise ValueError(f"Unapproved or changed {kind} file: {set_id}")
    return pq.read_table(BytesIO(body)).to_pylist()


def compare(old_rows, new_rows, kind):
    key_fields = KINDS[kind]
    values = ("entry_estimate", "source_rows")
    if kind == "fare-month":
        values += ("transfer_subset_estimate",)

    def keyed(rows):
        result = {}
        for row in rows:
            key = tuple(row[field] for field in key_fields)
            if key in result:
                raise ValueError(f"Repeated {kind} key: {key}")
            result[key] = tuple(row[field] for field in values)
        return result

    old, new = keyed(old_rows), keyed(new_rows)
    added, removed = new.keys() - old.keys(), old.keys() - new.keys()
    changed = [key for key in old.keys() & new.keys() if old[key] != new[key]]
    old_total = sum((row["entry_estimate"] for row in old_rows), Decimal(0))
    new_total = sum((row["entry_estimate"] for row in new_rows), Decimal(0))
    print(f"{kind}: old {len(old):,} groups; new {len(new):,} groups; "
          f"added {len(added)}; removed {len(removed)}; changed {len(changed)}")
    print(f"  estimated entries: {old_total} -> {new_total}; difference {new_total - old_total}")
    for key in sorted(changed)[:5]:
        print(f"  example {key}: {old[key]} -> {new[key]}")
    return old_total, new_total


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--month", required=True)
    parser.add_argument("--old", required=True, help="Earlier bronze_set_id")
    parser.add_argument("--new", required=True, help="New candidate bronze_set_id")
    parser.add_argument("--bucket", default=os.getenv("TRANSITIQ_S3_BUCKET"))
    parser.add_argument("--profile", default=os.getenv("AWS_PROFILE", "transitiq"))
    parser.add_argument("--region", default=os.getenv("AWS_REGION", "us-east-1"))
    args = parser.parse_args()
    if not args.bucket or args.old == args.new:
        parser.error("Provide a bucket and two distinct month versions")

    source_id = source_id_for(*month_windows(args.month)[0])
    s3 = s3_client(args.profile, args.region)
    totals = []
    for kind in KINDS:
        old = approved_rows(s3, args.bucket, source_id, args.month, args.old, kind)
        new = approved_rows(s3, args.bucket, source_id, args.month, args.new, kind)
        totals.append(compare(old, new, kind))
    if totals[0] != totals[1]:
        raise ValueError("The two summary views no longer reconcile")
    print("PASS: both versions are approved and each summary view reconciles")
    print("Read-only comparison; Athena partitions remain unchanged.")


if __name__ == "__main__":
    main()
