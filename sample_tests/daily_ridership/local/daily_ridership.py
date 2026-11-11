"""Fetch a small, traceable MTA daily-ridership response into local Bronze."""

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


SOURCE_ID = "sayj-mze2"
SOURCE_URL = f"https://data.ny.gov/resource/{SOURCE_ID}.json"
METADATA_URL = f"https://data.ny.gov/api/views/{SOURCE_ID}.json"
MODES = ("Subway", "SIR", "LIRR", "MNR")
BRONZE_ROOT = Path(__file__).resolve().parents[3] / "data" / "pilots" / "daily_ridership" / "bronze"
PAGE_SIZE = 100
MAX_DAYS = 14
MAX_PAGE_BYTES = 2_000_000


def get_bytes(url: str) -> bytes:
    """Fetch one API response with size, timeout, and retry limits."""
    request = Request(url, headers={"User-Agent": "TransitIQ portfolio ingestion/0.1"})
    for attempt in range(3):
        try:
            with urlopen(request, timeout=20) as response:
                body = response.read(MAX_PAGE_BYTES + 1)
                if len(body) > MAX_PAGE_BYTES:
                    raise ValueError("API response exceeded 2 MB")
                return body
        except HTTPError as exc:
            if exc.code not in (429, 500, 502, 503, 504) or attempt == 2:
                raise RuntimeError(f"MTA API returned HTTP {exc.code}") from exc
        except (URLError, TimeoutError) as exc:
            if attempt == 2:
                raise RuntimeError(f"Could not reach MTA API: {exc}") from exc
        time.sleep(2**attempt)
    raise AssertionError("Retry loop ended unexpectedly")


def parse_date(value: str) -> date:
    """Accept an ISO travel date such as 2020-10-23."""
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError("Dates must use YYYY-MM-DD") from exc


def validate_rows(rows: list[object], allowed_dates: set[str], seen: set[tuple[str, str]]) -> int:
    """Check daily row keys and count missing values separately from zero."""
    missing = 0
    for row in rows:
        if not isinstance(row, dict) or not {"date", "mode"}.issubset(row) or set(row) - {"date", "mode", "count"}:
            raise ValueError("Unexpected daily source fields")
        raw_date, mode = row["date"], row["mode"]
        if not isinstance(raw_date, str) or raw_date != f"{raw_date[:10]}T00:00:00.000" or raw_date[:10] not in allowed_dates:
            raise ValueError(f"Unexpected travel date: {raw_date!r}")
        if mode not in MODES:
            raise ValueError(f"Unexpected mode: {mode!r}")
        key = (mode, raw_date[:10])
        if key in seen:
            raise ValueError(f"Duplicate mode-date: {key}")
        seen.add(key)
        raw_count = row.get("count")
        if raw_count is None or raw_count == "":
            missing += 1
            continue
        try:
            count = Decimal(str(raw_count))
        except InvalidOperation as exc:
            raise ValueError(f"Invalid count for {key}") from exc
        if not count.is_finite() or count < 0:
            raise ValueError(f"Negative or nonfinite count for {key}")
    return missing


def ingest(start: date, end: date) -> Path:
    """Save a small, complete four-service daily extract with its manifest."""
    days = (end - start).days + 1
    if days < 1 or days > MAX_DAYS:
        raise ValueError("Select between 1 and 14 inclusive travel dates")
    allowed_dates = {(start + timedelta(days=offset)).isoformat() for offset in range(days)}
    retrieved_at = datetime.now(timezone.utc)
    run_id = retrieved_at.strftime("%Y%m%dT%H%M%SZ") + "-" + uuid4().hex[:8]
    target = BRONZE_ROOT / f"run_id={run_id}"
    target.parent.mkdir(parents=True, exist_ok=True)

    where = (
        f"date >= '{start.isoformat()}T00:00:00' "
        f"AND date < '{(end + timedelta(days=1)).isoformat()}T00:00:00' "
        "AND mode in ('Subway','SIR','LIRR','MNR')"
    )
    seen: set[tuple[str, str]] = set()
    pages: list[dict[str, object]] = []
    bodies: list[bytes] = []
    missing_counts = 0
    offset = 0
    # Keep the source pages in their original form for the Bronze layer.
    while True:
        query = urlencode({
            "$select": "date,mode,count",
            "$where": where,
            "$order": "date ASC,mode ASC",
            "$limit": PAGE_SIZE,
            "$offset": offset,
        })
        body = get_bytes(f"{SOURCE_URL}?{query}")
        try:
            rows = json.loads(body)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("MTA API returned invalid JSON") from exc
        if not isinstance(rows, list):
            raise ValueError("MTA API did not return a row array")
        missing_counts += validate_rows(rows, allowed_dates, seen)
        if len(seen) > MAX_DAYS * len(MODES):
            raise ValueError("Extract exceeded bounded row limit")
        bodies.append(body)
        pages.append({"page": len(pages) + 1, "http_status": 200, "row_count": len(rows)})
        if len(rows) < PAGE_SIZE:
            break
        offset += PAGE_SIZE

    expected = {(mode, day) for mode in MODES for day in allowed_dates}
    if seen != expected:
        raise ValueError(f"Source rows missing: {sorted(expected - seen)[:5]}")

    try:
        metadata = json.loads(get_bytes(METADATA_URL))
        updated_at = datetime.fromtimestamp(metadata["rowsUpdatedAt"], timezone.utc).isoformat()
    except (KeyError, TypeError, ValueError, OverflowError, json.JSONDecodeError) as exc:
        raise ValueError("Could not read publisher row-update time") from exc

    # The final run folder appears only after all checks and writes succeed.
    work = target.parent / f".partial-{run_id}"
    work.mkdir()
    for number, body in enumerate(bodies, 1):
        filename = "response.json" if len(bodies) == 1 else f"response-page-{number:04d}.json"
        (work / filename).write_bytes(body)
        pages[number - 1].update({
            "file": filename,
            "bytes": len(body),
            "sha256": hashlib.sha256(body).hexdigest(),
        })
    manifest = {
        "source_id": SOURCE_ID,
        "source_url": SOURCE_URL,
        "source_metadata_url": METADATA_URL,
        "source_rows_updated_at_utc": updated_at,
        "retrieved_at_utc": retrieved_at.isoformat(),
        "run_id": run_id,
        "requested_start_date": start.isoformat(),
        "requested_end_date": end.isoformat(),
        "modes": list(MODES),
        "row_count": len(seen),
        "missing_count_rows": missing_counts,
        "pages": pages,
        "measure_note": "Daily estimates; missing count is not zero. Subway grouping includes SIR.",
    }
    (work / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    work.rename(target)
    return target


def main() -> None:
    """Read the date window from PowerShell arguments and report the result."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start-date", default="2020-10-23")
    parser.add_argument("--end-date", default="2020-10-26")
    args = parser.parse_args()
    try:
        target = ingest(parse_date(args.start_date), parse_date(args.end_date))
    except (OSError, ValueError, RuntimeError) as exc:
        parser.exit(1, f"Daily ingestion stopped: {exc}\n")
    print(f"Validated local Bronze extract: {target}")
    print((target / "manifest.json").read_text(encoding="utf-8"))


if __name__ == "__main__":
    main()
