"""Screen every saved Subway complex with one month of past-hour forecasts.

Each approved Silver month is downloaded once. The local CSV is a review report,
not a published forecast or a decision that a station is eligible.
"""

import argparse
from calendar import monthrange
import csv
from datetime import date, datetime, timedelta
from decimal import Decimal
import hashlib
from io import BytesIO
import os
from pathlib import Path

import boto3
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from src.transitiq.ml.backtest_hourly_baseline import (LOOKBACK_DAYS, TEST_DAYS,
                                                     backtest, expected_local_hours, scores)
from src.transitiq.ml.inspect_hourly_coverage import approved_month, months_between
from src.transitiq.s3_store import read_bytes, split_s3_uri


def read_month(s3, glue, bucket: str, month: str):
    """Read one checked Silver file and reconcile every Subway complex to Gold."""
    metrics, set_id, quality, location = approved_month(s3, glue, bucket, month)
    file_bucket, key = split_s3_uri(location + "records.parquet")
    if file_bucket != bucket:
        raise ValueError(f"Silver file belongs to a different bucket: {month}")
    body = read_bytes(s3, bucket, key)
    if hashlib.sha256(body).hexdigest() != quality["complex_hour_sha256"]:
        raise ValueError(f"Silver hash differs from approved quality report: {month}")

    columns = ["service_id", "station_complex_id", "local_hour", "entry_estimate"]
    table = pq.read_table(BytesIO(body), columns=columns)
    if table.num_rows != quality["complex_hour_rows"]:
        raise ValueError(f"Silver row count differs from quality report: {month}")
    subway = table.filter(pc.equal(table["service_id"], pa.scalar("subway")))

    stations = {}
    for batch in subway.to_batches(max_chunksize=50_000):
        values = batch.to_pydict()
        for station, hour, estimate in zip(values["station_complex_id"],
                                           values["local_hour"], values["entry_estimate"]):
            if estimate is None or estimate < 0:
                raise ValueError(f"Invalid entry estimate for complex {station}, {month}")
            stations.setdefault(station, []).append((hour, estimate))

    gold_rows = [row for row in metrics["complex_totals"]
                 if row["service_id"] == "subway"]
    expected = {row["station_complex_id"]: row for row in gold_rows}
    if len(expected) != len(gold_rows):
        raise ValueError(f"Repeated Subway complex in Gold: {month}")
    if set(stations) != set(expected):
        raise ValueError(f"Subway complex IDs differ between Silver and Gold: {month}")
    for station, rows in stations.items():
        total = sum((estimate for _, estimate in rows), Decimal(0))
        gold = expected[station]
        if len(rows) != int(gold["observed_hours"]) or total != Decimal(gold["entry_estimate"]):
            raise ValueError(f"Complex {station} differs between Silver and Gold: {month}")
    return stations, set_id


def screen_station(station: str, by_month: dict, months: list[str],
                   start: date, end: date, gap_days: int):
    """Score the same rolling baseline used for the earlier station checks."""
    missing = [month for month in months if station not in by_month[month]]
    result = {"station_complex_id": station, "months_present": len(months) - len(missing),
              "test_hours": "", "test_entries": "", "absolute_error": "",
              "mae": "", "wape_pct": "",
              "status": "", "detail": ""}
    # Count source-hour gaps across the loaded months, including months with no rows.
    expected_count = observed_count = missing_count = extra_count = 0
    test_missing_count = 0
    for month in months:
        first_day = date.fromisoformat(month + "-01")
        days = monthrange(first_day.year, first_day.month)[1]
        expected = set(expected_local_hours(first_day, days))
        observed = {datetime.fromisoformat(hour)
                    for hour, _ in by_month[month].get(station, [])}
        expected_count += len(expected)
        observed_count += len(observed)
        missing_count += len(expected - observed)
        extra_count += len(observed - expected)
        if month == start.strftime("%Y-%m"):
            test_missing_count = len(expected - observed)
    result.update(expected_hours=expected_count, observed_hours=observed_count,
                  missing_hours=missing_count, extra_hours=extra_count,
                  test_missing_hours=test_missing_count)
    if missing:
        result.update(status="missing_month", detail=",".join(missing))
        return result

    rows = [{"local_hour": hour, "entry_estimate": estimate}
            for month in months for hour, estimate in by_month[month][station]]
    try:
        predictions = []
        week_start = start
        while week_start < end:
            days = min(TEST_DAYS, (end - week_start).days)
            predictions.extend(backtest(rows, week_start, gap_days, days))
            week_start += timedelta(days=TEST_DAYS)
    except ValueError as exc:
        result.update(status="coverage_gap", detail=str(exc))
        return result

    try:
        mae, wape = scores([(prediction, actual) for _, prediction, actual in predictions])
    except ValueError as exc:
        result.update(status="unscorable", detail=str(exc))
        return result
    total = sum((actual for _, _, actual in predictions), Decimal(0))
    absolute_error = sum((abs(prediction - actual)
                          for _, prediction, actual in predictions), Decimal(0))
    result.update(test_hours=len(predictions), test_entries=f"{total:.2f}",
                  absolute_error=f"{absolute_error:.2f}", mae=f"{mae:.2f}",
                  wape_pct=f"{wape:.2f}", status="screened")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--test-month", default="2026-10", help="Completed month, YYYY-MM")
    parser.add_argument("--availability-gap-days", type=int, default=7)
    parser.add_argument("--bucket", default=os.getenv("TRANSITIQ_S3_BUCKET"))
    parser.add_argument("--profile", default=os.getenv("AWS_PROFILE", "transitiq"))
    parser.add_argument("--region", default=os.getenv("AWS_REGION", "us-east-1"))
    parser.add_argument("--output", help="Local CSV path; defaults under outputs/ml/")
    args = parser.parse_args()
    if not args.bucket or args.availability_gap_days < 0:
        parser.error("Provide the bucket and a nonnegative availability gap")
    start = date.fromisoformat(args.test_month + "-01")
    if start >= date.today().replace(day=1):
        parser.error("Choose a completed past month")
    end = start + timedelta(days=monthrange(start.year, start.month)[1])
    earliest = start - timedelta(days=LOOKBACK_DAYS + args.availability_gap_days)
    months = list(months_between(earliest.strftime("%Y-%m"), args.test_month))
    output = Path(args.output or f"outputs/ml/station_screen_{args.test_month}.csv")

    session = boto3.Session(profile_name=args.profile, region_name=args.region)
    s3, glue = session.client("s3"), session.client("glue")
    by_month = {}
    source_sets = {}
    for month in months:
        by_month[month], set_id = read_month(s3, glue, args.bucket, month)
        source_sets[month] = set_id
        print(f"Approved {month}: {len(by_month[month])} Subway complexes; set {set_id}")

    station_ids = set().union(*(set(data) for data in by_month.values()))
    if not station_ids:
        raise ValueError("No Subway complexes found in the approved monthly files")
    results = [screen_station(station, by_month, months, start, end,
                              args.availability_gap_days)
               for station in sorted(station_ids, key=int)]
    versions = ";".join(f"{month}:{set_id}" for month, set_id in source_sets.items())
    for row in results:
        row.update(test_month=args.test_month,
                   availability_gap_days=args.availability_gap_days,
                   approved_sets=versions)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=list(results[0]))
        writer.writeheader()
        writer.writerows(results)

    screened = [row for row in results if row["status"] == "screened"]
    print(f"\n{len(screened)} of {len(results)} complexes have a complete "
          f"{args.test_month} baseline comparison")
    for limit in (10, 15, 20):
        count = sum(Decimal(row["wape_pct"]) <= limit for row in screened)
        print(f"  WAPE at most {limit}%: {count} complexes")
    gaps = [row for row in results if row["status"] == "coverage_gap"]
    print(f"Coverage gaps: {len(gaps)} complexes; "
          f"{sum(row['missing_hours'] <= 2 for row in gaps)} have 1–2 missing hours, "
          f"{sum(3 <= row['missing_hours'] <= 24 for row in gaps)} have 3–24, "
          f"{sum(row['missing_hours'] > 24 for row in gaps)} have more than 24 "
          "across the loaded months")
    for station in ("611", "607"):
        row = next((item for item in results if item["station_complex_id"] == station), None)
        if row:
            print(f"  Complex {station}: {row['status']}; WAPE {row['wape_pct'] or 'n/a'}%")
    print(f"Local report: {output.resolve()}")
    print("This is a one-month screen. It does not select stations or publish forecasts.")


if __name__ == "__main__":
    main()
