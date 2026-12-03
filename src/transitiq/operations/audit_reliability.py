"""Check each approved reliability dataset against its saved files."""

import argparse
import hashlib
import json
import os

from src.transitiq.s3_store import read_bytes, s3_client


def audit(s3, bucket):
    """Verify every approved reliability version, including later refreshes."""
    pages = s3.get_paginator("list_objects_v2").paginate(Bucket=bucket,
                                                        Prefix="gold/reliability/")
    keys = sorted(item["Key"] for page in pages for item in page.get("Contents", [])
                  if item["Key"].endswith("/manifest.json"))
    families = set()
    for key in keys:
        name = key.split("/")[2]
        families.add(name)
        manifest = json.loads(read_bytes(s3, bucket, key))
        quality_key = manifest["quality_path"].removeprefix(f"s3://{bucket}/")
        silver_key = manifest["silver_path"].removeprefix(f"s3://{bucket}/")
        quality = json.loads(read_bytes(s3, bucket, quality_key))
        silver = read_bytes(s3, bucket, silver_key)
        metrics = read_bytes(s3, bucket, key.rsplit("/", 1)[0] + "/metrics.json")
        if (manifest.get("status") != "passed" or quality.get("status") != "passed"
                or manifest["source_id"] != quality["source_id"]
                or manifest["bronze_run_id"] != quality["bronze_run_id"]
                or hashlib.sha256(silver).hexdigest() != quality["silver_sha256"]
                or hashlib.sha256(metrics).hexdigest() != manifest["metrics_sha256"]):
            raise ValueError(f"Saved reliability version differs from its approval: {key}")
        print(f"PASS: {name}; {manifest['coverage']['first_month']} through "
              f"{manifest['coverage']['last_month']}")
    if not keys or len(families) != 6:
        raise ValueError(f"Expected six approved reliability families, found {len(families)}")
    print(f"PASS: six reliability families and {len(keys)} approved versions have matching quality, Silver, and Gold")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bucket", default=os.getenv("TRANSITIQ_S3_BUCKET"))
    parser.add_argument("--profile", default=os.getenv("AWS_PROFILE", "transitiq"))
    parser.add_argument("--region", default=os.getenv("AWS_REGION", "us-east-1"))
    args = parser.parse_args()
    if not args.bucket:
        parser.error("Provide --bucket or TRANSITIQ_S3_BUCKET")
    audit(s3_client(args.profile, args.region), args.bucket)


if __name__ == "__main__":
    main()
