"""Build checked daily Silver Parquet, quality report, and Gold JSON from Bronze."""

import argparse
from collections import defaultdict
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
import hashlib
from io import BytesIO
import json
import os

from src.transitiq.ingestion.daily_ridership import MODES, SOURCE_ID, checked_rows, year_windows
from src.transitiq.s3_store import put_immutable, read_bytes, s3_client, split_s3_uri


def json_bytes(value: dict) -> bytes:
    """Create stable JSON bytes for checksums and safe retries."""
    return (json.dumps(value, indent=2, sort_keys=True) + "\n").encode()


def read_bronze(client, bucket: str, prefix: str) -> tuple[list[dict], dict]:
    """Accept only a complete manifest whose pages still match their hashes."""
    manifest = json.loads(read_bytes(client, bucket, f"{prefix}/manifest.json"))
    run_id = prefix.rsplit("/", 1)[-1].removeprefix("run_id=")
    if (manifest.get("status") != "passed" or manifest.get("source_id") != SOURCE_ID
            or manifest.get("run_id") != run_id):
        raise ValueError("Bronze run has no matching passed manifest")
    first = date.fromisoformat(manifest["start_date"])
    last = date.fromisoformat(manifest["end_date"])
    windows = list(year_windows(first, last))
    pages = manifest.get("pages", [])
    if len(pages) != len(windows):
        raise ValueError("Bronze manifest omits a yearly part")
    all_rows = []
    for page, (start, end) in zip(pages, windows):
        if (page.get("file") != f"response-{start.year}.json"
                or page.get("start_date") != start.isoformat()
                or page.get("end_exclusive") != end.isoformat()):
            raise ValueError("Bronze page order or date range differs from the manifest")
        body = read_bytes(client, bucket, f"{prefix}/{page['file']}")
        if len(body) != page.get("bytes") or hashlib.sha256(body).hexdigest() != page.get("sha256"):
            raise ValueError(f"Bronze page changed: {page['file']}")
        rows = checked_rows(json.loads(body), start, end)
        missing = {mode: sum(r["source_mode"] == mode and r["ridership_estimate"] is None
                             for r in rows) for mode in MODES}
        if len(rows) != page.get("row_count") or missing != page.get("missing_by_mode"):
            raise ValueError(f"Bronze row count or missing counts changed: {page['file']}")
        for row in rows:
            row["bronze_sha256"] = page["sha256"]
        all_rows.extend(rows)
    if len(all_rows) != manifest.get("row_count"):
        raise ValueError("Bronze total differs from its manifest")
    return all_rows, manifest


def silver_parquet(rows: list[dict], manifest: dict) -> bytes:
    """Store New York travel dates and nullable exact estimates in Parquet."""
    import pyarrow as pa
    import pyarrow.parquet as pq

    schema = pa.schema([
        ("travel_date", pa.date32()), ("source_mode", pa.string()),
        ("service_id", pa.string()), ("ridership_estimate", pa.decimal128(38, 18)),
        ("value_state", pa.string()), ("source_id", pa.string()),
        ("bronze_run_id", pa.string()), ("bronze_sha256", pa.string()),
        ("retrieved_at_utc", pa.string()), ("source_rows_updated_at_utc", pa.string()),
    ])
    records = [
        {**row, "value_state": "missing" if row["ridership_estimate"] is None else "published_estimate",
         "source_id": SOURCE_ID, "bronze_run_id": manifest["run_id"],
         "retrieved_at_utc": manifest["retrieved_at_utc"],
         "source_rows_updated_at_utc": manifest["source_rows_updated_at_utc"]}
        for row in rows
    ]
    buffer = BytesIO()
    pq.write_table(pa.Table.from_pylist(records, schema=schema), buffer, compression="snappy")
    return buffer.getvalue()


def decimal_text(value: Decimal | None) -> str | None:
    return None if value is None else format(value, "f")


def average(total: Decimal, days: int) -> str | None:
    return decimal_text((total / days).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)) if days else None


def gold_documents(rows: list[dict], manifest: dict) -> tuple[dict[str, bytes], dict]:
    """Make one year summary and one day-level JSON file per calendar year."""
    groups = defaultdict(list)
    for row in rows:
        groups[(row["service_id"], row["travel_date"].year)].append(row)
    summaries = []
    for (service, year), days in sorted(groups.items()):
        valid = [r for r in days if r["ridership_estimate"] is not None]
        weekdays = [r for r in days if r["travel_date"].weekday() < 5]
        weekends = [r for r in days if r["travel_date"].weekday() >= 5]
        valid_weekdays = [r for r in weekdays if r["ridership_estimate"] is not None]
        valid_weekends = [r for r in weekends if r["ridership_estimate"] is not None]
        total = sum((r["ridership_estimate"] for r in valid), Decimal(0))
        weekend_total = sum((r["ridership_estimate"] for r in valid_weekends), Decimal(0))
        busiest = min(valid, key=lambda r: (-r["ridership_estimate"], r["travel_date"])) if valid else None
        first, last = min(r["travel_date"] for r in days), max(r["travel_date"] for r in days)
        full_year = first == date(year, 1, 1) and last == date(year, 12, 31)
        missing = len(days) - len(valid)
        summaries.append({
            "service_id": service, "source_mode": days[0]["source_mode"], "year": year,
            "first_date": first.isoformat(), "last_date": last.isoformat(),
            "full_calendar_year": full_year, "expected_days": len(days),
            "valid_days": len(valid), "missing_days": missing,
            "sum_of_valid_daily_estimates": decimal_text(total),
            "average_of_available_days": average(total, len(valid)),
            "complete_period_average": average(total, len(valid)) if missing == 0 else None,
            "busiest_observed_day": busiest["travel_date"].isoformat() if busiest else None,
            "busiest_day_estimate": decimal_text(busiest["ridership_estimate"]) if busiest else None,
            "weekday_valid_days": len(valid_weekdays),
            "weekday_missing_days": len(weekdays) - len(valid_weekdays),
            "weekday_average_available": average(sum((r["ridership_estimate"] for r in valid_weekdays), Decimal(0)), len(valid_weekdays)),
            "weekend_valid_days": len(valid_weekends),
            "weekend_missing_days": len(weekends) - len(valid_weekends),
            "weekend_average_available": average(weekend_total, len(valid_weekends)),
            "weekend_share_pct": (
                decimal_text((weekend_total / total * 100).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
                if missing == 0 and total > 0 else None),
            "coverage_state": "partial_missing_counts" if missing else (
                "complete_calendar_year" if full_year else "partial_calendar_year"),
        })
    summary = {
        "schema_version": 1, "dataset_id": "mta_daily_ridership_full",
        "source_id": SOURCE_ID, "source_url": manifest["source_url"],
        "source_rows_updated_at_utc": manifest["source_rows_updated_at_utc"],
        "retrieved_at_utc": manifest["retrieved_at_utc"],
        "bronze_run_id": manifest["run_id"],
        "coverage": {"first_date": manifest["start_date"], "last_date": manifest["end_date"]},
        "measure": {"unit": "estimated rides", "missing_rule": "Blank count is missing, not zero.",
                    "scope_note": "Subway's published grouping includes SIR; do not add SIR to Subway."},
        "rows": summaries,
    }
    documents = {"summary.json": json_bytes(summary)}
    for year in sorted({r["travel_date"].year for r in rows}):
        daily = [{"date": r["travel_date"].isoformat(), "service_id": r["service_id"],
                  "ridership_estimate": decimal_text(r["ridership_estimate"]),
                  "value_state": "missing" if r["ridership_estimate"] is None else "published_estimate"}
                 for r in rows if r["travel_date"].year == year]
        documents[f"daily_{year}.json"] = json_bytes({
            "schema_version": 1, "dataset_id": "mta_daily_ridership_full", "year": year,
            "rows": daily,
        })
    return documents, summary


def quality_report(rows: list[dict], manifest: dict, summary: dict, parquet: bytes) -> dict:
    """Reconcile Gold groups with source days before allowing publication."""
    for item in summary["rows"]:
        group = [r for r in rows if r["service_id"] == item["service_id"]
                 and r["travel_date"].year == item["year"]]
        valid = [r["ridership_estimate"] for r in group if r["ridership_estimate"] is not None]
        if (len(group) != item["expected_days"] or len(valid) != item["valid_days"]
                or sum(valid, Decimal(0)) != Decimal(item["sum_of_valid_daily_estimates"])):
            raise ValueError(f"Gold year does not match Silver: {item['service_id']} {item['year']}")
    return {
        "status": "passed", "source_id": SOURCE_ID, "bronze_run_id": manifest["run_id"],
        "source_rows_updated_at_utc": manifest["source_rows_updated_at_utc"],
        "silver_sha256": hashlib.sha256(parquet).hexdigest(),
        "row_count": len(rows), "year_summary_count": len(summary["rows"]),
        "coverage": summary["coverage"],
        "by_service": {service: {
            "days": sum(r["service_id"] == service for r in rows),
            "missing_days": sum(r["service_id"] == service and r["ridership_estimate"] is None for r in rows),
            "estimate_total": decimal_text(sum((r["ridership_estimate"] for r in rows
                                                 if r["service_id"] == service and r["ridership_estimate"] is not None), Decimal(0))),
        } for service in MODES.values()},
        "warnings": [f"{r['service_id']} {r['year']}: {r['coverage_state']}"
                     for r in summary["rows"] if r["coverage_state"] != "complete_calendar_year"],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bronze-run", required=True, help="S3 folder ending in run_id=...")
    parser.add_argument("--profile", default=os.getenv("AWS_PROFILE", "transitiq"))
    parser.add_argument("--region", default=os.getenv("AWS_REGION", "us-east-1"))
    parser.add_argument("--publish", action="store_true", help="Write the checked version to S3")
    args = parser.parse_args()
    bucket, prefix = split_s3_uri(args.bronze_run.rstrip("/"))
    if not prefix.rsplit("/", 1)[-1].startswith("run_id="):
        parser.error("--bronze-run must end with run_id=...")
    client = s3_client(args.profile, args.region)
    rows, manifest = read_bronze(client, bucket, prefix)
    parquet = silver_parquet(rows, manifest)
    documents, summary = gold_documents(rows, manifest)
    report = quality_report(rows, manifest, summary, parquet)
    run_id = manifest["run_id"]
    silver_key = f"silver/mta/daily-ridership/version={run_id}/records.parquet"
    quality_key = f"quality/mta/daily-ridership/version={run_id}/report.json"
    gold_prefix = f"gold/daily-ridership/version={run_id}"
    gold_manifest = {
        "status": "passed", "source_id": SOURCE_ID, "bronze_run_id": run_id,
        "silver_path": f"s3://{bucket}/{silver_key}",
        "quality_path": f"s3://{bucket}/{quality_key}",
        "files": {name: hashlib.sha256(body).hexdigest() for name, body in documents.items()},
        "daily_rows": len(rows), "yearly_rows": len(summary["rows"]),
        "coverage": summary["coverage"],
    }
    print(f"PASS: {len(rows):,} checked daily rows; {len(summary['rows'])} mode-year summaries")
    print(f"Missing days: { {service: value['missing_days'] for service, value in report['by_service'].items()} }")
    if not args.publish:
        print("Checked only. Add --publish to save Silver, quality, and Gold.")
        return
    put_immutable(client, bucket, silver_key, parquet, "application/octet-stream")
    put_immutable(client, bucket, quality_key, json_bytes(report), "application/json")
    for name, body in documents.items():
        put_immutable(client, bucket, f"{gold_prefix}/{name}", body, "application/json")
    put_immutable(client, bucket, f"{gold_prefix}/manifest.json", json_bytes(gold_manifest), "application/json")
    print(f"PASS: complete daily version at s3://{bucket}/{gold_prefix}/manifest.json")


if __name__ == "__main__":
    main()
