"""Save a checked LIRR branch and system on-time performance snapshot."""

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


SOURCE_ID = "6kq9-5ikh"
SOURCE_URL = f"https://data.ny.gov/resource/{SOURCE_ID}.json"
METADATA_URL = f"https://data.ny.gov/api/views/{SOURCE_ID}.json"
REQUIRED = ("month", "branch_line", "otp", "off_peak")
LIMIT = 2000


def source_revision() -> str:
    stamp = json.loads(fetch(METADATA_URL)).get("rowsUpdatedAt")
    if type(stamp) is not int:
        raise ValueError("Publisher revision is unavailable")
    return datetime.fromtimestamp(stamp, timezone.utc).isoformat()


def checked_rows(rows: object, first: str, last: str) -> dict:
    """Keep branch rows distinct and require the publisher's system row."""
    if not isinstance(rows, list) or not rows or len(rows) >= LIMIT:
        raise ValueError("Expected a nonempty, bounded list of LIRR rows")
    seen, months, branches, system_months = set(), set(), set(), set()
    missing_peak = 0
    for row in rows:
        if not isinstance(row, dict) or not set(REQUIRED).issubset(row):
            raise ValueError("LIRR row is missing a required field")
        month = row["month"][:10]
        if date.fromisoformat(month).day != 1 or not first <= month[:7] <= last:
            raise ValueError(f"Invalid LIRR month: {month}")
        branch = row["branch_line"]
        if not isinstance(branch, str) or not branch or (month, branch) in seen:
            raise ValueError(f"Missing or repeated LIRR branch: {month} {branch}")
        seen.add((month, branch))
        months.add(month[:7])
        branches.add(branch)
        if branch == "System Total":
            system_months.add(month[:7])
        for field in ("otp", "am_peak", "pm_peak", "off_peak"):
            value = row.get(field)
            if value is None and field in ("am_peak", "pm_peak"):
                missing_peak += 1
                continue
            try:
                fraction = Decimal(value)
            except (InvalidOperation, TypeError) as error:
                raise ValueError(f"Invalid LIRR {field}: {month} {branch}") from error
            if not fraction.is_finite() or not 0 <= fraction <= 1:
                raise ValueError(f"Out-of-range LIRR {field}: {month} {branch}")
    expected_months = set()
    month = first
    while month <= last:
        expected_months.add(month)
        month = next_month(month)
    if months != expected_months or system_months != expected_months:
        raise ValueError("Missing LIRR month or published System Total row")
    return {"row_count": len(rows), "observed_months": len(months),
            "first_observed_month": min(months), "last_observed_month": max(months),
            "distinct_branch_labels": len(branches),
            "missing_peak_values": missing_peak}


def collect(first: str, last: str) -> tuple[bytes, dict]:
    """Download the requested history and check publisher revision and count."""
    if date.fromisoformat(first + "-01") < date(2019, 1, 1) or first > last:
        raise ValueError("Choose an ordered month range starting in 2019")
    end = next_month(last)
    where = f"month >= '{first}-01T00:00:00' AND month < '{end}-01T00:00:00'"
    query = urlencode({"$where": where, "$order": "month ASC,branch_line ASC",
                       "$limit": LIMIT})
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
    print(f"PASS: {manifest['row_count']:,} LIRR OTP rows across "
          f"{manifest['observed_months']} months and "
          f"{manifest['distinct_branch_labels']} branch/system labels")
    print(f"Missing AM/PM peak values: {manifest['missing_peak_values']}")
    if not args.upload:
        print("Preview only; add --upload to save Bronze.")
        return
    if not args.bucket:
        parser.error("Pass --bucket before --upload")
    client = s3_client(args.profile, args.region)
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid4().hex[:8]
    prefix = (f"bronze/mta/reliability/lirr-otp/source_id={SOURCE_ID}/"
              f"period={args.start_month}_to_{args.end_month}/run_id={run_id}")
    put_immutable(client, args.bucket, prefix + "/response.json", body, "application/json")
    manifest["run_id"] = run_id
    manifest_body = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode()
    put_immutable(client, args.bucket, prefix + "/manifest.json", manifest_body,
                  "application/json")
    print(f"PASS: s3://{args.bucket}/{prefix}/manifest.json")


if __name__ == "__main__":
    main()
