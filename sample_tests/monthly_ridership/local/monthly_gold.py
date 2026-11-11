"""Build the first dashboard JSON from a Databricks SQL CSV export.

This bounded Phase 12 example covers January-May 2019 only. It checks every
exported value against the corresponding validated Silver record before
replacing the published JSON file.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import tempfile
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
RUN_ID = "20261101T162309Z-410100b3"
PILOT_ROOT = ROOT / "data" / "pilots" / "monthly_ridership"
RUN_FOLDER = PILOT_ROOT / "silver" / f"run_id={RUN_ID}"
DEFAULT_CSV = PILOT_ROOT / "inputs" / "monthly_ridership_gold_input.csv"
DEFAULT_OUTPUT = PILOT_ROOT / "gold" / f"run_id={RUN_ID}" / "monthly_ridership_sample.json"
SOURCE_ID = "xfre-bxip"
MONTHS = tuple(f"2019-{month:02d}" for month in range(1, 6))
SERVICES = {
    "lirr": "LIRR",
    "mnr": "MNR",
    "sir": "SIR",
    "subway": "Subway",
}
CSV_FIELDS = (
    "month",
    "service_id",
    "source_agency",
    "ridership_estimate",
    "value_state",
    "source_id",
    "bronze_run_id",
)


def amount(value: str) -> Decimal:
    """Keep a ridership estimate exact, nonnegative, and finite."""
    try:
        parsed = Decimal(value)
    except (InvalidOperation, TypeError) as exc:
        raise ValueError(f"Invalid ridership estimate: {value!r}") from exc
    if not parsed.is_finite() or parsed < 0:
        raise ValueError(f"Invalid ridership estimate: {value!r}")
    return parsed


def silver_values(folder: Path) -> dict[tuple[str, str], Decimal]:
    """Index checked Silver values by month and service for comparison."""
    values: dict[tuple[str, str], Decimal] = {}
    with (folder / "records.jsonl").open(encoding="utf-8") as source:
        for line in source:
            row = json.loads(line)
            key = (row["month_start"][:7], row["service_id"])
            if key in values:
                raise ValueError(f"Duplicate Silver service-month: {key}")
            values[key] = amount(row["ridership_estimate"])
    return values


def build(csv_path: Path, run_folder: Path) -> dict:
    """Build sample JSON only when the SQL export matches Silver exactly."""
    manifest = json.loads((run_folder / "manifest.json").read_text(encoding="utf-8"))
    if manifest["source_id"] != SOURCE_ID or manifest["bronze_run_id"] != RUN_ID:
        raise ValueError("Silver manifest does not match this sample run")

    expected = silver_values(run_folder)
    actual: dict[tuple[str, str], Decimal] = {}
    points: list[dict[str, str]] = []
    totals: defaultdict[str, Decimal] = defaultdict(Decimal)

    # Each exported SQL row must match one approved Silver service-month.
    with csv_path.open(encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source)
        if tuple(reader.fieldnames or ()) != CSV_FIELDS:
            raise ValueError(f"Unexpected CSV columns: {reader.fieldnames}")
        for row in reader:
            month, service = row["month"], row["service_id"]
            key = (month, service)
            if month not in MONTHS or service not in SERVICES:
                raise ValueError(f"Unexpected service-month: {key}")
            if key in actual:
                raise ValueError(f"Duplicate CSV service-month: {key}")
            if row["source_agency"] != SERVICES[service]:
                raise ValueError(f"Wrong agency for {service}: {row['source_agency']}")
            if row["value_state"] != "published_estimate":
                raise ValueError(f"Wrong value state for {key}")
            if row["source_id"] != SOURCE_ID or row["bronze_run_id"] != RUN_ID:
                raise ValueError(f"Wrong source or run for {key}")
            value = amount(row["ridership_estimate"])
            actual[key] = value
            totals[service] += value
            points.append(
                {
                    "month": month,
                    "service_id": service,
                    "ridership_estimate": format(value, "f"),
                }
            )

    if actual != expected:
        missing = sorted(expected.keys() - actual.keys())
        extra = sorted(actual.keys() - expected.keys())
        changed = sorted(key for key in actual.keys() & expected.keys() if actual[key] != expected[key])
        raise ValueError(f"CSV does not match Silver; missing={missing}, extra={extra}, changed={changed}")
    if len(actual) != len(MONTHS) * len(SERVICES) or manifest["row_count"] != len(actual):
        raise ValueError("Expected five months for each of four services")

    points.sort(key=lambda row: (row["month"], row["service_id"]))
    return {
        "metric": "monthly_ridership_estimate",
        "sample": True,
        "unit": "estimated riders",
        "period_start": MONTHS[0],
        "period_end": MONTHS[-1],
        "source": {
            "name": "MTA Monthly Ridership / Traffic",
            "id": SOURCE_ID,
            "url": manifest["source_url"],
            "source_rows_updated_at_utc": manifest["source_rows_updated_at_utc"],
            "retrieved_at_utc": manifest["retrieved_at_utc"],
            "bronze_run_id": RUN_ID,
        },
        "notes": [
            "Published monthly estimates; values are not unique passenger counts.",
            "The published Subway grouping includes SIR; do not add the separate SIR values to Subway.",
            "This sample covers January-May 2019 only, so it cannot support year-over-year comparisons.",
        ],
        "row_count": len(points),
        "service_totals": [
            {"service_id": service, "ridership_estimate": format(totals[service], "f")}
            for service in sorted(SERVICES)
        ],
        "monthly_values": points,
    }


def write_atomically(path: Path, payload: dict) -> None:
    """Replace the output only after a complete JSON file has been written."""
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as target:
            json.dump(payload, target, indent=2, ensure_ascii=False)
            target.write("\n")
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def main() -> None:
    """Turn the manually exported SQL sample into checked Gold JSON."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv", type=Path, default=DEFAULT_CSV)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    payload = build(args.csv, RUN_FOLDER)
    write_atomically(args.output, payload)
    print(f"Validated {payload['row_count']} SQL-export rows against Silver")
    print(f"Wrote Gold sample: {args.output}")
    for row in payload["service_totals"]:
        print(f"{row['service_id']}: {row['ridership_estimate']}")


if __name__ == "__main__":
    main()
