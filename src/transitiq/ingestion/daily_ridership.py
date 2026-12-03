"""Fetch bounded MTA daily-ridership years and save one complete S3 Bronze run."""

import argparse
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import json
import os
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from uuid import uuid4

from src.transitiq.s3_store import put_immutable, s3_client


SOURCE_ID = "sayj-mze2"
SOURCE_URL = f"https://data.ny.gov/resource/{SOURCE_ID}.json"
METADATA_URL = f"https://data.ny.gov/api/views/{SOURCE_ID}.json"
MODES = {"Subway": "subway", "SIR": "sir", "LIRR": "lirr", "MNR": "mnr"}
FIRST_DATE = date(2020, 3, 1)
MAX_BYTES = 1_000_000


def read_url(url: str) -> bytes:
    """Bound every public API response so a changed query cannot grow silently."""
    request = Request(url, headers={"User-Agent": "TransitIQ/1.0 (public-data-project)"})
    with urlopen(request, timeout=90) as response:
        body = response.read(MAX_BYTES + 1)
    if len(body) > MAX_BYTES:
        raise ValueError(f"Source response exceeded {MAX_BYTES:,} bytes")
    return body


def source_revision() -> str:
    """Get the publisher's row-update timestamp for consistency checking."""
    updated = json.loads(read_url(METADATA_URL)).get("rowsUpdatedAt")
    if type(updated) is not int:
        raise ValueError("Source metadata has no valid rowsUpdatedAt timestamp")
    return datetime.fromtimestamp(updated, timezone.utc).isoformat()


def year_windows(first: date, last: date):
    """Split an inclusive date range at each calendar-year boundary."""
    if first < FIRST_DATE or last < first or last >= date.today():
        raise ValueError("Choose past travel dates from 2020-03-01 onward")
    day = first
    while day <= last:
        exclusive_end = min(date(day.year + 1, 1, 1), last + timedelta(days=1))
        yield day, exclusive_end
        day = exclusive_end


def checked_rows(raw: object, first: date, exclusive_end: date) -> list[dict]:
    """Require one row per mode and New York travel date; retain blank counts."""
    expected = {(first + timedelta(days=n), mode)
                for n in range((exclusive_end - first).days) for mode in MODES}
    if not isinstance(raw, list) or len(raw) != len(expected):
        raise ValueError(f"Expected {len(expected)} mode-day rows; found {len(raw) if isinstance(raw, list) else 'invalid JSON'}")
    clean = []
    seen = set()
    for row in raw:
        if not isinstance(row, dict) or not {"date", "mode"} <= row.keys() or set(row) - {"date", "mode", "count"}:
            raise ValueError("A daily source row has missing or unexpected fields")
        stamp, mode = row["date"], row["mode"]
        if not isinstance(stamp, str) or len(stamp) != 23 or stamp[10:] != "T00:00:00.000":
            raise ValueError(f"Invalid New York travel date: {stamp}")
        day = date.fromisoformat(stamp[:10])
        key = (day, mode)
        if key not in expected or key in seen:
            raise ValueError(f"Unexpected or repeated mode-day: {key}")
        count = row.get("count")
        try:
            value = None if count is None or count == "" else Decimal(str(count))
        except (InvalidOperation, TypeError, ValueError) as error:
            raise ValueError(f"Invalid estimate for {key}") from error
        if value is not None and (not value.is_finite() or value < 0
                                  or value.as_tuple().exponent < -18
                                  or (value.adjusted() + 1 if value else 1) > 20):
            raise ValueError(f"Estimate exceeds valid range or precision for {key}")
        clean.append({"travel_date": day, "source_mode": mode,
                      "service_id": MODES[mode], "ridership_estimate": value})
        seen.add(key)
    return sorted(clean, key=lambda row: (row["travel_date"], row["service_id"]))


def collect(first: date, last: date) -> tuple[list[tuple[str, bytes]], dict]:
    """Collect every yearly part under one unchanged source revision."""
    windows = list(year_windows(first, last))
    revision = source_revision()
    pages = []
    bodies = []
    for start, end in windows:
        where = (f"date >= '{start}T00:00:00' AND date < '{end}T00:00:00' "
                 "AND mode in ('Subway','SIR','LIRR','MNR')")
        query = urlencode({"$select": "date,mode,count", "$where": where,
                           "$order": "date ASC,mode ASC", "$limit": 1600})
        url = f"{SOURCE_URL}?{query}"
        body = read_url(url)
        clean = checked_rows(json.loads(body), start, end)
        name = f"response-{start.year}.json"
        bodies.append((name, body))
        pages.append({"file": name, "start_date": start.isoformat(),
                      "end_exclusive": end.isoformat(), "request_url": url,
                      "row_count": len(clean), "bytes": len(body),
                      "sha256": hashlib.sha256(body).hexdigest(),
                      "missing_by_mode": {mode: sum(r["source_mode"] == mode and r["ridership_estimate"] is None
                                                    for r in clean) for mode in MODES}})
        print(f"Checked {start.year}: {len(clean):,} rows")
    if source_revision() != revision:
        raise ValueError("Publisher revised the source during collection; retry")
    manifest = {"status": "passed", "source_id": SOURCE_ID, "source_url": SOURCE_URL,
                "source_rows_updated_at_utc": revision,
                "retrieved_at_utc": datetime.now(timezone.utc).isoformat(),
                "start_date": first.isoformat(), "end_date": last.isoformat(),
                "row_count": sum(p["row_count"] for p in pages), "pages": pages}
    return bodies, manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start-date", default="2020-03-01")
    parser.add_argument("--end-date", default="2026-11-12")
    parser.add_argument("--bucket", default=os.getenv("TRANSITIQ_S3_BUCKET"))
    parser.add_argument("--profile", default=os.getenv("AWS_PROFILE", "transitiq"))
    parser.add_argument("--region", default=os.getenv("AWS_REGION", "us-east-1"))
    parser.add_argument("--upload", action="store_true", help="Save checked pages and manifest to S3")
    args = parser.parse_args()
    first, last = date.fromisoformat(args.start_date), date.fromisoformat(args.end_date)
    bodies, manifest = collect(first, last)
    print(f"PASS: {manifest['row_count']:,} daily rows, {first} through {last}")
    print(f"Publisher revision: {manifest['source_rows_updated_at_utc']}")
    if not args.upload:
        print("Preview only. Add --upload to save this Bronze run.")
        return
    if not args.bucket:
        parser.error("Set TRANSITIQ_S3_BUCKET or pass --bucket")
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid4().hex[:8]
    prefix = (f"bronze/mta/daily-ridership/source_id={SOURCE_ID}/"
              f"period={first}_to_{last}/run_id={run_id}")
    client = s3_client(args.profile, args.region)
    for name, body in bodies:
        put_immutable(client, args.bucket, f"{prefix}/{name}", body, "application/json")
    manifest["run_id"] = run_id
    put_immutable(client, args.bucket, f"{prefix}/manifest.json",
                  (json.dumps(manifest, indent=2) + "\n").encode(), "application/json")
    print(f"PASS: s3://{args.bucket}/{prefix}/manifest.json")


if __name__ == "__main__":
    main()
