"""Clean one approved SIR on-time performance Bronze run and publish results."""

import argparse
from collections import defaultdict
from datetime import date
from decimal import Decimal
import hashlib
from io import BytesIO
import json
import os

from src.transitiq.ingestion.sir_otp import SOURCE_ID, checked_rows
from src.transitiq.s3_store import put_immutable, read_bytes, s3_client, split_s3_uri


RATE_TOLERANCE = Decimal("0.0005")  # Source fractions are rounded to three places.


def json_bytes(value: dict) -> bytes:
    return (json.dumps(value, indent=2, sort_keys=True) + "\n").encode()


def read_bronze(client, bucket: str, prefix: str) -> tuple[list[dict], dict]:
    """Accept only a complete response matching its immutable Bronze manifest."""
    manifest = json.loads(read_bytes(client, bucket, prefix + "/manifest.json"))
    run_id = prefix.rsplit("/", 1)[-1].removeprefix("run_id=")
    expected = (f"bronze/mta/reliability/sir-otp/source_id={SOURCE_ID}/"
                f"period={manifest['requested_start_month']}_to_"
                f"{manifest['requested_end_month']}/run_id={run_id}")
    if (prefix != expected or manifest.get("status") != "passed"
            or manifest.get("source_id") != SOURCE_ID or manifest.get("run_id") != run_id
            or manifest.get("response_file") != "response.json"):
        raise ValueError("Bronze manifest does not approve this SIR run")
    body = read_bytes(client, bucket, prefix + "/response.json")
    if (len(body) != manifest.get("response_bytes")
            or hashlib.sha256(body).hexdigest() != manifest.get("response_sha256")):
        raise ValueError("Bronze response differs from its manifest")
    raw = json.loads(body)
    observed = checked_rows(raw, manifest["requested_start_month"],
                            manifest["requested_end_month"])
    if any(manifest.get(key) != value for key, value in observed.items()):
        raise ValueError("Bronze source counts differ from its manifest")
    return raw, manifest


def clean_rows(raw: list[dict], manifest: dict) -> tuple[list[dict], Decimal]:
    """Parse published counts and rates without adding overlapping time groups."""
    rows = []
    largest_difference = Decimal(0)
    for item in raw:
        scheduled = int(item["scheduled_trips"])
        on_time = int(item["on_time_trips"])
        delayed = int(item["delayed_trains"])
        boat_on_time = int(item["on_time_trips_with_boat"])
        boat_delayed = int(item["delayed_trains_with_boat"])
        published = Decimal(item["on_time_performance"])
        boat_published = Decimal(item["on_time_performance_with"])
        if on_time + delayed != scheduled or boat_on_time + boat_delayed != scheduled:
            raise ValueError(f"SIR trip counts do not reconcile: {item['month']} {item['day_time']}")
        difference = max(abs(published - Decimal(on_time) / scheduled),
                         abs(boat_published - Decimal(boat_on_time) / scheduled))
        if difference > RATE_TOLERANCE:
            raise ValueError(f"Published SIR fraction differs from counts: {item['month']}")
        largest_difference = max(largest_difference, difference)
        incomplete_raw = item.get("incomplete_trips")
        completion_raw = item.get("trip_complete_percentage")
        incomplete = None if incomplete_raw in (None, "N/A") else int(incomplete_raw)
        completion = (None if completion_raw in (None, "N/A") else
                      Decimal(completion_raw.removesuffix("%")) / 100)
        if (incomplete is not None and (incomplete < 0 or incomplete > scheduled)) or (
                completion is not None and not 0 <= completion <= 1):
            raise ValueError(f"Invalid SIR trip completion value: {item['month']}")
        rows.append({
            "month_start": date.fromisoformat(item["month"][:10]),
            "time_group": item["day_time"], "scheduled_trips": scheduled,
            "on_time_trips": on_time, "delayed_trains": delayed,
            "published_on_time_fraction": published,
            "on_time_trips_with_boat": boat_on_time,
            "delayed_trains_with_boat": boat_delayed,
            "published_on_time_fraction_with_boat": boat_published,
            "incomplete_trips": incomplete, "published_trip_complete_fraction": completion,
            "source_id": SOURCE_ID, "bronze_run_id": manifest["run_id"],
            "bronze_sha256": manifest["response_sha256"],
            "source_revision_utc": manifest["source_rows_updated_at_utc"],
            "retrieved_at_utc": manifest["retrieved_at_utc"],
        })
    rows.sort(key=lambda row: (row["month_start"], row["time_group"]))
    return rows, largest_difference


def silver_parquet(rows: list[dict]) -> bytes:
    import pyarrow as pa
    import pyarrow.parquet as pq

    schema = pa.schema([
        ("month_start", pa.date32()), ("time_group", pa.string()),
        ("scheduled_trips", pa.int64()), ("on_time_trips", pa.int64()),
        ("delayed_trains", pa.int64()),
        ("published_on_time_fraction", pa.decimal128(38, 18)),
        ("on_time_trips_with_boat", pa.int64()),
        ("delayed_trains_with_boat", pa.int64()),
        ("published_on_time_fraction_with_boat", pa.decimal128(38, 18)),
        ("incomplete_trips", pa.int64()),
        ("published_trip_complete_fraction", pa.decimal128(38, 18)),
        ("source_id", pa.string()), ("bronze_run_id", pa.string()),
        ("bronze_sha256", pa.string()), ("source_revision_utc", pa.string()),
        ("retrieved_at_utc", pa.string()),
    ])
    buffer = BytesIO()
    pq.write_table(pa.Table.from_pylist(rows, schema=schema), buffer, compression="snappy")
    return buffer.getvalue()


def gold_metrics(rows: list[dict], manifest: dict) -> dict:
    """Provide monthly group trends and weighted 7-Day annual results."""
    monthly = []
    annual_counts = defaultdict(lambda: [0, 0, 0, set()])
    for row in rows:
        month = row["month_start"]
        monthly.append({
            "month": month.strftime("%Y-%m"), "time_group": row["time_group"],
            "scheduled_trips": row["scheduled_trips"],
            "on_time_trips": row["on_time_trips"],
            "on_time_trips_with_boat": row["on_time_trips_with_boat"],
            "published_on_time_pct": format(row["published_on_time_fraction"] * 100, ".1f"),
            "published_on_time_pct_with_boat": format(
                row["published_on_time_fraction_with_boat"] * 100, ".1f"),
        })
        if row["time_group"] == "7-Day":
            totals = annual_counts[month.year]
            totals[0] += row["on_time_trips"]
            totals[1] += row["on_time_trips_with_boat"]
            totals[2] += row["scheduled_trips"]
            totals[3].add(month.month)
    annual = [{
        "year": year, "time_group": "7-Day", "observed_months": len(values[3]),
        "full_year": values[3] == set(range(1, 13)),
        "on_time_trips": values[0], "on_time_trips_with_boat": values[1],
        "scheduled_trips": values[2],
        "weighted_on_time_pct": format(Decimal(values[0]) / values[2] * 100, ".2f"),
        "weighted_on_time_pct_with_boat": format(
            Decimal(values[1]) / values[2] * 100, ".2f"),
    } for year, values in sorted(annual_counts.items())]
    return {
        "source_id": SOURCE_ID, "source_url": manifest["source_url"],
        "bronze_run_id": manifest["run_id"],
        "source_rows_updated_at_utc": manifest["source_rows_updated_at_utc"],
        "retrieved_at_utc": manifest["retrieved_at_utc"],
        "coverage": {"first_month": manifest["first_observed_month"],
                     "last_month": manifest["last_observed_month"],
                     "observed_months": manifest["observed_months"]},
        "note": "Time groups overlap; do not add them. Annual 7-Day rates are calculated from summed trip counts. Boat-related rates are separate.",
        "monthly_by_time_group": monthly, "annual_7_day": annual,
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
    if (len(gold["monthly_by_time_group"]) != len(rows)
            or sum(item["observed_months"] for item in gold["annual_7_day"])
            != manifest["observed_months"]):
        raise ValueError("Gold row counts do not reconcile with Silver")
    run_id = manifest["run_id"]
    silver_key = f"silver/mta/reliability/sir-otp/version={run_id}/records.parquet"
    quality_key = f"quality/mta/reliability/sir-otp/version={run_id}/report.json"
    gold_prefix = f"gold/reliability/sir-otp/version={run_id}"
    report = {"status": "passed", "source_id": SOURCE_ID, "bronze_run_id": run_id,
              "bronze_sha256": manifest["response_sha256"],
              "silver_sha256": hashlib.sha256(parquet).hexdigest(),
              "row_count": len(rows), "annual_7_day_rows": len(gold["annual_7_day"]),
              "largest_published_fraction_difference": str(difference),
              "fraction_tolerance": str(RATE_TOLERANCE), "coverage": gold["coverage"]}
    metrics_body = json_bytes(gold)
    gold_manifest = {
        "status": "passed", "source_id": SOURCE_ID, "bronze_run_id": run_id,
        "silver_path": f"s3://{bucket}/{silver_key}",
        "quality_path": f"s3://{bucket}/{quality_key}",
        "metrics_file": "metrics.json",
        "metrics_sha256": hashlib.sha256(metrics_body).hexdigest(),
        "monthly_rows": len(gold["monthly_by_time_group"]),
        "annual_rows": len(gold["annual_7_day"]), "coverage": gold["coverage"],
    }
    print(f"PASS: {len(rows)} cleaned SIR OTP rows; {len(gold['annual_7_day'])} annual 7-Day results")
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
