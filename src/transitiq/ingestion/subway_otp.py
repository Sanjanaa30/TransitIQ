"""Check and save published Subway terminal on-time performance to S3 Bronze."""

import argparse
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import json
import os
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from uuid import uuid4

from src.transitiq.s3_store import put_immutable, s3_client


SOURCE_ID = "f6rf-2a3t"
SOURCE_URL = f"https://data.ny.gov/resource/{SOURCE_ID}.json"
METADATA_URL = f"https://data.ny.gov/api/views/{SOURCE_ID}.json"
FIELDS = ("month", "division", "line", "day_type", "num_on_time_trips",
          "num_sched_trips", "terminal_on_time_performance")
MAX_BYTES = 4_000_000
MAX_ROWS = 10_000


def fetch(url: str) -> bytes:
    """Bound each public API response so a changed query cannot grow unchecked."""
    request = Request(url, headers={"User-Agent": "TransitIQ/1.0 (public-data-project)"})
    with urlopen(request, timeout=90) as response:
        body = response.read(MAX_BYTES + 1)
        if response.status != 200 or len(body) > MAX_BYTES:
            raise ValueError("Source response failed or exceeded the size limit")
    return body


def revision() -> str:
    """Record the publisher revision before and after collecting rows."""
    updated = json.loads(fetch(METADATA_URL)).get("rowsUpdatedAt")
    if type(updated) is not int:
        raise ValueError("Publisher metadata has no rowsUpdatedAt value")
    return datetime.fromtimestamp(updated, timezone.utc).isoformat()


def next_month(month: str) -> str:
    year, number = map(int, month.split("-"))
    date(year, number, 1)  # Reject an invalid month before building the URL.
    return f"{year + (number == 12):04d}-{number % 12 + 1:02d}"


def checked_rows(rows: object, first: str, last: str) -> dict:
    """Check source grain and values, then describe observed coverage."""
    if not isinstance(rows, list) or not rows or len(rows) >= MAX_ROWS:
        raise ValueError("Expected a nonempty, bounded list of source rows")
    seen, months, lines = set(), set(), set()
    for row in rows:
        if not isinstance(row, dict) or not set(FIELDS).issubset(row):
            raise ValueError("A source row is missing a required field")
        month = row["month"]
        if not isinstance(month, str) or len(month) < 10 or month[7:10] != "-01":
            raise ValueError(f"Invalid source month: {month}")
        date.fromisoformat(month[:10])
        label = month[:7]
        if not first <= label <= last:
            raise ValueError(f"Source month is outside the requested period: {month}")
        division, line, day_type = row["division"], row["line"], str(row["day_type"])
        if not division or not line or day_type not in {"1", "2"}:
            raise ValueError("Invalid division, line, or weekday/weekend code")
        key = (month[:10], division, line, day_type)
        if key in seen:
            raise ValueError(f"Repeated source key: {key}")
        seen.add(key)
        try:
            on_time = int(row["num_on_time_trips"])
            scheduled = int(row["num_sched_trips"])
            rate = Decimal(str(row["terminal_on_time_performance"]))
        except (TypeError, ValueError, InvalidOperation) as error:
            raise ValueError(f"Invalid performance values for {key}") from error
        if on_time < 0 or scheduled < on_time or not rate.is_finite() or not 0 <= rate <= 1:
            raise ValueError(f"Out-of-range performance values for {key}")
        months.add(label)
        lines.add(line)
    return {"row_count": len(rows), "observed_months": len(months),
            "first_observed_month": min(months), "last_observed_month": max(months),
            "distinct_lines": len(lines)}


def collect(first: str, last: str) -> tuple[bytes, dict]:
    """Read one source snapshot and confirm the API did not truncate it."""
    if date.fromisoformat(first + "-01") < date(2019, 1, 1) or first > last:
        raise ValueError("Choose an ordered month range starting in 2019")
    end = next_month(last)
    where = (f"month >= '{first}-01T00:00:00' AND "
             f"month < '{end}-01T00:00:00'")
    query = urlencode({"$select": ",".join(FIELDS), "$where": where,
                       "$order": "month ASC,division ASC,line ASC,day_type ASC",
                       "$limit": MAX_ROWS})
    count_query = urlencode({"$select": "count(*) as rows", "$where": where})
    request_url = f"{SOURCE_URL}?{query}"
    before = revision()
    body = fetch(request_url)
    rows = json.loads(body)
    report = checked_rows(rows, first, last)
    total = json.loads(fetch(f"{SOURCE_URL}?{count_query}"))
    after = revision()
    if before != after or len(total) != 1 or int(total[0]["rows"]) != report["row_count"]:
        raise ValueError("Publisher revision changed or the response was incomplete")
    manifest = {"status": "passed", "source_id": SOURCE_ID, "source_url": SOURCE_URL,
                "request_url": request_url, "requested_start_month": first,
                "requested_end_month": last, "source_rows_updated_at_utc": after,
                "retrieved_at_utc": datetime.now(timezone.utc).isoformat(),
                "response_file": "response.json", "response_bytes": len(body),
                "response_sha256": hashlib.sha256(body).hexdigest(), **report}
    return body, manifest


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
    print(f"Checked {manifest['row_count']:,} Subway OTP rows across "
          f"{manifest['observed_months']} months and {manifest['distinct_lines']} lines")
    print(f"Coverage: {manifest['first_observed_month']} to {manifest['last_observed_month']}")
    print(f"Publisher revision: {manifest['source_rows_updated_at_utc']}")
    if not args.upload:
        print("Preview only: no data was written. Add --upload to save Bronze.")
        return
    if not args.bucket:
        parser.error("Pass --bucket before --upload")
    client = s3_client(args.profile, args.region)
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid4().hex[:8]
    prefix = (f"bronze/mta/reliability/subway-terminal-otp/source_id={SOURCE_ID}/"
              f"period={args.start_month}_to_{args.end_month}/run_id={run_id}")
    put_immutable(client, args.bucket, prefix + "/response.json", body, "application/json")
    manifest["run_id"] = run_id
    manifest_body = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode()
    put_immutable(client, args.bucket, prefix + "/manifest.json", manifest_body,
                  "application/json")
    print(f"PASS: s3://{args.bucket}/{prefix}/manifest.json")


if __name__ == "__main__":
    main()
