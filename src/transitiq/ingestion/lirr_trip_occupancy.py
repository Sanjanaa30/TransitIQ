"""Save one month of LIRR trip occupancy, including trips with missing loads."""

import argparse
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
import gzip
import hashlib
import json
import os
from urllib.parse import urlencode
from uuid import uuid4

from src.transitiq.ingestion.public_http import fetch_with_retry
from src.transitiq.ingestion.subway_otp import next_month
from src.transitiq.s3_store import put_immutable, s3_client


SOURCE_ID = "73th-g5ad"
SOURCE_URL = f"https://data.ny.gov/resource/{SOURCE_ID}.json"
METADATA_URL = f"https://data.ny.gov/api/views/{SOURCE_ID}.json"
PAGE_SIZE = 2000


def source_revision() -> str:
    stamp = json.loads(fetch_with_retry(METADATA_URL)).get("rowsUpdatedAt")
    if type(stamp) is not int:
        raise ValueError("Publisher revision is unavailable")
    return datetime.fromtimestamp(stamp, timezone.utc).isoformat()


def check_page(rows: object, month: str, seen: set[str]) -> tuple[int, int, Decimal]:
    """Keep unmeasured trips and report source count-to-rate differences."""
    if not isinstance(rows, list) or not rows or len(rows) > PAGE_SIZE:
        raise ValueError("Expected a bounded, nonempty trip page")
    missing_load = missing_branch = 0
    largest_difference = Decimal(0)
    for row in rows:
        if not isinstance(row, dict) or not {"unique_trip", "service_date", "train_capacity"}.issubset(row):
            raise ValueError("Trip row is missing its ID, service date, or capacity")
        trip_id = row["unique_trip"]
        service_date = date.fromisoformat(row["service_date"][:10])
        if trip_id in seen or service_date.strftime("%Y-%m") != month:
            raise ValueError(f"Repeated or out-of-month trip: {trip_id}")
        seen.add(trip_id)
        try:
            capacity = int(row["train_capacity"])
            passengers = (Decimal(row["max_passengers"])
                          if row.get("max_passengers") is not None else None)
            occupancy = (Decimal(row["max_occupancy"])
                         if row.get("max_occupancy") is not None else None)
        except (TypeError, ValueError, InvalidOperation) as error:
            raise ValueError(f"Invalid trip occupancy value: {trip_id}") from error
        if capacity <= 0 or (passengers is not None and
                             (not passengers.is_finite() or passengers < 0)) or (
                occupancy is not None and (not occupancy.is_finite() or occupancy < 0)):
            raise ValueError(f"Out-of-range trip occupancy value: {trip_id}")
        if (passengers is None) != (occupancy is None):
            raise ValueError(f"Only one of load and occupancy is missing: {trip_id}")
        if occupancy is None:
            missing_load += 1
        else:
            largest_difference = max(largest_difference,
                                     abs(passengers / capacity - occupancy))
        missing_branch += not bool(row.get("branch_name"))
    return missing_load, missing_branch, largest_difference


def collect(month: str) -> tuple[list[tuple[str, bytes]], dict]:
    """Fetch all pages for a month and compare their total with the API count."""
    first = date.fromisoformat(month + "-01")
    if first < date(2022, 7, 1):
        raise ValueError("Trip occupancy history starts in July 2022")
    end = next_month(month)
    where = (f"service_date >= '{month}-01T00:00:00' AND "
             f"service_date < '{end}-01T00:00:00'")
    count_url = f"{SOURCE_URL}?{urlencode({'$select': 'count(*) as rows', '$where': where})}"
    before = source_revision()
    expected_count = int(json.loads(fetch_with_retry(count_url))[0]["rows"])
    if expected_count <= 0:
        raise ValueError("No trips returned for the selected month")
    files, pages, seen = [], [], set()
    missing_load = missing_branch = 0
    largest_difference = Decimal(0)
    for offset in range(0, expected_count, PAGE_SIZE):
        query = urlencode({"$where": where, "$order": "unique_trip ASC",
                           "$limit": PAGE_SIZE, "$offset": offset})
        request_url = f"{SOURCE_URL}?{query}"
        body = fetch_with_retry(request_url)
        rows = json.loads(body)
        if len(rows) != min(PAGE_SIZE, expected_count - offset):
            raise ValueError(f"Unexpected trip page size at offset {offset}")
        missing, branch_missing, difference = check_page(rows, month, seen)
        missing_load += missing
        missing_branch += branch_missing
        largest_difference = max(largest_difference, difference)
        name = f"response-page-{offset // PAGE_SIZE + 1:04d}.json.gz"
        files.append((name, gzip.compress(body, mtime=0)))
        pages.append({"file": name, "request_url": request_url,
                      "row_count": len(rows), "response_bytes": len(body),
                      "response_sha256": hashlib.sha256(body).hexdigest(),
                      "stored_bytes": len(files[-1][1])})
    after = source_revision()
    final_count = int(json.loads(fetch_with_retry(count_url))[0]["rows"])
    if before != after or len(seen) != expected_count or final_count != expected_count:
        raise ValueError("Publisher changed or trip pages are incomplete")
    manifest = {"status": "passed", "source_id": SOURCE_ID, "source_url": SOURCE_URL,
                "service_month": month, "source_rows_updated_at_utc": after,
                "retrieved_at_utc": datetime.now(timezone.utc).isoformat(),
                "row_count": len(seen), "missing_max_load_rows": missing_load,
                "missing_branch_name_rows": missing_branch,
                "largest_load_capacity_ratio_difference": str(largest_difference),
                "raw_response_bytes": sum(page["response_bytes"] for page in pages),
                "compressed_response_bytes": sum(page["stored_bytes"] for page in pages),
                "pages": pages}
    return files, manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--month", required=True)
    parser.add_argument("--bucket", default=os.getenv("TRANSITIQ_S3_BUCKET"))
    parser.add_argument("--profile", default=os.getenv("AWS_PROFILE", "transitiq"))
    parser.add_argument("--region", default=os.getenv("AWS_REGION", "us-east-1"))
    parser.add_argument("--upload", action="store_true")
    args = parser.parse_args()
    files, manifest = collect(args.month)
    print(f"PASS: {manifest['row_count']:,} LIRR trips in {args.month}; "
          f"{manifest['missing_max_load_rows']:,} without measured maximum load")
    print(f"Responses: {manifest['raw_response_bytes']:,} raw bytes; "
          f"{manifest['compressed_response_bytes']:,} compressed bytes")
    if not args.upload:
        print("Preview only; add --upload to save Bronze.")
        return
    if not args.bucket:
        parser.error("Pass --bucket before --upload")
    client = s3_client(args.profile, args.region)
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid4().hex[:8]
    prefix = (f"bronze/mta/occupancy/lirr-trip/source_id={SOURCE_ID}/"
              f"month={args.month}/run_id={run_id}")
    for name, body in files:
        put_immutable(client, args.bucket, f"{prefix}/{name}", body, "application/gzip")
    manifest["run_id"] = run_id
    put_immutable(client, args.bucket, f"{prefix}/manifest.json",
                  (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode(),
                  "application/json")
    print(f"PASS: s3://{args.bucket}/{prefix}/manifest.json")


if __name__ == "__main__":
    main()
