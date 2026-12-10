"""Review baseline coverage and error across several past Subway months.

Each approved Silver month is read once. Results stay in local CSV files;
this does not choose stations or publish a forecast.
"""

import argparse
from calendar import monthrange
import csv
from datetime import date, timedelta
from decimal import Decimal
import os
from pathlib import Path

import boto3

from src.transitiq.ml.backtest_hourly_baseline import LOOKBACK_DAYS
from src.transitiq.ml.inspect_hourly_coverage import months_between
from src.transitiq.ml.screen_all_stations import read_month, screen_station


def write_csv(path: Path, rows: list[dict]):
    """Save one review table locally with stable column names."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start-month", default="2026-01")
    parser.add_argument("--end-month", default="2026-09")
    parser.add_argument("--availability-gap-days", type=int, default=7)
    parser.add_argument("--bucket", default=os.getenv("TRANSITIQ_S3_BUCKET"))
    parser.add_argument("--profile", default=os.getenv("AWS_PROFILE", "transitiq"))
    parser.add_argument("--region", default=os.getenv("AWS_REGION", "us-east-1"))
    args = parser.parse_args()
    if not args.bucket or args.availability_gap_days < 0:
        parser.error("Provide the bucket and a nonnegative availability gap")
    start = date.fromisoformat(args.start_month + "-01")
    last = date.fromisoformat(args.end_month + "-01")
    if start > last or last >= date.today().replace(day=1):
        parser.error("Choose a past, increasing range of complete months")

    session = boto3.Session(profile_name=args.profile, region_name=args.region)
    s3, glue = session.client("s3"), session.client("glue")
    test_months = list(months_between(args.start_month, args.end_month))
    by_month = {}
    source_sets = {}
    details = []
    all_stations = set()

    for test_month in test_months:
        first = date.fromisoformat(test_month + "-01")
        end = first + timedelta(days=monthrange(first.year, first.month)[1])
        earliest = first - timedelta(days=LOOKBACK_DAYS + args.availability_gap_days)
        required = list(months_between(earliest.strftime("%Y-%m"), test_month))

        for month in required:
            if month not in by_month:
                by_month[month], source_sets[month] = read_month(s3, glue, args.bucket, month)
                print(f"Approved {month}: {len(by_month[month])} Subway complexes; "
                      f"set {source_sets[month]}")

        stations = set().union(*(set(by_month[month]) for month in required))
        all_stations.update(stations)
        versions = ";".join(f"{month}:{source_sets[month]}" for month in required)
        for station in sorted(stations, key=int):
            row = screen_station(station, by_month, required, first, end,
                                 args.availability_gap_days)
            row.update(test_month=test_month,
                       availability_gap_days=args.availability_gap_days,
                       approved_sets=versions)
            details.append(row)
        passed = sum(row["status"] == "screened" for row in details
                     if row["test_month"] == test_month)
        print(f"{test_month}: {passed} of {len(stations)} complexes scored")

        # Later test months need only their own four-month rolling window.
        next_first = (first + timedelta(days=32)).replace(day=1)
        next_earliest = next_first - timedelta(days=LOOKBACK_DAYS + args.availability_gap_days)
        next_required = set(months_between(next_earliest.strftime("%Y-%m"),
                                           next_first.strftime("%Y-%m")))
        for month in list(by_month):
            if month not in next_required:
                del by_month[month]

    if not details:
        raise ValueError("No Subway complexes found in the approved months")
    summary = []
    for station in sorted(all_stations, key=int):
        station_rows = [row for row in details if row["station_complex_id"] == station]
        scored = [row for row in station_rows if row["status"] == "screened"]
        total_entries = sum((Decimal(row["test_entries"]) for row in scored), Decimal(0))
        total_error = sum((Decimal(row["absolute_error"]) for row in scored), Decimal(0))
        summary.append({
            "station_complex_id": station,
            "months_expected": len(test_months),
            "months_scored": len(scored),
            "scored_hours": sum(int(row["test_hours"]) for row in scored),
            "wape_scored_months_pct": (f"{total_error * 100 / total_entries:.2f}"
                                       if total_entries else ""),
            "worst_scored_month_pct": (f"{max(Decimal(row['wape_pct']) for row in scored):.2f}"
                                       if scored else ""),
            "months_with_gaps": ",".join(row["test_month"] for row in station_rows
                                          if row["status"] != "screened"),
        })

    stem = f"station_history_{args.start_month}_to_{args.end_month}"
    folder = Path("outputs/ml")
    write_csv(folder / f"{stem}_monthly.csv", details)
    write_csv(folder / f"{stem}_summary.csv", summary)
    complete = [row for row in summary if row["months_scored"] == len(test_months)]
    print(f"\n{len(complete)} of {len(summary)} complexes scored in every test month")
    print(f"Monthly results: {(folder / f'{stem}_monthly.csv').resolve()}")
    print(f"Station summary: {(folder / f'{stem}_summary.csv').resolve()}")
    print("Errors cover scored months only. This historical screen does not "
          "choose stations or publish forecasts.")


if __name__ == "__main__":
    main()
