"""Save one month of essential LIRR stop loads as compressed S3 Bronze pages."""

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


SOURCE_ID = "hb2b-cimm"
SOURCE_URL = f"https://data.ny.gov/resource/{SOURCE_ID}.json"
METADATA_URL = f"https://data.ny.gov/api/views/{SOURCE_ID}.json"
FIELDS = ("unique_trip", "service_date", "stop_order", "stop_code", "stop_name",
          "total_passengers", "train_occupancy", "train_capacity", "missing_load_data")
PAGE_SIZE = 10000


def source_revision() -> str:
    stamp = json.loads(fetch_with_retry(METADATA_URL)).get("rowsUpdatedAt")
    if type(stamp) is not int:
        raise ValueError("Publisher revision is unavailable")
    return datetime.fromtimestamp(stamp, timezone.utc).isoformat()


def check_page(rows: object, month: str, seen: set[tuple[str, int]]) -> dict:
    """Check one page and classify each stop's published load state."""
    if not isinstance(rows, list) or not rows or len(rows) > PAGE_SIZE:
        raise ValueError("Expected a bounded, nonempty stop page")
    counts = {"reported": 0, "flagged_estimate": 0, "unavailable": 0,
              "inconsistent_flag": 0, "missing_stop_code": 0}
    largest_difference = Decimal(0)
    for row in rows:
        if not isinstance(row, dict) or not {
                "unique_trip", "service_date", "stop_order", "train_capacity",
                "missing_load_data"}.issubset(row):
            raise ValueError("Stop row is missing a required identifier or flag")
        trip = row["unique_trip"]
        day = date.fromisoformat(row["service_date"][:10])
        order = int(row["stop_order"])
        key = (trip, order)
        if day.strftime("%Y-%m") != month or order < 0 or key in seen:
            raise ValueError(f"Repeated or out-of-month trip-stop: {key}")
        seen.add(key)
        try:
            capacity = int(row["train_capacity"])
            flag = int(row["missing_load_data"])
            passengers = (int(row["total_passengers"])
                          if row.get("total_passengers") is not None else None)
            occupancy = (Decimal(row["train_occupancy"])
                         if row.get("train_occupancy") is not None else None)
        except (TypeError, ValueError, InvalidOperation) as error:
            raise ValueError(f"Invalid stop load value: {key}") from error
        if (capacity <= 0 or flag not in (0, 1) or
                (passengers is not None and passengers < 0) or
                (occupancy is not None and (not occupancy.is_finite() or occupancy < 0))):
            raise ValueError(f"Out-of-range stop load value: {key}")
        if (passengers is None) != (occupancy is None):
            raise ValueError(f"Only one of stop load and occupancy is missing: {key}")
        if passengers is None:
            counts["unavailable"] += 1
            counts["inconsistent_flag"] += flag == 0
        elif flag == 1:
            counts["flagged_estimate"] += 1
        else:
            counts["reported"] += 1
        counts["missing_stop_code"] += not bool(row.get("stop_code"))
        if occupancy is not None:
            largest_difference = max(largest_difference,
                                     abs(Decimal(passengers) / capacity - occupancy))
    counts["largest_load_capacity_ratio_difference"] = str(largest_difference)
    return counts


def collect(month: str) -> tuple[list[tuple[str, bytes]], dict]:
    """Fetch selected publisher fields, all pages, with a fixed revision."""
    first = date.fromisoformat(month + "-01")
    if first < date(2024, 1, 1):
        raise ValueError("Stop occupancy history starts in January 2024")
    end = next_month(month)
    where = (f"service_date >= '{month}-01T00:00:00' AND "
             f"service_date < '{end}-01T00:00:00'")
    count_url = f"{SOURCE_URL}?{urlencode({'$select': 'count(*) as rows', '$where': where})}"
    before = source_revision()
    expected = int(json.loads(fetch_with_retry(count_url))[0]["rows"])
    if expected <= 0:
        raise ValueError("No stops returned for the selected month")
    files, pages, seen = [], [], set()
    totals = {name: 0 for name in ("reported", "flagged_estimate", "unavailable",
                                  "inconsistent_flag", "missing_stop_code")}
    largest_difference = Decimal(0)
    for offset in range(0, expected, PAGE_SIZE):
        query = urlencode({"$select": ",".join(FIELDS), "$where": where,
                           "$order": "unique_trip ASC,stop_order ASC,stop_code ASC",
                           "$limit": PAGE_SIZE, "$offset": offset})
        request_url = f"{SOURCE_URL}?{query}"
        body = fetch_with_retry(request_url)
        rows = json.loads(body)
        if len(rows) != min(PAGE_SIZE, expected - offset):
            raise ValueError(f"Unexpected stop page size at offset {offset}")
        observed = check_page(rows, month, seen)
        for name in totals:
            totals[name] += observed[name]
        largest_difference = max(
            largest_difference, Decimal(observed["largest_load_capacity_ratio_difference"]))
        name = f"response-page-{offset // PAGE_SIZE + 1:04d}.json.gz"
        stored = gzip.compress(body, mtime=0)
        files.append((name, stored))
        pages.append({"file": name, "request_url": request_url,
                      "row_count": len(rows), "response_bytes": len(body),
                      "response_sha256": hashlib.sha256(body).hexdigest(),
                      "stored_bytes": len(stored)})
        print(f"Checked {len(seen):,}/{expected:,} stop rows", flush=True)
    after = source_revision()
    final_count = int(json.loads(fetch_with_retry(count_url))[0]["rows"])
    if before != after or len(seen) != expected or final_count != expected:
        raise ValueError("Publisher changed or stop pages are incomplete")
    manifest = {"status": "passed", "source_id": SOURCE_ID,
                "source_url": SOURCE_URL, "source_fields": list(FIELDS),
                "service_month": month, "source_rows_updated_at_utc": after,
                "retrieved_at_utc": datetime.now(timezone.utc).isoformat(),
                "row_count": len(seen), "load_states": totals,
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
    print(f"PASS: {manifest['row_count']:,} LIRR stop rows in {args.month}")
    print(f"Load states: {manifest['load_states']}")
    print(f"Responses: {manifest['raw_response_bytes']:,} raw bytes; "
          f"{manifest['compressed_response_bytes']:,} compressed bytes")
    if not args.upload:
        print("Preview only; add --upload to save Bronze.")
        return
    if not args.bucket:
        parser.error("Pass --bucket before --upload")
    client = s3_client(args.profile, args.region)
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid4().hex[:8]
    prefix = (f"bronze/mta/occupancy/lirr-stop/source_id={SOURCE_ID}/"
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
