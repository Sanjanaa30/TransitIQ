"""Check publisher revisions; optionally build a new monthly or daily candidate.

Without --apply this command only reads the publisher metadata and S3 manifests.
With --apply it resumes a matching Bronze run, or creates one, then builds Gold.
It never repoints an Athena table or enables a schedule.
"""

import argparse
from datetime import datetime, timezone
import json
import os
import re
import subprocess
import sys
from uuid import uuid4

from src.transitiq.operations.audit_core import audit_ridership, keys_under, read_json
from src.transitiq.operations.compare_ridership import compare_versions
from src.transitiq.s3_store import put_immutable, s3_client, split_s3_uri


SOURCES = {
    "monthly": ("monthly-ridership", "xfre-bxip", "start_month", "end_month"),
    "daily": ("daily-ridership", "sayj-mze2", "start_date", "end_date"),
}


def revision(source_id):
    """Read the publisher's current update time, without requesting data rows."""
    from urllib.request import Request, urlopen

    url = f"https://data.ny.gov/api/views/{source_id}.json"
    request = Request(url, headers={"User-Agent": "TransitIQ/1.0"})
    with urlopen(request, timeout=40) as response:
        body = response.read(2_000_001)
    if len(body) > 2_000_000:
        raise ValueError("Publisher metadata is unexpectedly large")
    stamp = json.loads(body).get("rowsUpdatedAt")
    if type(stamp) is not int:
        raise ValueError("Publisher metadata has no rowsUpdatedAt timestamp")
    return datetime.fromtimestamp(stamp, timezone.utc).isoformat()


def saved_runs(s3, bucket, family, source_id):
    """Find only completed Bronze runs for this source."""
    prefix = f"bronze/mta/{family}/source_id={source_id}/"
    result = []
    for key in keys_under(s3, bucket, prefix, "/manifest.json"):
        item = read_json(s3, bucket, key)
        if item.get("status") != "passed" or item.get("source_id") != source_id:
            raise ValueError(f"Invalid saved Bronze approval: {key}")
        result.append((key, item))
    return result


def run_step(module, arguments):
    """Use the existing checked ingester or processor; show its final result."""
    command = [sys.executable, "-m", module, *arguments]
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    if result.stdout:
        print(result.stdout, end="")
    if result.returncode:
        raise RuntimeError(f"{module} failed: {result.stderr.strip()[-800:]}")
    return result.stdout


def save_failure(s3, bucket, family, attempt_id, stage, coverage, error):
    """Leave one small durable record for a failed write attempt."""
    record = {
        "status": "failed", "family": family, "stage": stage,
        "attempt_id": attempt_id, "checked_at_utc": datetime.now(timezone.utc).isoformat(),
        "requested_coverage": coverage, "error_type": type(error).__name__,
        "error_message": str(error)[-800:],
        "note": "Existing approved Gold and Athena versions were not changed by this runner.",
    }
    key = f"operations/failures/{family}/attempt_id={attempt_id}/record.json"
    body = (json.dumps(record, indent=2, sort_keys=True) + "\n").encode()
    put_immutable(s3, bucket, key, body, "application/json")
    print(f"Failure record: s3://{bucket}/{key}", file=sys.stderr)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--family", choices=sorted(SOURCES), required=True)
    parser.add_argument("--bucket", default=os.getenv("TRANSITIQ_S3_BUCKET"))
    parser.add_argument("--profile", default=os.getenv("AWS_PROFILE", "transitiq"))
    parser.add_argument("--region", default=os.getenv("AWS_REGION", "us-east-1"))
    parser.add_argument("--end", help="Last month YYYY-MM or travel date YYYY-MM-DD")
    parser.add_argument("--apply", action="store_true", help="Build a checked candidate in S3")
    args = parser.parse_args()
    if not args.bucket:
        parser.error("Provide --bucket or TRANSITIQ_S3_BUCKET")
    family, source_id, start_field, end_field = SOURCES[args.family]
    s3 = s3_client(args.profile, args.region)
    runs = saved_runs(s3, args.bucket, family, source_id)
    if not runs:
        raise ValueError(f"No existing approved {family} baseline")
    gold_keys = set(keys_under(s3, args.bucket, f"gold/{family}/", "/manifest.json"))
    approved = [(key, item) for key, item in runs
                if f"gold/{family}/version={item['run_id']}/manifest.json" in gold_keys]
    if not approved:
        raise ValueError(f"No complete Gold version exists for {family}")
    # A Bronze run without Gold is a candidate to resume, not the approved baseline.
    latest = max(approved, key=lambda pair: pair[1]["run_id"])[1]
    current = revision(source_id)
    print(f"{family}: saved revision {latest['source_rows_updated_at_utc']}")
    print(f"{family}: publisher revision {current}")
    print(f"Saved coverage: {latest[start_field]} through {latest[end_field]}")
    if not args.apply:
        print("Action: review refresh" if current != latest["source_rows_updated_at_utc"]
              else "Action: no publisher revision detected")
        print("Read-only check; no S3 data or Athena table changed.")
        return

    if not args.end:
        parser.error("--apply requires --end; choose the last date or month explicitly")
    start, end = latest[start_field], args.end
    pattern = r"\d{4}-\d{2}" if args.family == "monthly" else r"\d{4}-\d{2}-\d{2}"
    if not re.fullmatch(pattern, end) or end < latest[end_field]:
        parser.error("--end must be a valid YYYY-MM or YYYY-MM-DD at least as late as saved coverage")
    if current == latest["source_rows_updated_at_utc"] and end == latest[end_field]:
        print("Already current for this coverage; no new objects written.")
        return

    attempt_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid4().hex[:8]
    coverage = {start_field: start, end_field: end, "publisher_revision": current}
    matching = [(key, item) for key, item in runs
                if item[start_field] == start and item[end_field] == end
                and item["source_rows_updated_at_utc"] == current]
    if len(matching) > 1:
        raise ValueError("More than one completed Bronze run matches this revision and coverage")
    stage = "bronze"
    try:
        if matching:
            bronze_uri = f"s3://{args.bucket}/{matching[0][0].removesuffix('/manifest.json')}"
            print(f"Resuming approved Bronze: {bronze_uri}")
        else:
            options = (["--start-month", start, "--end-month", end] if args.family == "monthly"
                       else ["--start-date", start, "--end-date", end])
            output = run_step(f"src.transitiq.ingestion.{family.replace('-', '_')}",
                              [*options, "--bucket", args.bucket, "--profile", args.profile,
                               "--region", args.region, "--upload"])
            line = next((line for line in output.splitlines() if line.startswith("PASS: s3://")), None)
            if not line:
                raise ValueError("Ingester did not report a completed Bronze manifest")
            bronze_uri = line.removeprefix("PASS: ").removesuffix("/manifest.json")
            saved_bucket, saved_key = split_s3_uri(bronze_uri)
            if saved_bucket != args.bucket or not saved_key.startswith(
                    f"bronze/mta/{family}/source_id={source_id}/"):
                raise ValueError("Ingester reported an unexpected Bronze location")
            saved = read_json(s3, args.bucket, saved_key + "/manifest.json")
            if (saved["source_rows_updated_at_utc"] != current
                    or saved[start_field] != start or saved[end_field] != end):
                raise ValueError("Saved Bronze revision or coverage changed during refresh")
        stage = "silver_gold"
        run_id = bronze_uri.rsplit("/run_id=", 1)[-1]
        gold_key = f"gold/{family}/version={run_id}/manifest.json"
        if gold_key not in gold_keys:
            run_step(f"src.transitiq.processing.{family.replace('-', '_')}",
                     ["--bronze-run", bronze_uri, "--profile", args.profile,
                      "--region", args.region, "--publish"])
        stage = "audit"
        audit_ridership(s3, args.bucket, family)
        compare_versions(s3, args.bucket, family, latest["run_id"], run_id)
        print(f"PASS: new {family} candidate {run_id}; Athena table remains on its prior version")
    except Exception as error:
        save_failure(s3, args.bucket, family, attempt_id, stage, coverage, error)
        raise


if __name__ == "__main__":
    main()
