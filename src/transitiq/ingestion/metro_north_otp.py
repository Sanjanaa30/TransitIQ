"""Save a checked Metro-North line and territory on-time performance snapshot."""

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


SOURCE_ID = "83hw-i6xw"
SOURCE_URL = f"https://data.ny.gov/resource/{SOURCE_ID}.json"
METADATA_URL = f"https://data.ny.gov/api/views/{SOURCE_ID}.json"
TERRITORIES = {"East of Hudson", "West of Hudson"}
LIMIT = 1000


def source_revision() -> str:
    stamp = json.loads(fetch(METADATA_URL)).get("rowsUpdatedAt")
    if type(stamp) is not int:
        raise ValueError("Publisher revision is unavailable")
    return datetime.fromtimestamp(stamp, timezone.utc).isoformat()


def checked_rows(rows: object, first: str, last: str) -> dict:
    """Check month/label uniqueness, rates, and both territory summaries."""
    if not isinstance(rows, list) or not rows or len(rows) >= LIMIT:
        raise ValueError("Expected a nonempty, bounded list of Metro-North rows")
    seen, months, labels, territories = set(), set(), set(), set()
    missing = {field: 0 for field in ("am_peak", "pm_peak", "off_peak")}
    for row in rows:
        if not isinstance(row, dict) or not {"month", "branch_line", "otp"}.issubset(row):
            raise ValueError("Metro-North row is missing a required field")
        month = row["month"][:10]
        if date.fromisoformat(month).day != 1 or not first <= month[:7] <= last:
            raise ValueError(f"Invalid Metro-North month: {month}")
        label = row["branch_line"]
        if not isinstance(label, str) or not label or (month, label) in seen:
            raise ValueError(f"Missing or repeated Metro-North label: {month} {label}")
        seen.add((month, label))
        months.add(month[:7])
        labels.add(label)
        if label in TERRITORIES:
            territories.add((month[:7], label))
        for field in ("otp", "am_peak", "pm_peak", "off_peak"):
            value = row.get(field)
            if value is None and field != "otp":
                missing[field] += 1
                continue
            try:
                fraction = Decimal(value)
            except (InvalidOperation, TypeError) as error:
                raise ValueError(f"Invalid Metro-North {field}: {month} {label}") from error
            if not fraction.is_finite() or not 0 <= fraction <= 1:
                raise ValueError(f"Out-of-range Metro-North {field}: {month} {label}")
    expected_months = set()
    month = first
    while month <= last:
        expected_months.add(month)
        month = next_month(month)
    if (months != expected_months or
            territories != {(month, label) for month in expected_months
                            for label in TERRITORIES}):
        raise ValueError("Missing Metro-North month or East/West territory result")
    return {"row_count": len(rows), "observed_months": len(months),
            "first_observed_month": min(months), "last_observed_month": max(months),
            "distinct_labels": len(labels), "missing_by_field": missing}


def collect(first: str, last: str) -> tuple[bytes, dict]:
    """Download one source snapshot and verify publisher revision and row count."""
    if date.fromisoformat(first + "-01") < date(2020, 1, 1) or first > last:
        raise ValueError("Metro-North OTP starts in January 2020; choose an ordered range")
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
    print(f"PASS: {manifest['row_count']} Metro-North OTP rows across "
          f"{manifest['observed_months']} months and {manifest['distinct_labels']} labels")
    print(f"Missing optional values: {manifest['missing_by_field']}")
    if not args.upload:
        print("Preview only; add --upload to save Bronze.")
        return
    if not args.bucket:
        parser.error("Pass --bucket before --upload")
    client = s3_client(args.profile, args.region)
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid4().hex[:8]
    prefix = (f"bronze/mta/reliability/metro-north-otp/source_id={SOURCE_ID}/"
              f"period={args.start_month}_to_{args.end_month}/run_id={run_id}")
    put_immutable(client, args.bucket, prefix + "/response.json", body, "application/json")
    manifest["run_id"] = run_id
    manifest_body = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode()
    put_immutable(client, args.bucket, prefix + "/manifest.json", manifest_body,
                  "application/json")
    print(f"PASS: s3://{args.bucket}/{prefix}/manifest.json")


if __name__ == "__main__":
    main()
