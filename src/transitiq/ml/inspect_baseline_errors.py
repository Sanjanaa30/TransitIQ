"""Find the dates and hours where a station's historical baseline missed most.

Uses the same weekly cutoff as the full model comparison. Reads approved S3
Silver files and prints a report; it does not save data or make live forecasts.
"""

import argparse
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
import os

import boto3

from src.transitiq.ml.backtest_hourly_baseline import LOOKBACK_DAYS, TEST_DAYS, backtest, scores
from src.transitiq.ml.inspect_hourly_coverage import months_between
from src.transitiq.ml.inspect_station_hours import checked_station_rows


def inspect(predictions, station: str, month: str):
    """Show total error, then the dates and hours behind the largest misses."""
    pairs = [(predicted, actual) for _, predicted, actual in predictions]
    mae, wape = scores(pairs)
    print(f"\nStation {station}, {month}: {len(predictions)} tested hours; "
          f"MAE {mae:,.1f}; WAPE {wape:.1f}%")

    days = defaultdict(list)
    for hour, predicted, actual in predictions:
        days[hour.date()].append((predicted, actual))
    ranked_days = sorted(days.items(),
                         key=lambda item: sum(abs(p - a) for p, a in item[1]),
                         reverse=True)
    print("Days with the largest combined hourly misses:")
    for day, values in ranked_days[:5]:
        predicted_total = sum((p for p, _ in values), Decimal(0))
        observed_total = sum((a for _, a in values), Decimal(0))
        absolute_error = sum((abs(p - a) for p, a in values), Decimal(0))
        print(f"  {day} ({day.strftime('%A')}): predicted total {predicted_total:,.0f}; "
              f"observed total {observed_total:,.0f}; "
              f"combined hourly misses {absolute_error:,.0f}")

    print("Individual hours with the largest misses:")
    for hour, predicted, actual in sorted(
            predictions, key=lambda row: abs(row[1] - row[2]), reverse=True)[:5]:
        print(f"  {hour}: predicted {predicted:,.0f}; "
              f"observed {actual:,.0f}; miss {abs(predicted - actual):,.0f}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stations", nargs="+", required=True,
                        help="Subway station-complex IDs, such as 611 607")
    parser.add_argument("--month", required=True, help="Past test month, YYYY-MM")
    parser.add_argument("--availability-gap-days", type=int, default=7)
    parser.add_argument("--bucket", default=os.getenv("TRANSITIQ_S3_BUCKET"))
    parser.add_argument("--profile", default=os.getenv("AWS_PROFILE", "transitiq"))
    parser.add_argument("--region", default=os.getenv("AWS_REGION", "us-east-1"))
    args = parser.parse_args()
    if not args.bucket or any(not station.isdecimal() for station in args.stations):
        parser.error("Provide the bucket and numeric station-complex IDs")
    if args.availability_gap_days < 0:
        parser.error("Availability gap cannot be negative")

    first = date.fromisoformat(args.month + "-01")
    end = date(first.year + (first.month == 12), first.month % 12 + 1, 1)
    if end > date.today():
        parser.error("Choose a completed past month")
    earliest = first - timedelta(days=LOOKBACK_DAYS + args.availability_gap_days)
    months = list(months_between(earliest.strftime("%Y-%m"), args.month))

    session = boto3.Session(profile_name=args.profile, region_name=args.region)
    s3, glue = session.client("s3"), session.client("glue")
    for station in args.stations:
        rows = []
        for month in months:
            selected, set_id = checked_station_rows(s3, glue, args.bucket, month, station)
            rows.extend(selected)
            print(f"Station {station}: approved {month}, set {set_id}")
        predictions = []
        week_start = first
        while week_start < end:
            days = min(TEST_DAYS, (end - week_start).days)
            predictions.extend(backtest(rows, week_start, args.availability_gap_days, days))
            week_start += timedelta(days=TEST_DAYS)
        inspect(predictions, station, args.month)
    print("Historical error inspection only. Large misses require investigation; "
          "dates alone do not establish their cause.")


if __name__ == "__main__":
    main()
