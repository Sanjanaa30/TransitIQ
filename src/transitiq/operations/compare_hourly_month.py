"""Locate changed date windows in one saved hourly month without writing data."""

import argparse
from decimal import Decimal
import json
import os

from src.transitiq.ingestion.hourly_aggregates import fetch, revision
from src.transitiq.processing.hourly_month import find_month_manifest
from src.transitiq.s3_store import read_bytes, s3_client, split_s3_uri


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--month", required=True)
    parser.add_argument("--bronze-set-id", help="Choose the saved month version to compare")
    parser.add_argument("--bucket", default=os.getenv("TRANSITIQ_S3_BUCKET"))
    parser.add_argument("--profile", default=os.getenv("AWS_PROFILE", "transitiq"))
    parser.add_argument("--region", default=os.getenv("AWS_REGION", "us-east-1"))
    args = parser.parse_args()
    if not args.bucket:
        parser.error("Provide --bucket or TRANSITIQ_S3_BUCKET")

    s3 = s3_client(args.profile, args.region)
    set_id, month = find_month_manifest(s3, args.bucket, args.month, args.bronze_set_id)
    source_id = month["source_id"]
    current_revision = revision(source_id)
    changed = []
    current_rows, current_entries = 0, Decimal(0)
    for window in month["windows"]:
        bucket, key = split_s3_uri(window["manifest_path"])
        if bucket != args.bucket:
            raise ValueError("Window manifest points to another bucket")
        saved = json.loads(read_bytes(s3, bucket, key))
        url = saved["independent_total"]["request_url"]
        if not url.startswith(f"https://data.ny.gov/resource/{source_id}.json?"):
            raise ValueError("Window total URL points to another source")
        body, _ = fetch(url)
        total = json.loads(body)
        if not isinstance(total, list) or len(total) != 1:
            raise ValueError("Publisher returned an invalid window total")
        new = int(total[0]["source_rows"]), Decimal(total[0]["entry_estimate"])
        old = int(window["source_rows"]), Decimal(window["entry_estimate"])
        current_rows += new[0]
        current_entries += new[1]
        if old != new:
            changed.append((window["start_date"], window["end_exclusive"]))
        print(f"{'DIFFERENT' if old != new else 'SAME'}: {window['start_date']} to "
              f"{window['end_exclusive']}; rows {old[0]} -> {new[0]}; "
              f"estimated entries {old[1]} -> {new[1]}", flush=True)
    if revision(source_id) != current_revision:
        raise ValueError("Publisher revised the source during this comparison")
    print(f"Saved set: {set_id}; saved revision: {month['source_rows_updated_at_utc']}")
    print(f"Publisher revision: {current_revision}")
    print(f"Current month totals: {current_rows:,} rows; {current_entries} estimated entries")
    print(f"Windows with different totals: {len(changed)} of {len(month['windows'])}")
    print("Equal totals do not prove individual station or fare groups are unchanged.")
    print("Read-only check; no S3 version or Athena partition changed.")


if __name__ == "__main__":
    main()
