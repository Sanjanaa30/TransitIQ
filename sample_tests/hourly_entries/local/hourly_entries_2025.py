"""Fetch a bounded 2025 hourly-entry sample for three measured complexes."""

from __future__ import annotations

import argparse
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import json
from pathlib import Path
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from uuid import uuid4


SOURCE_ID = "5wq4-mkjj"
SOURCE_URL = f"https://data.ny.gov/resource/{SOURCE_ID}.json"
METADATA_URL = f"https://data.ny.gov/api/views/{SOURCE_ID}.json"
ROOT = Path(__file__).resolve().parents[3]
BRONZE_ROOT = ROOT / "data" / "pilots" / "hourly_entries" / "bronze"
PILOT_DATE = date(2025, 4, 1)
COMPLEXES = {("subway", "612"), ("staten_island_railway", "501"), ("staten_island_railway", "502")}
FIELDS = (
    "transit_timestamp", "transit_mode", "station_complex_id", "station_complex",
    "payment_method", "fare_class_category", "ridership", "transfers",
)
PAGE_SIZE = 250
MAX_ROWS = 2000
MAX_RESPONSE_BYTES = 2_000_000


def get_bytes(url: str) -> bytes:
    """Fetch one small API response and retry temporary errors."""
    request = Request(url, headers={"User-Agent": "TransitIQ portfolio ingestion/0.1"})
    for attempt in range(3):
        try:
            with urlopen(request, timeout=25) as response:
                body = response.read(MAX_RESPONSE_BYTES + 1)
                if len(body) > MAX_RESPONSE_BYTES:
                    raise ValueError("Source response exceeded the 2 MB page limit")
                return body
        except HTTPError as exc:
            if exc.code not in (429, 500, 502, 503, 504) or attempt == 2:
                raise RuntimeError(f"MTA API returned HTTP {exc.code}") from exc
        except (URLError, TimeoutError) as exc:
            if attempt == 2:
                raise RuntimeError(f"Could not reach MTA API: {exc}") from exc
        time.sleep(2**attempt)
    raise AssertionError("Retry loop ended unexpectedly")


def source_update_time() -> str:
    """Get the publisher's update time to detect changes during paging."""
    try:
        metadata = json.loads(get_bytes(METADATA_URL))
        stamp = metadata["rowsUpdatedAt"]
        if not isinstance(stamp, int) or isinstance(stamp, bool):
            raise ValueError("Invalid source update timestamp")
        return datetime.fromtimestamp(stamp, timezone.utc).isoformat()
    except (KeyError, TypeError, OverflowError, json.JSONDecodeError) as exc:
        raise ValueError("Could not read publisher row-update time") from exc


def pilot_filter() -> str:
    """Limit the query to one date and three already inspected complexes."""
    next_day = PILOT_DATE + timedelta(days=1)
    return (
        f"transit_timestamp >= '{PILOT_DATE.isoformat()}T00:00:00' "
        f"AND transit_timestamp < '{next_day.isoformat()}T00:00:00' "
        "AND ((transit_mode = 'subway' AND station_complex_id = '612') "
        "OR (transit_mode = 'staten_island_railway' AND station_complex_id in ('501','502')))"
    )


def source_count(where: str) -> int:
    """Ask the source for the expected row count before downloading pages."""
    query = urlencode({"$select": "count(*) as source_rows", "$where": where})
    try:
        result = json.loads(get_bytes(f"{SOURCE_URL}?{query}"))
        count = int(result[0]["source_rows"])
    except (IndexError, KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise ValueError("Could not read source-side pilot row count") from exc
    if count < 3 or count > MAX_ROWS:
        raise ValueError(f"Source pilot has {count} rows; expected between 3 and {MAX_ROWS}")
    return count


def validate_rows(rows: list[object], seen: set[tuple[str, ...]], found: set[tuple[str, str]]) -> None:
    """Check one fare-category row per hour, mode, complex, and payment type."""
    for row in rows:
        if not isinstance(row, dict) or set(row) != set(FIELDS):
            raise ValueError("Hourly row has missing or unexpected fields")
        timestamp = row["transit_timestamp"]
        mode = row["transit_mode"]
        complex_id = row["station_complex_id"]
        if not isinstance(timestamp, str) or not timestamp.startswith("2025-04-01T"):
            raise ValueError(f"Unexpected local hour: {timestamp!r}")
        try:
            parsed = datetime.strptime(timestamp, "%Y-%m-%dT%H:%M:%S.%f")
        except ValueError as exc:
            raise ValueError(f"Invalid local hour: {timestamp!r}") from exc
        if parsed.minute or parsed.second or parsed.microsecond:
            raise ValueError(f"Timestamp is not an hour boundary: {timestamp!r}")
        pair = (mode, complex_id)
        if pair not in COMPLEXES:
            raise ValueError(f"Unexpected mode/complex: {pair}")
        found.add(pair)
        for field in ("station_complex", "payment_method", "fare_class_category"):
            if not isinstance(row[field], str) or not row[field].strip():
                raise ValueError(f"Missing {field} for {pair}")
        key = (
            timestamp, mode, complex_id,
            row["payment_method"], row["fare_class_category"],
        )
        if key in seen:
            raise ValueError(f"Duplicate hourly source grain: {key}")
        seen.add(key)
        for field in ("ridership", "transfers"):
            try:
                value = Decimal(str(row[field]))
            except InvalidOperation as exc:
                raise ValueError(f"Nonnumeric {field} at {key}") from exc
            if not value.is_finite() or value < 0:
                raise ValueError(f"Negative or nonfinite {field} at {key}")


def ingest() -> Path:
    """Page through the fixed sample and keep original responses in Bronze."""
    before = source_update_time()
    where = pilot_filter()
    expected_rows = source_count(where)
    retrieved = datetime.now(timezone.utc)
    run_id = retrieved.strftime("%Y%m%dT%H%M%SZ") + "-" + uuid4().hex[:8]
    target = BRONZE_ROOT / f"run_id={run_id}"
    target.parent.mkdir(parents=True, exist_ok=True)
    bodies: list[bytes] = []
    pages: list[dict[str, object]] = []
    seen: set[tuple[str, ...]] = set()
    found: set[tuple[str, str]] = set()
    offset = 0
    # The count and source update times guard against a changing paged extract.
    while offset < expected_rows:
        query = urlencode({
            "$select": ",".join(FIELDS),
            "$where": where,
            "$order": "transit_timestamp ASC,transit_mode ASC,station_complex_id ASC,payment_method ASC,fare_class_category ASC",
            "$limit": PAGE_SIZE,
            "$offset": offset,
        })
        body = get_bytes(f"{SOURCE_URL}?{query}")
        try:
            rows = json.loads(body)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("MTA API returned invalid hourly JSON") from exc
        if not isinstance(rows, list) or not rows:
            raise ValueError("Source ended before its counted pilot rows")
        validate_rows(rows, seen, found)
        if len(seen) > MAX_ROWS:
            raise ValueError("Pilot exceeded its 2,000-row safety limit")
        bodies.append(body)
        pages.append({"page": len(pages) + 1, "http_status": 200, "row_count": len(rows)})
        offset += len(rows)
        if len(rows) < PAGE_SIZE:
            break
    after = source_update_time()
    if after != before:
        raise ValueError("Publisher updated rows during extraction; retry the pilot")
    if len(seen) != expected_rows or found != COMPLEXES:
        raise ValueError(f"Source coverage differs: {len(seen)} of {expected_rows} rows, {sorted(found)} complexes")

    # Write into a partial folder, then expose the complete run atomically.
    work = target.parent / f".partial-{run_id}"
    work.mkdir()
    for number, body in enumerate(bodies, 1):
        name = "response.json" if len(bodies) == 1 else f"response-page-{number:04d}.json"
        (work / name).write_bytes(body)
        pages[number - 1].update({
            "file": name,
            "bytes": len(body),
            "sha256": hashlib.sha256(body).hexdigest(),
        })
    manifest = {
        "source_id": SOURCE_ID,
        "source_url": SOURCE_URL,
        "source_metadata_url": METADATA_URL,
        "source_rows_updated_at_utc": after,
        "retrieved_at_utc": retrieved.isoformat(),
        "run_id": run_id,
        "pilot_date": PILOT_DATE.isoformat(),
        "selected_complexes": [
            {"transit_mode": mode, "station_complex_id": complex_id}
            for mode, complex_id in sorted(COMPLEXES)
        ],
        "row_count": len(seen),
        "pages": pages,
        "measure_note": "Estimated entries at measured complexes by local hour and fare category; row count is not ridership.",
    }
    (work / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    work.rename(target)
    return target


def main() -> None:
    """Run this fixed one-day, three-complex demonstration."""
    parser = argparse.ArgumentParser(description=__doc__)
    try:
        target = ingest()
    except (OSError, ValueError, RuntimeError) as exc:
        parser.exit(1, f"Hourly ingestion stopped: {exc}\n")
    print(f"Validated local Bronze extract: {target}")
    print((target / "manifest.json").read_text(encoding="utf-8"))


if __name__ == "__main__":
    main()
