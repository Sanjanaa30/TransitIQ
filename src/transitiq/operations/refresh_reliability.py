"""Check or refresh one reliability family without moving its Athena table."""

import argparse
from datetime import date, datetime, timezone
import os
import re
from uuid import uuid4

from src.transitiq.operations.audit_core import keys_under, read_json
from src.transitiq.operations.audit_reliability import audit
from src.transitiq.operations.check_reliability_revisions import SOURCES
from src.transitiq.operations.refresh_ridership import revision, run_step, save_failure
from src.transitiq.s3_store import s3_client, split_s3_uri


MODULES = {
    "lirr-otp": "lirr_otp",
    "metro-north-otp": "metro_north_otp",
    "metro-north-service": "metro_north_reliability",
    "sir-otp": "sir_otp",
    "subway-customer-journey": "subway_journey",
    "subway-terminal-otp": "subway_otp",
}


def saved_versions(s3, bucket, family, source_id):
    """Return completed Bronze runs and the subset with complete Gold manifests."""
    prefix = f"bronze/mta/reliability/{family}/source_id={source_id}/"
    bronze = []
    for key in keys_under(s3, bucket, prefix, "/manifest.json"):
        item = read_json(s3, bucket, key)
        if (item.get("status") != "passed" or item.get("source_id") != source_id
                or f"/run_id={item['run_id']}/" not in key):
            raise ValueError(f"Invalid reliability Bronze manifest: {key}")
        bronze.append((key, item))
    gold_keys = set(keys_under(s3, bucket, f"gold/reliability/{family}/",
                               "/manifest.json"))
    approved = [(key, item) for key, item in bronze
                if f"gold/reliability/{family}/version={item['run_id']}/manifest.json" in gold_keys]
    if not approved:
        raise ValueError(f"No approved {family} baseline")
    return bronze, approved, gold_keys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--family", choices=sorted(SOURCES), required=True)
    parser.add_argument("--bucket", default=os.getenv("TRANSITIQ_S3_BUCKET"))
    parser.add_argument("--profile", default=os.getenv("AWS_PROFILE", "transitiq"))
    parser.add_argument("--region", default=os.getenv("AWS_REGION", "us-east-1"))
    parser.add_argument("--end-month", help="Last reporting month, YYYY-MM")
    parser.add_argument("--apply", action="store_true", help="Build a new checked candidate")
    args = parser.parse_args()
    if not args.bucket:
        parser.error("Provide --bucket or TRANSITIQ_S3_BUCKET")

    source_id = SOURCES[args.family]
    s3 = s3_client(args.profile, args.region)
    bronze, approved, gold_keys = saved_versions(s3, args.bucket, args.family, source_id)
    latest = max(approved, key=lambda pair: pair[1]["run_id"])[1]
    current = revision(source_id)
    print(f"{args.family}: saved revision {latest['source_rows_updated_at_utc']}")
    print(f"{args.family}: publisher revision {current}")
    print(f"Saved coverage: {latest['requested_start_month']} through "
          f"{latest['requested_end_month']}")
    if not args.apply:
        print("Action: review refresh" if current != latest["source_rows_updated_at_utc"]
              else "Action: no publisher revision detected")
        print("Read-only check; no S3 version or Athena table changed.")
        return

    if not args.end_month or not re.fullmatch(r"\d{4}-\d{2}", args.end_month):
        parser.error("--apply requires --end-month YYYY-MM")
    try:
        date.fromisoformat(args.end_month + "-01")
    except ValueError as error:
        parser.error(str(error))
    start, end = latest["requested_start_month"], args.end_month
    if end < latest["requested_end_month"]:
        parser.error("--end-month cannot shorten the approved coverage")
    if current == latest["source_rows_updated_at_utc"] and end == latest["requested_end_month"]:
        print("Already current for this coverage; no new objects written.")
        return

    matching = [(key, item) for key, item in bronze
                if item["requested_start_month"] == start
                and item["requested_end_month"] == end
                and item["source_rows_updated_at_utc"] == current]
    if len(matching) > 1:
        raise ValueError("Multiple completed Bronze runs match this source revision and coverage")
    attempt_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid4().hex[:8]
    coverage = {"start_month": start, "end_month": end, "publisher_revision": current}
    stage = "bronze"
    try:
        if matching:
            bronze_uri = f"s3://{args.bucket}/{matching[0][0].removesuffix('/manifest.json')}"
            print(f"Resuming approved Bronze: {bronze_uri}")
        else:
            output = run_step(f"src.transitiq.ingestion.{MODULES[args.family]}",
                              ["--start-month", start, "--end-month", end,
                               "--bucket", args.bucket, "--profile", args.profile,
                               "--region", args.region, "--upload"])
            line = next((line for line in output.splitlines() if line.startswith("PASS: s3://")), None)
            if not line:
                raise ValueError("Ingester did not report a completed Bronze manifest")
            bronze_uri = line.removeprefix("PASS: ").removesuffix("/manifest.json")
            saved_bucket, saved_key = split_s3_uri(bronze_uri)
            if saved_bucket != args.bucket or not saved_key.startswith(
                    f"bronze/mta/reliability/{args.family}/source_id={source_id}/"):
                raise ValueError("Ingester reported an unexpected Bronze location")
            saved = read_json(s3, args.bucket, saved_key + "/manifest.json")
            if (saved["source_rows_updated_at_utc"] != current
                    or saved["requested_start_month"] != start
                    or saved["requested_end_month"] != end):
                raise ValueError("Saved Bronze revision or coverage changed during refresh")
        stage = "silver_gold"
        run_id = bronze_uri.rsplit("/run_id=", 1)[-1]
        gold_key = f"gold/reliability/{args.family}/version={run_id}/manifest.json"
        if gold_key not in gold_keys:
            run_step(f"src.transitiq.processing.{MODULES[args.family]}",
                     ["--bronze-run", bronze_uri, "--profile", args.profile,
                      "--region", args.region, "--publish"])
        stage = "audit"
        audit(s3, args.bucket)
        print(f"PASS: {args.family} candidate {run_id}; Athena remains on its prior version")
    except Exception as error:
        save_failure(s3, args.bucket, args.family, attempt_id, stage, coverage, error)
        raise


if __name__ == "__main__":
    main()
