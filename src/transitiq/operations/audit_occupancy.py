"""Check every saved LIRR occupancy month without changing S3."""

import argparse
from collections import Counter
import hashlib
import json
import os
import re

from src.transitiq.s3_store import read_bytes, s3_client


SOURCES = {"trip": "73th-g5ad", "stop": "hb2b-cimm"}


def read_json(s3, bucket, key):
    return json.loads(read_bytes(s3, bucket, key))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bucket", default=os.getenv("TRANSITIQ_S3_BUCKET"))
    parser.add_argument("--profile", default=os.getenv("AWS_PROFILE", "transitiq"))
    parser.add_argument("--region", default=os.getenv("AWS_REGION", "us-east-1"))
    args = parser.parse_args()
    if not args.bucket:
        parser.error("Provide --bucket or TRANSITIQ_S3_BUCKET")

    s3 = s3_client(args.profile, args.region)
    count = Counter()
    for kind, source in SOURCES.items():
        prefix = f"gold/occupancy/lirr-{kind}/"
        pattern = re.compile(rf"{prefix}month=(\d{{4}}-\d{{2}})/version=([^/]+)/manifest\.json$")
        pages = s3.get_paginator("list_objects_v2").paginate(Bucket=args.bucket, Prefix=prefix)
        keys = [item["Key"] for page in pages for item in page.get("Contents", [])]
        versions = sorted((match.group(1), match.group(2), key)
                          for key in keys if (match := pattern.fullmatch(key)))
        if len(versions) != len({month for month, _, _ in versions}):
            raise ValueError(f"Multiple approved {kind} versions for one month")

        for month, run_id, gold_key in versions:
            gold = read_json(s3, args.bucket, gold_key)
            bronze_key = (f"bronze/mta/occupancy/lirr-{kind}/source_id={source}/"
                          f"month={month}/run_id={run_id}/manifest.json")
            bronze = read_json(s3, args.bucket, bronze_key)
            quality_key = gold["quality_path"].removeprefix(f"s3://{args.bucket}/")
            quality = read_json(s3, args.bucket, quality_key)
            for name, report in (("Bronze", bronze), ("quality", quality), ("Gold", gold)):
                if (report.get("status") != "passed" or report.get("source_id") != source
                        or report.get("service_month") != month):
                    raise ValueError(f"{kind} {month}: {name} does not approve this month")
            if (bronze["run_id"] != run_id or quality["bronze_run_id"] != run_id
                    or gold["bronze_run_id"] != run_id):
                raise ValueError(f"{kind} {month}: mismatched run IDs")
            rows = bronze["row_count"]
            if rows != quality["trip_rows" if kind == "trip" else "silver_rows"] or rows != gold[
                    "trip_rows" if kind == "trip" else "stop_rows"]:
                raise ValueError(f"{kind} {month}: row counts differ")
            silver_key = gold["silver_path"].removeprefix(f"s3://{args.bucket}/")
            silver = read_bytes(s3, args.bucket, silver_key)
            metrics_key = gold_key.rsplit("/", 1)[0] + "/metrics.json"
            metrics = read_bytes(s3, args.bucket, metrics_key)
            if (hashlib.sha256(silver).hexdigest() != quality["silver_sha256"]
                    or hashlib.sha256(metrics).hexdigest() != gold["metrics_sha256"]):
                raise ValueError(f"{kind} {month}: saved file hash differs from approval")
            count[kind] += 1
        print(f"PASS: {count[kind]} LIRR {kind} months have matching Bronze, Silver, quality, Gold")
        print("Coverage:", versions[0][0], "through", versions[-1][0])


if __name__ == "__main__":
    main()
