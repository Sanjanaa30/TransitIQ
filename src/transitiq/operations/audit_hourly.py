"""Read the saved hourly month ledger and check each approved output."""

import argparse
from collections import Counter
import hashlib
import json
import os
import re

from src.transitiq.s3_store import read_bytes, s3_client


MONTH_KEY = re.compile(
    r"bronze/mta/hourly-entries-aggregates/source_id=([^/]+)/"
    r"month=(\d{4}-\d{2})/bronze_set_id=([^/]+)/manifest\.json$"
)


def read_json(client, bucket, key):
    return json.loads(read_bytes(client, bucket, key))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bucket", default=os.getenv("TRANSITIQ_S3_BUCKET"), required=False)
    parser.add_argument("--profile", default=os.getenv("AWS_PROFILE", "transitiq"))
    parser.add_argument("--region", default=os.getenv("AWS_REGION", "us-east-1"))
    args = parser.parse_args()
    if not args.bucket:
        parser.error("Provide --bucket or TRANSITIQ_S3_BUCKET")

    s3 = s3_client(args.profile, args.region)
    prefix = "bronze/mta/hourly-entries-aggregates/"
    pages = s3.get_paginator("list_objects_v2").paginate(Bucket=args.bucket, Prefix=prefix)
    keys = [item["Key"] for page in pages for item in page.get("Contents", [])]
    months = sorted((match.group(1), match.group(2), match.group(3), key)
                    for key in keys if (match := MONTH_KEY.fullmatch(key)))
    by_year = Counter()
    approved_months = set()
    for source, month, set_id, bronze_key in months:
        scope = f"source_id={source}/month={month}/bronze_set_id={set_id}"
        bronze = read_json(s3, args.bucket, bronze_key)
        quality_key = f"quality/mta/hourly-entries/{scope}/report.json"
        gold_key = f"gold/hourly-entries/{scope}/manifest.json"
        quality = read_json(s3, args.bucket, quality_key)
        gold = read_json(s3, args.bucket, gold_key)
        for name, report in (("Bronze", bronze), ("quality", quality), ("Gold", gold)):
            if (report.get("status") != "passed" or report.get("month") != month
                    or report.get("source_id") != source):
                raise ValueError(f"{month}: {name} does not approve this source and month")
        if (quality["bronze_set_id"] != set_id or gold["bronze_set_id"] != set_id
                or quality["source_rows"] != bronze["source_rows"]
                or quality["entry_estimate"] != bronze["entry_estimate"]):
            raise ValueError(f"{month}: source totals or version differ between stages")
        metrics_key = gold_key.rsplit("/", 1)[0] + "/metrics.json"
        metrics = read_bytes(s3, args.bucket, metrics_key)
        if hashlib.sha256(metrics).hexdigest() != gold["metrics_sha256"]:
            raise ValueError(f"{month}: Gold metrics hash differs from its manifest")
        for silver_path in (gold["complex_hour_path"], gold["fare_month_path"]):
            expected = f"s3://{args.bucket}/silver/mta/hourly-entries/"
            if not silver_path.startswith(expected) or not silver_path.endswith(
                    f"/{scope}/records.parquet"):
                raise ValueError(f"{month}: unexpected Silver path")
            s3.head_object(Bucket=args.bucket, Key=silver_path.removeprefix(f"s3://{args.bucket}/"))
        if month not in approved_months:
            by_year[month[:4]] += 1
            approved_months.add(month)

    print(f"PASS: {len(approved_months)} hourly months ({len(months)} versions) "
          "have matching Bronze, quality, Silver, and Gold")
    print("Approved months by year:", dict(sorted(by_year.items())))
    print("This audit reports saved months only; it never fills a missing month.")


if __name__ == "__main__":
    main()
