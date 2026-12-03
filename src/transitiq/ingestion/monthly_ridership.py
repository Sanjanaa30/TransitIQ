"""Collect one checked range of MTA monthly ridership into S3 Bronze.

Run from the repository root with ``python -m src.transitiq.ingestion.monthly_ridership``.
The optional --upload switch writes the response first and its manifest last.
"""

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


SOURCE_ID = "xfre-bxip"
SOURCE_URL = f"https://data.ny.gov/resource/{SOURCE_ID}.json"
METADATA_URL = f"https://data.ny.gov/api/views/{SOURCE_ID}.json"
SERVICES = {"LIRR": "lirr", "MNR": "mnr", "SIR": "sir", "Subway": "subway"}
MAX_RESPONSE_BYTES = 2_000_000
MAX_ROWS = 1_000


def months_between(start: str, end: str) -> list[str]:
    """List every month in an inclusive, bounded date range."""
    first = date.fromisoformat(f"{start}-01")
    last = date.fromisoformat(f"{end}-01")
    if first.year < 2019 or last < first:
        raise ValueError("Choose a range starting in 2019 or later, with end >= start")
    months = []
    year, month = first.year, first.month
    while (year, month) <= (last.year, last.month):
        months.append(f"{year:04d}-{month:02d}")
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    if len(months) > 240 or len(months) * len(SERVICES) >= MAX_ROWS:
        raise ValueError("Range is too large for one bounded response")
    return months


def checked_rows(rows: object, start: str, end: str) -> list[dict]:
    """Check the source grain and return typed values for later processing."""
    if not isinstance(rows, list):
        raise ValueError("Source response must be a JSON list")
    expected = {(month, agency) for month in months_between(start, end) for agency in SERVICES}
    if len(rows) != len(expected):
        raise ValueError(f"Expected {len(expected)} service-month rows; found {len(rows)}")
    result = []
    seen = set()
    for row in rows:
        if not isinstance(row, dict) or set(row) != {"month", "agency", "ridership"}:
            raise ValueError("A source row has missing or unexpected fields")
        stamp, agency = row["month"], row["agency"]
        if not isinstance(stamp, str) or len(stamp) != 23 or stamp[10:] != "T00:00:00.000":
            raise ValueError(f"Invalid reporting-month label: {stamp}")
        month = date.fromisoformat(stamp[:10])
        key = (month.strftime("%Y-%m"), agency)
        if month.day != 1 or key not in expected or key in seen:
            raise ValueError(f"Unexpected or repeated service-month: {key}")
        try:
            value = Decimal(row["ridership"])
        except (InvalidOperation, TypeError, ValueError) as error:
            raise ValueError(f"Invalid estimate for {key}") from error
        if not value.is_finite() or value < 0:
            raise ValueError(f"Missing or negative estimate for {key}")
        integer_digits = value.adjusted() + 1 if value else 1
        if value.as_tuple().exponent < -18 or integer_digits > 20:
            raise ValueError(f"Estimate exceeds Silver decimal precision for {key}")
        result.append({"month_start": month, "source_agency": agency,
                       "service_id": SERVICES[agency], "ridership_estimate": value})
        seen.add(key)
    return sorted(result, key=lambda row: (row["month_start"], row["service_id"]))


def read_url(url: str, limit: int) -> tuple[bytes, int]:
    """Read no more than the allowed response size."""
    request = Request(url, headers={"User-Agent": "TransitIQ/1.0 (public-data-project)"})
    with urlopen(request, timeout=60) as response:
        body = response.read(limit + 1)
        status = response.status
    if len(body) > limit:
        raise ValueError(f"Response exceeded {limit:,} bytes")
    return body, status


def source_revision() -> str:
    """Read the publisher's update time around the data request."""
    body, _ = read_url(METADATA_URL, MAX_RESPONSE_BYTES)
    updated = json.loads(body).get("rowsUpdatedAt")
    if type(updated) is not int:
        raise ValueError("Source metadata has no rowsUpdatedAt timestamp")
    return datetime.fromtimestamp(updated, timezone.utc).isoformat()


def collect(start: str, end: str) -> tuple[bytes, dict]:
    """Fetch, validate, and describe one complete monthly response."""
    months_between(start, end)
    year, month = map(int, end.split("-"))
    next_month = f"{year + 1}-01" if month == 12 else f"{year}-{month + 1:02d}"
    where = (f"month >= '{start}-01T00:00:00' AND "
             f"month < '{next_month}-01T00:00:00' AND "
             "agency in ('Subway','SIR','LIRR','MNR')")
    query = urlencode({"$select": "month,agency,ridership", "$where": where,
                       "$order": "month ASC,agency ASC", "$limit": MAX_ROWS})
    url = f"{SOURCE_URL}?{query}"
    revision_before = source_revision()
    body, status = read_url(url, MAX_RESPONSE_BYTES)
    retrieved_at = datetime.now(timezone.utc).isoformat()
    rows = json.loads(body)
    clean = checked_rows(rows, start, end)
    revision_after = source_revision()
    if revision_before != revision_after:
        raise ValueError("The publisher changed the source during collection; retry")
    manifest = {
        "status": "passed", "source_id": SOURCE_ID, "source_url": SOURCE_URL,
        "request_url": url, "source_rows_updated_at_utc": revision_after,
        "retrieved_at_utc": retrieved_at, "start_month": start, "end_month": end,
        "row_count": len(clean), "page_count": 1,
        "pages": [{"file": "response-page-0001.json", "http_status": status,
                   "row_count": len(clean), "bytes": len(body),
                   "sha256": hashlib.sha256(body).hexdigest()}],
    }
    return body, manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start-month", required=True, help="First month, YYYY-MM")
    parser.add_argument("--end-month", required=True, help="Last month, YYYY-MM")
    parser.add_argument("--bucket", default=os.getenv("TRANSITIQ_S3_BUCKET"))
    parser.add_argument("--profile", default=os.getenv("AWS_PROFILE", "transitiq"))
    parser.add_argument("--region", default=os.getenv("AWS_REGION", "us-east-1"))
    parser.add_argument("--upload", action="store_true", help="Write the checked run to S3")
    args = parser.parse_args()
    body, manifest = collect(args.start_month, args.end_month)
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid4().hex[:8]
    prefix = (f"bronze/mta/monthly-ridership/source_id={SOURCE_ID}/"
              f"period={args.start_month}_to_{args.end_month}/run_id={run_id}")
    print(f"Checked {manifest['row_count']} rows, {args.start_month} through {args.end_month}")
    print(f"Publisher revision: {manifest['source_rows_updated_at_utc']}")
    if not args.upload:
        print("Preview only. Add --upload to save this checked response and manifest.")
        return
    if not args.bucket:
        parser.error("Set TRANSITIQ_S3_BUCKET or pass --bucket before --upload")
    client = s3_client(args.profile, args.region)
    put_immutable(client, args.bucket, f"{prefix}/response-page-0001.json", body,
                  "application/json")
    manifest["run_id"] = run_id
    manifest_bytes = (json.dumps(manifest, indent=2) + "\n").encode("utf-8")
    put_immutable(client, args.bucket, f"{prefix}/manifest.json", manifest_bytes,
                  "application/json")
    print(f"PASS: s3://{args.bucket}/{prefix}/manifest.json")


if __name__ == "__main__":
    main()
