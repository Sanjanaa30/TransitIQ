"""Save a checked Metro-North service reliability snapshot to S3 Bronze."""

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


SOURCE_ID = "sguy-yhj4"
SOURCE_URL = f"https://data.ny.gov/resource/{SOURCE_ID}.json"
METADATA_URL = f"https://data.ny.gov/api/views/{SOURCE_ID}.json"
TERRITORIES = {"East", "West"}
COUNTS = ("majorincidents", "nooftrainsover15minslate", "noofshorttrains")
LIMIT = 500


def source_revision() -> str:
    stamp = json.loads(fetch(METADATA_URL)).get("rowsUpdatedAt")
    if type(stamp) is not int:
        raise ValueError("Publisher revision is unavailable")
    return datetime.fromtimestamp(stamp, timezone.utc).isoformat()


def checked_rows(rows: object, first: str, last: str) -> dict:
    """Check unique month/territory rows and retain optional delay fields."""
    if not isinstance(rows, list) or not rows or len(rows) >= LIMIT:
        raise ValueError("Expected a nonempty, bounded reliability response")
    seen, months = set(), set()
    missing_short_delay = 0
    for row in rows:
        if (not isinstance(row, dict)
                or not {"month", "service_territory", "avgdelayperlatetrain", *COUNTS}
                .issubset(row)):
            raise ValueError("Reliability row is missing a required field")
        month = row["month"][:10]
        if date.fromisoformat(month).day != 1 or not first <= month[:7] <= last:
            raise ValueError(f"Invalid reliability month: {month}")
        territory = row["service_territory"]
        key = (month[:7], territory)
        if territory not in TERRITORIES or key in seen:
            raise ValueError(f"Unknown or repeated reliability territory: {key}")
        seen.add(key)
        months.add(month[:7])
        try:
            counts = [int(row[field]) for field in COUNTS]
            average = Decimal(row["avgdelayperlatetrain"])
            short_raw = row.get("_4mto6mtraindelays")
            short = Decimal(short_raw) if short_raw is not None else None
        except (TypeError, ValueError, InvalidOperation) as error:
            raise ValueError(f"Invalid reliability value: {key}") from error
        if (any(value < 0 for value in counts) or not average.is_finite()
                or average < 0 or (short is not None and
                                   (not short.is_finite() or not 0 <= short <= 1))):
            raise ValueError(f"Out-of-range reliability value: {key}")
        missing_short_delay += short is None
    expected_months = set()
    month = first
    while month <= last:
        expected_months.add(month)
        month = next_month(month)
    if seen != {(month, territory) for month in expected_months
                for territory in TERRITORIES}:
        raise ValueError("A requested month is missing an East or West row")
    return {"row_count": len(rows), "observed_months": len(months),
            "first_observed_month": min(months), "last_observed_month": max(months),
            "missing_4_to_6_min_delay_values": missing_short_delay}


def collect(first: str, last: str) -> tuple[bytes, dict]:
    """Fetch the requested history and confirm revision and API row count."""
    if date.fromisoformat(first + "-01") < date(2020, 1, 1) or first > last:
        raise ValueError("Choose an ordered range starting in January 2020")
    end = next_month(last)
    where = f"month >= '{first}-01T00:00:00' AND month < '{end}-01T00:00:00'"
    query = urlencode({"$where": where, "$order": "month ASC,service_territory ASC",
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
    print(f"PASS: {manifest['row_count']} Metro-North reliability rows across "
          f"{manifest['observed_months']} months and two territories")
    print(f"Missing 4-to-6-minute delay values: "
          f"{manifest['missing_4_to_6_min_delay_values']}")
    if not args.upload:
        print("Preview only; add --upload to save Bronze.")
        return
    if not args.bucket:
        parser.error("Pass --bucket before --upload")
    client = s3_client(args.profile, args.region)
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid4().hex[:8]
    prefix = (f"bronze/mta/reliability/metro-north-service/source_id={SOURCE_ID}/"
              f"period={args.start_month}_to_{args.end_month}/run_id={run_id}")
    put_immutable(client, args.bucket, prefix + "/response.json", body, "application/json")
    manifest["run_id"] = run_id
    manifest_body = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode()
    put_immutable(client, args.bucket, prefix + "/manifest.json", manifest_body,
                  "application/json")
    print(f"PASS: s3://{args.bucket}/{prefix}/manifest.json")


if __name__ == "__main__":
    main()
