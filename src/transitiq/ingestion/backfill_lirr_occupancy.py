"""Resume bounded LIRR occupancy months through Bronze, Silver, Gold, Athena."""

import argparse
from datetime import date
import json
import os
import subprocess
import sys

from src.transitiq.ingestion.subway_otp import next_month
from src.transitiq.s3_store import read_bytes, s3_client


SOURCES = {"trip": "73th-g5ad", "stop": "hb2b-cimm"}
FIRST_MONTH = {"trip": "2022-07", "stop": "2024-01"}


def months(first: str, last: str):
    """Include both named months, stopping at each calendar boundary."""
    date.fromisoformat(first + "-01")
    date.fromisoformat(last + "-01")
    while first <= last:
        yield first
        first = next_month(first)


def approved_run(s3, bucket: str, kind: str, month: str) -> str | None:
    """Find the one completed Bronze run; ignore incomplete page uploads."""
    prefix = (f"bronze/mta/occupancy/lirr-{kind}/source_id={SOURCES[kind]}/"
              f"month={month}/run_id=")
    paginator = s3.get_paginator("list_objects_v2")
    manifests = [item["Key"] for page in paginator.paginate(Bucket=bucket, Prefix=prefix)
                 for item in page.get("Contents", [])
                 if item["Key"].endswith("/manifest.json")]
    if len(manifests) > 1:
        raise ValueError(f"{month}: multiple complete Bronze runs; choose one explicitly")
    if not manifests:
        return None
    manifest = json.loads(read_bytes(s3, bucket, manifests[0]))
    run_id = manifests[0].split("/run_id=")[-1].split("/")[0]
    if (manifest.get("status") != "passed" or manifest.get("source_id") != SOURCES[kind]
            or manifest.get("service_month") != month
            or manifest.get("run_id") != run_id):
        raise ValueError(f"{month}: Bronze manifest does not approve its own path")
    return manifests[0].rsplit("/", 1)[0]


def run_module(module: str, *arguments: str) -> None:
    """Show each existing command's output and stop at the first failure."""
    subprocess.run([sys.executable, "-m", module, *arguments], check=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kind", choices=SOURCES, required=True)
    parser.add_argument("--start-month", required=True)
    parser.add_argument("--end-month", required=True)
    parser.add_argument("--bucket", default=os.getenv("TRANSITIQ_S3_BUCKET"))
    parser.add_argument("--profile", default=os.getenv("AWS_PROFILE", "transitiq"))
    parser.add_argument("--region", default=os.getenv("AWS_REGION", "us-east-1"))
    args = parser.parse_args()
    if not args.bucket or args.start_month > args.end_month:
        parser.error("Provide a bucket and an ascending month range")
    if args.start_month < FIRST_MONTH[args.kind]:
        parser.error(f"{args.kind} source starts at {FIRST_MONTH[args.kind]}")
    periods = list(months(args.start_month, args.end_month))
    s3 = s3_client(args.profile, args.region)
    for month in periods:
        print(f"\nLIRR {args.kind} {month}", flush=True)
        run_prefix = approved_run(s3, args.bucket, args.kind, month)
        if run_prefix is None:
            run_module(f"src.transitiq.ingestion.lirr_{args.kind}_occupancy",
                       "--month", month, "--bucket", args.bucket,
                       "--profile", args.profile, "--region", args.region, "--upload")
            run_prefix = approved_run(s3, args.bucket, args.kind, month)
            if run_prefix is None:
                raise ValueError(f"{month}: ingestion did not complete Bronze")
        else:
            print(f"Already approved Bronze: s3://{args.bucket}/{run_prefix}", flush=True)
        run_id = run_prefix.rsplit("/run_id=", 1)[-1]
        run_module(f"src.transitiq.processing.lirr_{args.kind}_occupancy",
                   "--bronze-run", f"s3://{args.bucket}/{run_prefix}",
                   "--profile", args.profile, "--region", args.region, "--publish")
        run_module("src.transitiq.processing.verify_lirr_occupancy_athena",
                   "--kind", args.kind, "--month", month, "--run-id", run_id,
                   "--bucket", args.bucket, "--profile", args.profile,
                   "--region", args.region)
        print(f"PASS: {month} Bronze, Silver, Gold, and Athena", flush=True)
    print(f"PASS: {len(periods)} LIRR {args.kind} months checked", flush=True)


if __name__ == "__main__":
    main()
