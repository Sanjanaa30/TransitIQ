"""Read the newest complete live snapshot and report if it is still usable."""

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os

from botocore.exceptions import ClientError

from src.transitiq.s3_store import read_bytes, s3_client


FEEDS = {
    "alerts": ("gold/alerts/current/version=", "alerts.json"),
    "arrivals": ("gold/subway-arrivals/station_id=127/version=", "arrivals.json"),
}


def latest_snapshot(s3, bucket, feed):
    prefix, filename = FEEDS[feed]
    pages = s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix)
    manifests = sorted((item["Key"] for page in pages for item in page.get("Contents", [])
                        if item["Key"].endswith("/manifest.json")), reverse=True)
    for key in manifests:
        manifest = json.loads(read_bytes(s3, bucket, key))
        if manifest.get("status") != "complete":
            continue
        data_key = key.rsplit("/", 1)[0] + "/" + filename
        expected = manifest.get("files", {}).get(data_key)
        if not expected:
            continue
        try:
            body = read_bytes(s3, bucket, data_key)
        except ClientError as error:
            if error.response.get("Error", {}).get("Code") in {"NoSuchKey", "404"}:
                continue
            raise
        if len(body) != expected["bytes"] or hashlib.sha256(body).hexdigest() != expected["sha256"]:
            continue
        snapshot = json.loads(body)
        if snapshot.get("captured_at_utc") != manifest.get("captured_at_utc"):
            continue
        return key, snapshot
    return None, None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--feed", choices=FEEDS, required=True)
    parser.add_argument("--bucket", default=os.getenv("TRANSITIQ_S3_BUCKET"))
    parser.add_argument("--profile", default=os.getenv("AWS_PROFILE", "transitiq"))
    parser.add_argument("--region", default=os.getenv("AWS_REGION", "us-east-1"))
    args = parser.parse_args()
    if not args.bucket:
        parser.error("Provide --bucket or TRANSITIQ_S3_BUCKET")
    s3 = s3_client(args.profile, args.region)
    key, snapshot = latest_snapshot(s3, args.bucket, args.feed)
    if snapshot is None:
        print(f"UNAVAILABLE: no complete, hash-verified {args.feed} snapshot")
        return
    deadline = datetime.fromisoformat(snapshot["stale_after_utc"])
    if deadline.tzinfo is None:
        raise ValueError("Snapshot freshness deadline has no timezone")
    status = "CURRENT" if datetime.now(timezone.utc) < deadline else "STALE"
    print(f"{status}: {args.feed}; captured {snapshot['captured_at_utc']}; stale after {deadline.isoformat()}")
    print(f"Manifest: s3://{args.bucket}/{key}")


if __name__ == "__main__":
    main()
