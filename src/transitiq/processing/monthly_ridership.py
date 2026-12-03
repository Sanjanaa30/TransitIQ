"""Build checked monthly Silver Parquet and Gold JSON from one S3 Bronze run.

Run from the repository root with ``python -m src.transitiq.processing.monthly_ridership``.
No objects are written unless --publish is supplied.
"""

import argparse
from collections import defaultdict
from decimal import Decimal
import hashlib
from io import BytesIO
import json
import os

from src.transitiq.ingestion.monthly_ridership import SOURCE_ID, checked_rows
from src.transitiq.s3_store import put_immutable, read_bytes, s3_client, split_s3_uri


def json_bytes(value: dict) -> bytes:
    """Make stable JSON bytes for checksums and safe retries."""
    return (json.dumps(value, indent=2, sort_keys=True) + "\n").encode("utf-8")


def read_bronze(client, bucket: str, prefix: str) -> tuple[list[dict], dict]:
    """Read only the response named by a completed Bronze manifest."""
    manifest = json.loads(read_bytes(client, bucket, f"{prefix}/manifest.json"))
    if (manifest.get("status") != "passed" or manifest.get("source_id") != SOURCE_ID
            or manifest.get("page_count") != 1 or len(manifest.get("pages", [])) != 1):
        raise ValueError("Bronze manifest has not approved one monthly response")
    run_id = prefix.rsplit("/", 1)[-1].removeprefix("run_id=")
    if manifest.get("run_id") != run_id:
        raise ValueError("Bronze run ID does not match its manifest")
    page = manifest["pages"][0]
    if page.get("file") != "response-page-0001.json" or page.get("http_status") != 200:
        raise ValueError("Bronze response file or HTTP status is unexpected")
    body = read_bytes(client, bucket, f"{prefix}/{page['file']}")
    if len(body) != page.get("bytes") or hashlib.sha256(body).hexdigest() != page.get("sha256"):
        raise ValueError("Bronze response differs from its manifest")
    rows = checked_rows(json.loads(body), manifest["start_month"], manifest["end_month"])
    if len(rows) != manifest.get("row_count") or len(rows) != page.get("row_count"):
        raise ValueError("Bronze row count differs from its manifest")
    return rows, manifest


def silver_parquet(rows: list[dict], manifest: dict) -> bytes:
    """Save reliable types, decimal precision, and source lineage in Parquet."""
    import pyarrow as pa
    import pyarrow.parquet as pq

    schema = pa.schema([
        ("month_start", pa.date32()),
        ("source_agency", pa.string()),
        ("service_id", pa.string()),
        ("ridership_estimate", pa.decimal128(38, 18)),
        ("value_state", pa.string()),
        ("source_id", pa.string()),
        ("bronze_run_id", pa.string()),
        ("bronze_sha256", pa.string()),
        ("retrieved_at_utc", pa.string()),
        ("source_rows_updated_at_utc", pa.string()),
    ])
    page_sha = manifest["pages"][0]["sha256"]
    records = [
        {**row, "value_state": "published_estimate", "source_id": SOURCE_ID,
         "bronze_run_id": manifest["run_id"], "bronze_sha256": page_sha,
         "retrieved_at_utc": manifest["retrieved_at_utc"],
         "source_rows_updated_at_utc": manifest["source_rows_updated_at_utc"]}
        for row in rows
    ]
    table = pa.Table.from_pylist(records, schema=schema)
    buffer = BytesIO()
    pq.write_table(table, buffer, compression="snappy")
    return buffer.getvalue()


def gold_metrics(rows: list[dict], manifest: dict) -> dict:
    """Create monthly points and same-month annual comparisons."""
    by_service_year = defaultdict(dict)
    monthly = []
    for row in rows:
        day, service, value = row["month_start"], row["service_id"], row["ridership_estimate"]
        by_service_year[(service, day.year)][day.month] = value
        monthly.append({"month": day.strftime("%Y-%m"), "service_id": service,
                        "ridership_estimate": format(value, "f")})

    def matched_total(service: str, year: int, months: list[int]):
        values = by_service_year.get((service, year), {})
        return sum((values[m] for m in months), Decimal(0)) if all(m in values for m in months) else None

    yearly = []
    for (service, year), values in sorted(by_service_year.items()):
        months = sorted(values)
        total = sum(values.values(), Decimal(0))
        previous = matched_total(service, year - 1, months)
        baseline = matched_total(service, 2019, months)
        yearly.append({
            "service_id": service, "year": year,
            "first_month": f"{year}-{months[0]:02d}",
            "last_month": f"{year}-{months[-1]:02d}",
            "observed_months": len(months), "full_year": months == list(range(1, 13)),
            "period_ridership_estimate": format(total, "f"),
            "prior_year_same_months_estimate": None if previous is None else format(previous, "f"),
            "yoy_growth_pct": None if not previous else format((total / previous - 1) * 100, ".2f"),
            "baseline_2019_same_months_estimate": None if baseline is None else format(baseline, "f"),
            "recovery_vs_2019_pct": None if not baseline else format(total / baseline * 100, ".2f"),
        })
    return {
        "source_id": SOURCE_ID,
        "source_url": manifest["source_url"],
        "source_rows_updated_at_utc": manifest["source_rows_updated_at_utc"],
        "retrieved_at_utc": manifest["retrieved_at_utc"],
        "bronze_run_id": manifest["run_id"],
        "coverage": {"start_month": manifest["start_month"],
                     "end_month": manifest["end_month"], "month_count": len({r["month_start"] for r in rows})},
        "measure": "published ridership estimate",
        "note": "The published Subway grouping includes SIR; do not add those service totals.",
        "monthly": monthly,
        "yearly": yearly,
    }


def quality_report(rows: list[dict], manifest: dict, metrics: dict, parquet: bytes) -> dict:
    """Reconcile every Gold year with the cleaned monthly values."""
    for summary in metrics["yearly"]:
        values = [r["ridership_estimate"] for r in rows
                  if r["service_id"] == summary["service_id"]
                  and r["month_start"].year == summary["year"]]
        if len(values) != summary["observed_months"] or sum(values) != Decimal(summary["period_ridership_estimate"]):
            raise ValueError(f"Gold yearly total does not match Silver: {summary['service_id']} {summary['year']}")
    services = sorted({r["service_id"] for r in rows})
    return {
        "status": "passed", "source_id": SOURCE_ID, "bronze_run_id": manifest["run_id"],
        "source_rows_updated_at_utc": manifest["source_rows_updated_at_utc"],
        "bronze_sha256": manifest["pages"][0]["sha256"],
        "silver_sha256": hashlib.sha256(parquet).hexdigest(),
        "row_count": len(rows), "year_summary_count": len(metrics["yearly"]),
        "services": services,
        "months_per_service": {service: sum(r["service_id"] == service for r in rows)
                               for service in services},
        "estimate_total_per_service": {
            service: format(sum((r["ridership_estimate"] for r in rows
                                 if r["service_id"] == service), Decimal(0)), "f")
            for service in services
        },
        "coverage": metrics["coverage"],
        "warnings": [f"{s['year']} is partial for {s['service_id']}"
                     for s in metrics["yearly"] if not s["full_year"]],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bronze-run", required=True, help="S3 folder ending in run_id=...")
    parser.add_argument("--profile", default=os.getenv("AWS_PROFILE", "transitiq"))
    parser.add_argument("--region", default=os.getenv("AWS_REGION", "us-east-1"))
    parser.add_argument("--publish", action="store_true", help="Write checked Silver, quality, and Gold")
    args = parser.parse_args()
    bucket, prefix = split_s3_uri(args.bronze_run.rstrip("/"))
    if not prefix.rsplit("/", 1)[-1].startswith("run_id="):
        parser.error("--bronze-run must end with run_id=...")
    client = s3_client(args.profile, args.region)
    rows, manifest = read_bronze(client, bucket, prefix)
    parquet = silver_parquet(rows, manifest)
    metrics = gold_metrics(rows, manifest)
    report = quality_report(rows, manifest, metrics, parquet)
    run_id = manifest["run_id"]
    silver_key = f"silver/mta/monthly-ridership/version={run_id}/records.parquet"
    quality_key = f"quality/mta/monthly-ridership/version={run_id}/report.json"
    gold_prefix = f"gold/monthly-ridership/version={run_id}"
    metrics_body = json_bytes(metrics)
    gold_manifest = {
        "status": "passed", "source_id": SOURCE_ID, "bronze_run_id": run_id,
        "silver_path": f"s3://{bucket}/{silver_key}",
        "quality_path": f"s3://{bucket}/{quality_key}",
        "metrics_file": "metrics.json", "metrics_sha256": hashlib.sha256(metrics_body).hexdigest(),
        "monthly_rows": len(metrics["monthly"]), "yearly_rows": len(metrics["yearly"]),
        "coverage": metrics["coverage"],
    }
    print(f"PASS: {len(rows)} checked monthly rows; {len(metrics['yearly'])} year summaries")
    print(f"Silver: s3://{bucket}/{silver_key}")
    print(f"Gold: s3://{bucket}/{gold_prefix}/metrics.json")
    if not args.publish:
        print("Checked only. Add --publish to write this version to S3.")
        return
    put_immutable(client, bucket, silver_key, parquet, "application/octet-stream")
    put_immutable(client, bucket, quality_key, json_bytes(report), "application/json")
    put_immutable(client, bucket, f"{gold_prefix}/metrics.json", metrics_body, "application/json")
    put_immutable(client, bucket, f"{gold_prefix}/manifest.json", json_bytes(gold_manifest),
                  "application/json")
    print(f"PASS: complete version at s3://{bucket}/{gold_prefix}/manifest.json")


if __name__ == "__main__":
    main()
