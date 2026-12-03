"""Turn one approved Subway terminal OTP Bronze run into Silver and Gold."""

import argparse
from collections import defaultdict
from datetime import date
from decimal import Decimal
import hashlib
from io import BytesIO
import json
import os

from src.transitiq.ingestion.subway_otp import SOURCE_ID, checked_rows
from src.transitiq.s3_store import put_immutable, read_bytes, s3_client, split_s3_uri


RATE_TOLERANCE = Decimal("0.000001")


def json_bytes(value: dict) -> bytes:
    return (json.dumps(value, indent=2, sort_keys=True) + "\n").encode()


def read_bronze(client, bucket: str, prefix: str) -> tuple[list[dict], dict]:
    """Read only the complete response named by this run's manifest."""
    manifest = json.loads(read_bytes(client, bucket, prefix + "/manifest.json"))
    run_id = prefix.rsplit("/", 1)[-1].removeprefix("run_id=")
    if (manifest.get("status") != "passed" or manifest.get("source_id") != SOURCE_ID
            or manifest.get("run_id") != run_id
            or manifest.get("response_file") != "response.json"):
        raise ValueError("Bronze manifest does not approve this Subway OTP run")
    if (f"source_id={SOURCE_ID}/period={manifest['requested_start_month']}_to_"
            f"{manifest['requested_end_month']}/run_id={run_id}" not in prefix):
        raise ValueError("Bronze path and manifest describe different periods")
    body = read_bytes(client, bucket, prefix + "/response.json")
    if (len(body) != manifest.get("response_bytes")
            or hashlib.sha256(body).hexdigest() != manifest.get("response_sha256")):
        raise ValueError("Bronze response bytes differ from the manifest")
    raw = json.loads(body)
    observed = checked_rows(raw, manifest["requested_start_month"],
                            manifest["requested_end_month"])
    if any(observed[key] != manifest.get(key) for key in observed):
        raise ValueError("Bronze source counts differ from the manifest")
    return raw, manifest


def clean_rows(raw: list[dict], manifest: dict) -> tuple[list[dict], Decimal]:
    """Parse the published fractions and reconcile them with trip counts."""
    clean = []
    largest_difference = Decimal(0)
    for item in raw:
        month = date.fromisoformat(item["month"][:10])
        on_time = int(item["num_on_time_trips"])
        scheduled = int(item["num_sched_trips"])
        published = Decimal(str(item["terminal_on_time_performance"]))
        if scheduled <= 0:
            raise ValueError(f"No scheduled trips for {month} {item['line']}")
        difference = abs(published - Decimal(on_time) / scheduled)
        if difference > RATE_TOLERANCE:
            raise ValueError(f"Published fraction differs from trip counts for {month} {item['line']}")
        largest_difference = max(largest_difference, difference)
        clean.append({
            "month_start": month, "division": item["division"], "line": item["line"],
            "day_type": "weekday" if str(item["day_type"]) == "1" else "weekend",
            "on_time_trips": on_time, "scheduled_trips": scheduled,
            "published_on_time_fraction": published,
            "source_id": SOURCE_ID, "bronze_run_id": manifest["run_id"],
            "bronze_sha256": manifest["response_sha256"],
            "source_revision_utc": manifest["source_rows_updated_at_utc"],
            "retrieved_at_utc": manifest["retrieved_at_utc"],
        })
    clean.sort(key=lambda row: (row["month_start"], row["division"], row["line"], row["day_type"]))
    return clean, largest_difference


def silver_parquet(rows: list[dict]) -> bytes:
    """Store typed, compressed records with their source lineage."""
    import pyarrow as pa
    import pyarrow.parquet as pq

    schema = pa.schema([
        ("month_start", pa.date32()), ("division", pa.string()),
        ("line", pa.string()), ("day_type", pa.string()),
        ("on_time_trips", pa.int64()), ("scheduled_trips", pa.int64()),
        ("published_on_time_fraction", pa.decimal128(38, 18)),
        ("source_id", pa.string()), ("bronze_run_id", pa.string()),
        ("bronze_sha256", pa.string()), ("source_revision_utc", pa.string()),
        ("retrieved_at_utc", pa.string()),
    ])
    buffer = BytesIO()
    pq.write_table(pa.Table.from_pylist(rows, schema=schema), buffer, compression="snappy")
    return buffer.getvalue()


def gold_metrics(rows: list[dict], manifest: dict) -> dict:
    """Publish line trends and weighted annual line results."""
    yearly = defaultdict(lambda: [0, 0, set()])
    monthly = []
    for row in rows:
        month = row["month_start"]
        key = (row["division"], row["line"], row["day_type"], month.year)
        yearly[key][0] += row["on_time_trips"]
        yearly[key][1] += row["scheduled_trips"]
        yearly[key][2].add(month.month)
        monthly.append({
            "month": month.strftime("%Y-%m"), "division": row["division"],
            "line": row["line"], "day_type": row["day_type"],
            "on_time_trips": row["on_time_trips"],
            "scheduled_trips": row["scheduled_trips"],
            "published_on_time_pct": format(row["published_on_time_fraction"] * 100, ".2f"),
        })
    annual = [{
        "division": division, "line": line, "day_type": day_type, "year": year,
        "observed_months": len(values[2]), "full_year": values[2] == set(range(1, 13)),
        "on_time_trips": values[0], "scheduled_trips": values[1],
        "weighted_on_time_pct": format(Decimal(values[0]) / values[1] * 100, ".2f"),
    } for (division, line, day_type, year), values in sorted(yearly.items())]
    return {
        "source_id": SOURCE_ID, "source_url": manifest["source_url"],
        "bronze_run_id": manifest["run_id"],
        "source_rows_updated_at_utc": manifest["source_rows_updated_at_utc"],
        "retrieved_at_utc": manifest["retrieved_at_utc"],
        "coverage": {"first_month": manifest["first_observed_month"],
                     "last_month": manifest["last_observed_month"],
                     "observed_months": manifest["observed_months"]},
        "measure": "trains on time at destination terminals",
        "note": "Percentages are by line and day type. Annual percentages divide summed on-time trips by summed scheduled trips; do not average monthly percentages.",
        "monthly_by_line": monthly, "yearly_by_line": annual,
    }


def quality_report(rows: list[dict], manifest: dict, gold: dict,
                   parquet: bytes, largest_difference: Decimal) -> dict:
    """Confirm every Gold row agrees with its cleaned Silver inputs."""
    annual = {(r["division"], r["line"], r["day_type"], r["year"]): r
              for r in gold["yearly_by_line"]}
    if len(gold["monthly_by_line"]) != len(rows) or len(annual) != len(gold["yearly_by_line"]):
        raise ValueError("Gold row counts do not match Silver")
    groups = defaultdict(lambda: [0, 0, set()])
    for row in rows:
        key = (row["division"], row["line"], row["day_type"], row["month_start"].year)
        groups[key][0] += row["on_time_trips"]
        groups[key][1] += row["scheduled_trips"]
        groups[key][2].add(row["month_start"].month)
    for key, values in groups.items():
        summary = annual[key]
        if (summary["on_time_trips"] != values[0]
                or summary["scheduled_trips"] != values[1]
                or summary["observed_months"] != len(values[2])):
            raise ValueError(f"Annual Gold does not reconcile for {key}")
    return {
        "status": "passed", "source_id": SOURCE_ID,
        "bronze_run_id": manifest["run_id"],
        "bronze_sha256": manifest["response_sha256"],
        "silver_sha256": hashlib.sha256(parquet).hexdigest(),
        "row_count": len(rows), "annual_line_rows": len(annual),
        "coverage": gold["coverage"],
        "largest_published_fraction_difference": str(largest_difference),
        "fraction_tolerance": str(RATE_TOLERANCE),
        "warnings": ["A partial or renamed line must not be treated as a full-year line"]
                    if any(not r["full_year"] for r in annual.values()) else [],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bronze-run", required=True, help="S3 folder ending in run_id=...")
    parser.add_argument("--profile", default=os.getenv("AWS_PROFILE", "transitiq"))
    parser.add_argument("--region", default=os.getenv("AWS_REGION", "us-east-1"))
    parser.add_argument("--publish", action="store_true")
    args = parser.parse_args()
    bucket, prefix = split_s3_uri(args.bronze_run.rstrip("/"))
    if not prefix.rsplit("/", 1)[-1].startswith("run_id="):
        parser.error("--bronze-run must end with run_id=...")
    client = s3_client(args.profile, args.region)
    raw, manifest = read_bronze(client, bucket, prefix)
    rows, difference = clean_rows(raw, manifest)
    parquet = silver_parquet(rows)
    gold = gold_metrics(rows, manifest)
    report = quality_report(rows, manifest, gold, parquet, difference)
    run_id = manifest["run_id"]
    silver_key = f"silver/mta/reliability/subway-terminal-otp/version={run_id}/records.parquet"
    quality_key = f"quality/mta/reliability/subway-terminal-otp/version={run_id}/report.json"
    gold_prefix = f"gold/reliability/subway-terminal-otp/version={run_id}"
    metrics_body = json_bytes(gold)
    gold_manifest = {
        "status": "passed", "source_id": SOURCE_ID, "bronze_run_id": run_id,
        "silver_path": f"s3://{bucket}/{silver_key}",
        "quality_path": f"s3://{bucket}/{quality_key}",
        "metrics_file": "metrics.json", "metrics_sha256": hashlib.sha256(metrics_body).hexdigest(),
        "monthly_rows": len(gold["monthly_by_line"]),
        "yearly_rows": len(gold["yearly_by_line"]),
        "coverage": gold["coverage"],
    }
    print(f"PASS: {len(rows):,} cleaned Subway OTP rows; {len(gold['yearly_by_line'])} annual line results")
    print(f"Coverage: {gold['coverage']['first_month']} to {gold['coverage']['last_month']}")
    if not args.publish:
        print("Checked only. Add --publish to save Silver, quality, and Gold.")
        return
    put_immutable(client, bucket, silver_key, parquet, "application/octet-stream")
    put_immutable(client, bucket, quality_key, json_bytes(report), "application/json")
    put_immutable(client, bucket, f"{gold_prefix}/metrics.json", metrics_body, "application/json")
    put_immutable(client, bucket, f"{gold_prefix}/manifest.json", json_bytes(gold_manifest),
                  "application/json")
    print(f"PASS: complete version at s3://{bucket}/{gold_prefix}/manifest.json")


if __name__ == "__main__":
    main()
