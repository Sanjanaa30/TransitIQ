"""Collect two checked MTA hourly summaries for one small date window.

The source does the grouping. This job saves those responses, plus an
independent source total, to S3 Bronze only when --upload is supplied.
"""

import argparse
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import json
import os
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from uuid import uuid4

from src.transitiq.s3_store import put_immutable, s3_client


RELEASES = {2019: "t69i-h2me", **{year: "wujg-7c2s" for year in range(2020, 2025)}}
MODES = {"subway", "staten_island_railway"}
MAX_RESPONSE_BYTES = 12_000_000
SUMMARIES = {
    "complex_hour": {
        "group": "transit_mode,station_complex_id,transit_timestamp",
        "select": ("transit_mode,station_complex_id,transit_timestamp,"
                   "sum(ridership) as entry_estimate,count(*) as source_rows"),
        "limit": 50_000,
    },
    "fare": {
        "group": "transit_mode,station_complex_id,payment_method,fare_class_category",
        "select": ("transit_mode,station_complex_id,payment_method,fare_class_category,"
                   "sum(ridership) as entry_estimate,sum(transfers) as transfer_subset_estimate,"
                   "count(*) as source_rows"),
        "limit": 20_000,
    },
}


def source_id_for(first: date, exclusive_end: date) -> str:
    """A window must stay within one published release and be at most 3 days."""
    if not first < exclusive_end or (exclusive_end - first).days > 3:
        raise ValueError("Choose a window of 1 to 3 days")
    last = exclusive_end - timedelta(days=1)
    if first.year != last.year or first.year < 2019:
        raise ValueError("Keep one window within one calendar year from 2019 onward")
    return RELEASES.get(first.year, "5wq4-mkjj")


def fetch(url: str) -> tuple[bytes, int]:
    """Read a bounded response, retrying brief source connection failures."""
    request = Request(url, headers={"User-Agent": "TransitIQ/1.0 (public-data-project)"})
    for attempt in range(4):
        try:
            with urlopen(request, timeout=120) as response:
                body = response.read(MAX_RESPONSE_BYTES + 1)
                status = response.status
            if status != 200 or len(body) > MAX_RESPONSE_BYTES:
                raise ValueError(f"Source returned status {status} or more than {MAX_RESPONSE_BYTES:,} bytes")
            return body, status
        except HTTPError as error:
            if error.code not in {429, 500, 502, 503, 504} or attempt == 3:
                raise
        except (ConnectionResetError, TimeoutError, URLError, OSError):
            if attempt == 3:
                raise
        wait_seconds = 2 ** (attempt + 1)
        print(f"Source connection interrupted; retrying in {wait_seconds} seconds")
        time.sleep(wait_seconds)
    raise AssertionError("Retry loop ended without a result")


def revision(source_id: str) -> str:
    """Read the publisher's data-update time, not the metadata edit time."""
    body, _ = fetch(f"https://data.ny.gov/api/views/{source_id}.json")
    updated = json.loads(body).get("rowsUpdatedAt")
    if type(updated) is not int:
        raise ValueError("Publisher metadata has no valid rowsUpdatedAt timestamp")
    return datetime.fromtimestamp(updated, timezone.utc).isoformat()


def decimal_value(row: dict, field: str, *, signed: bool = False) -> Decimal:
    """Require a finite value; only transfer adjustments may be negative."""
    try:
        value = Decimal(str(row[field]))
    except (KeyError, TypeError, InvalidOperation) as error:
        raise ValueError(f"Invalid {field} in grouped response") from error
    if not value.is_finite() or (value < 0 and not signed):
        raise ValueError(f"Negative or nonfinite {field} in grouped response")
    return value


def check_summary(raw: object, name: str, first: date, exclusive_end: date) -> tuple[int, int, Decimal]:
    """Check group keys and sum the detailed-row counts and entry estimates."""
    limit = SUMMARIES[name]["limit"]
    if not isinstance(raw, list) or not 0 < len(raw) < limit:
        raise ValueError(f"{name}: empty or possibly truncated grouped response")
    seen = set()
    source_rows = 0
    entries = Decimal(0)
    for row in raw:
        if not isinstance(row, dict) or row.get("transit_mode") not in MODES:
            raise ValueError(f"{name}: invalid mode or JSON row")
        station = row.get("station_complex_id")
        if not isinstance(station, str) or not station:
            raise ValueError(f"{name}: missing station complex ID")
        if name == "complex_hour":
            stamp = row.get("transit_timestamp")
            if not isinstance(stamp, str):
                raise ValueError("complex_hour: missing local hour")
            hour = datetime.fromisoformat(stamp)
            if (not first <= hour.date() < exclusive_end
                    or (hour.minute, hour.second, hour.microsecond) != (0, 0, 0)):
                raise ValueError(f"complex_hour: hour outside window or not rounded: {stamp}")
            key = (row["transit_mode"], station, stamp)
        else:
            payment, fare = row.get("payment_method"), row.get("fare_class_category")
            if not isinstance(payment, str) or not payment or not isinstance(fare, str) or not fare:
                raise ValueError("fare: missing payment method or fare category")
            # The publisher sometimes supplies negative transfer adjustments.
            # Keep their signed value; it is not an entry-count failure.
            decimal_value(row, "transfer_subset_estimate", signed=True)
            key = (row["transit_mode"], station, payment, fare)
        if key in seen:
            raise ValueError(f"{name}: repeated group {key}")
        seen.add(key)
        try:
            count = int(row["source_rows"])
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError(f"{name}: invalid source-row count") from error
        if count < 1:
            raise ValueError(f"{name}: source-row count must be positive")
        source_rows += count
        entries += decimal_value(row, "entry_estimate")
    return len(raw), source_rows, entries


def collect(first: date, exclusive_end: date) -> tuple[list[tuple[str, bytes]], dict]:
    """Fetch both summaries and an independent total under one revision."""
    source_id = source_id_for(first, exclusive_end)
    source_url = f"https://data.ny.gov/resource/{source_id}.json"
    where = (f"transit_timestamp >= '{first}T00:00:00' "
             f"AND transit_timestamp < '{exclusive_end}T00:00:00' "
             "AND transit_mode in ('subway','staten_island_railway')")
    before = revision(source_id)
    files = []
    results = {}
    for name, spec in SUMMARIES.items():
        query = urlencode({"$select": spec["select"], "$where": where,
                           "$group": spec["group"], "$order": spec["group"],
                           "$limit": spec["limit"]})
        url = f"{source_url}?{query}"
        body, status = fetch(url)
        raw = json.loads(body)
        groups, source_rows, entries = check_summary(raw, name, first, exclusive_end)
        filename = f"{name}.json"
        files.append((filename, body))
        results[name] = (source_rows, entries)
        print(f"{name}: {groups:,} groups; {source_rows:,} source rows; {entries:,} entries")
        results[f"{name}_file"] = {"file": filename, "request_url": url, "http_status": status,
                                   "groups": groups, "source_rows": source_rows,
                                   "entry_estimate": str(entries), "bytes": len(body),
                                   "sha256": hashlib.sha256(body).hexdigest()}
        if name == "fare":
            results[f"{name}_file"]["negative_transfer_groups"] = sum(
                decimal_value(row, "transfer_subset_estimate", signed=True) < 0
                for row in raw)

    total_query = urlencode({"$select": "count(*) as source_rows,sum(ridership) as entry_estimate",
                             "$where": where})
    total_url = f"{source_url}?{total_query}"
    total_body, total_status = fetch(total_url)
    total_rows = json.loads(total_body)
    if not isinstance(total_rows, list) or len(total_rows) != 1:
        raise ValueError("Independent source total must contain one row")
    try:
        expected = (int(total_rows[0]["source_rows"]), decimal_value(total_rows[0], "entry_estimate"))
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError("Invalid independent source total") from error
    if expected[0] < 1 or results["complex_hour"] != expected or results["fare"] != expected:
        raise ValueError("The two summaries do not match the independent source total")
    after = revision(source_id)
    if before != after:
        raise ValueError("Publisher revised the source during collection; retry this window")

    files.append(("source_total.json", total_body))
    manifest = {
        "status": "passed", "source_id": source_id, "source_url": source_url,
        "source_rows_updated_at_utc": after,
        "retrieved_at_utc": datetime.now(timezone.utc).isoformat(),
        "start_date": first.isoformat(), "end_exclusive": exclusive_end.isoformat(),
        "modes": sorted(MODES), "source_rows": expected[0],
        "entry_estimate": str(expected[1]),
        "summaries": [results[f"{name}_file"] for name in SUMMARIES],
        "independent_total": {"file": "source_total.json", "request_url": total_url,
                              "http_status": total_status, "bytes": len(total_body),
                              "sha256": hashlib.sha256(total_body).hexdigest()},
    }
    return files, manifest


def publish(client, bucket: str, first: date, exclusive_end: date,
            files: list[tuple[str, bytes]], manifest: dict) -> str:
    """Write checked responses first and their completion manifest last."""
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid4().hex[:8]
    prefix = (f"bronze/mta/hourly-entries-aggregates/source_id={manifest['source_id']}/"
              f"start_date={first}/end_exclusive={exclusive_end}/run_id={run_id}")
    for name, body in files:
        put_immutable(client, bucket, f"{prefix}/{name}", body, "application/json")
    manifest["run_id"] = run_id
    put_immutable(client, bucket, f"{prefix}/manifest.json",
                  (json.dumps(manifest, indent=2) + "\n").encode(), "application/json")
    return f"s3://{bucket}/{prefix}/manifest.json"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start-date", required=True, help="First included New York date")
    parser.add_argument("--end-exclusive", required=True, help="First excluded New York date")
    parser.add_argument("--bucket", default=os.getenv("TRANSITIQ_S3_BUCKET"))
    parser.add_argument("--profile", default=os.getenv("AWS_PROFILE", "transitiq"))
    parser.add_argument("--region", default=os.getenv("AWS_REGION", "us-east-1"))
    parser.add_argument("--upload", action="store_true", help="Save checked summaries to S3")
    args = parser.parse_args()
    first, exclusive_end = date.fromisoformat(args.start_date), date.fromisoformat(args.end_exclusive)
    files, manifest = collect(first, exclusive_end)
    print(f"PASS: {manifest['source_id']} {first} to {exclusive_end} (end exclusive)")
    print(f"Each summary matches {manifest['source_rows']:,} source rows and "
          f"{manifest['entry_estimate']} estimated entries")
    print(f"Combined response bytes: {sum(len(body) for _, body in files):,}")
    if not args.upload:
        print("Preview only. Add --upload to save this checked Bronze window.")
        return
    if not args.bucket:
        parser.error("Set TRANSITIQ_S3_BUCKET or pass --bucket")
    client = s3_client(args.profile, args.region)
    print(f"PASS: {publish(client, args.bucket, first, exclusive_end, files, manifest)}")


if __name__ == "__main__":
    main()
