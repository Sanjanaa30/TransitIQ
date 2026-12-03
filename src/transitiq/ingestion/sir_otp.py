"""Save a checked snapshot of Staten Island Railway on-time performance."""

import argparse
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import json
import os
from urllib.parse import urlencode
from uuid import uuid4

from src.transitiq.ingestion.subway_otp import fetch, next_month
from src.transitiq.s3_store import put_immutable, s3_client


SOURCE_ID = "fccm-griq"
SOURCE_URL = f"https://data.ny.gov/resource/{SOURCE_ID}.json"
METADATA_URL = f"https://data.ny.gov/api/views/{SOURCE_ID}.json"
GROUPS = {"7-Day", "Weekday", "Weekend", "AM Rush", "PM Rush"}
REQUIRED = ("month", "day_time", "delayed_trains", "on_time_trips",
            "on_time_performance", "delayed_trains_with_boat",
            "on_time_trips_with_boat", "on_time_performance_with", "scheduled_trips")


def source_revision() -> str:
    """Read the source's revision timestamp for a consistent snapshot."""
    stamp = json.loads(fetch(METADATA_URL)).get("rowsUpdatedAt")
    if type(stamp) is not int:
        raise ValueError("Publisher revision is unavailable")
    return datetime.fromtimestamp(stamp, timezone.utc).isoformat()


def checked_rows(rows: object, first: str, last: str) -> dict:
    """Check unique month/group rows and keep the five groups distinct."""
    if not isinstance(rows, list) or not rows or len(rows) >= 1000:
        raise ValueError("Expected a nonempty, bounded list of SIR rows")
    seen, months = set(), set()
    for row in rows:
        if not isinstance(row, dict) or not set(REQUIRED).issubset(row):
            raise ValueError("SIR row is missing a required field")
        month = row["month"][:10]
        if date.fromisoformat(month).day != 1 or not first <= month[:7] <= last:
            raise ValueError(f"Invalid SIR month: {month}")
        group = row["day_time"]
        if group not in GROUPS or (month, group) in seen:
            raise ValueError(f"Unknown or repeated SIR time group: {month} {group}")
        seen.add((month, group))
        months.add(month[:7])
        try:
            scheduled = int(row["scheduled_trips"])
            on_time = int(row["on_time_trips"])
            delayed = int(row["delayed_trains"])
            boat_on_time = int(row["on_time_trips_with_boat"])
            boat_delayed = int(row["delayed_trains_with_boat"])
            rates = (Decimal(row["on_time_performance"]),
                     Decimal(row["on_time_performance_with"]))
        except (ValueError, TypeError, InvalidOperation) as error:
            raise ValueError(f"Invalid SIR performance value: {month} {group}") from error
        if (scheduled <= 0 or min(on_time, delayed, boat_on_time, boat_delayed) < 0
                or on_time > scheduled or boat_on_time > scheduled
                or any(not rate.is_finite() or not 0 <= rate <= 1 for rate in rates)):
            raise ValueError(f"Out-of-range SIR performance: {month} {group}")
    if len(seen) != len(months) * len(GROUPS):
        raise ValueError("A SIR month is missing one or more time groups")
    return {"row_count": len(rows), "observed_months": len(months),
            "first_observed_month": min(months), "last_observed_month": max(months),
            "time_groups": sorted(GROUPS)}


def collect(first: str, last: str) -> tuple[bytes, dict]:
    """Download one complete source response and compare it with API count."""
    if date.fromisoformat(first + "-01") < date(2019, 1, 1) or first > last:
        raise ValueError("Choose an ordered month range starting in 2019")
    end = next_month(last)
    where = f"month >= '{first}-01T00:00:00' AND month < '{end}-01T00:00:00'"
    query = urlencode({"$where": where, "$order": "month ASC,day_time ASC", "$limit": 1000})
    request_url = f"{SOURCE_URL}?{query}"
    before = source_revision()
    body = fetch(request_url)
    report = checked_rows(json.loads(body), first, last)
    count_url = f"{SOURCE_URL}?{urlencode({'$select': 'count(*) as rows', '$where': where})}"
    total = json.loads(fetch(count_url))
    after = source_revision()
    if before != after or len(total) != 1 or int(total[0]["rows"]) != report["row_count"]:
        raise ValueError("Publisher changed or source response is incomplete")
    return body, {"status": "passed", "source_id": SOURCE_ID, "source_url": SOURCE_URL,
                  "request_url": request_url, "requested_start_month": first,
                  "requested_end_month": last, "source_rows_updated_at_utc": after,
                  "retrieved_at_utc": datetime.now(timezone.utc).isoformat(),
                  "response_file": "response.json", "response_bytes": len(body),
                  "response_sha256": hashlib.sha256(body).hexdigest(), **report}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start-month", required=True)
    parser.add_argument("--end-month", required=True)
    parser.add_argument("--bucket", default=os.getenv("TRANSITIQ_S3_BUCKET"))
    parser.add_argument("--profile", default=os.getenv("AWS_PROFILE", "transitiq"))
    parser.add_argument("--region", default=os.getenv("AWS_REGION", "us-east-1"))
    parser.add_argument("--upload", action="store_true")
    args = parser.parse_args()
    body, manifest = collect(args.start_month, args.end_month)
    print(f"PASS: {manifest['row_count']} SIR OTP rows across {manifest['observed_months']} months")
    print("Time groups: " + ", ".join(manifest["time_groups"]))
    if not args.upload:
        print("Preview only; add --upload to save Bronze.")
        return
    if not args.bucket:
        parser.error("Pass --bucket before --upload")
    client = s3_client(args.profile, args.region)
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid4().hex[:8]
    prefix = (f"bronze/mta/reliability/sir-otp/source_id={SOURCE_ID}/"
              f"period={args.start_month}_to_{args.end_month}/run_id={run_id}")
    put_immutable(client, args.bucket, prefix + "/response.json", body, "application/json")
    manifest["run_id"] = run_id
    manifest_body = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode()
    put_immutable(client, args.bucket, prefix + "/manifest.json", manifest_body,
                  "application/json")
    print(f"PASS: s3://{args.bucket}/{prefix}/manifest.json")


if __name__ == "__main__":
    main()
