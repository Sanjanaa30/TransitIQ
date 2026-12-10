"""Test a known-holiday adjustment to the hourly Subway baseline.

On listed federal holidays, use recent Sundays at the same hour. Other hours
keep the existing weekday-hour median. This is a read-only historical test.
"""

import argparse
from datetime import date, datetime, timedelta
import os
from statistics import median

import boto3

from src.transitiq.ml.backtest_hourly_baseline import LOOKBACK_DAYS, TEST_DAYS, backtest, scores
from src.transitiq.ml.inspect_hourly_coverage import months_between
from src.transitiq.ml.inspect_station_hours import checked_station_rows


# Fixed 2025–2027 federal holiday calendar from the U.S. Office of Personnel Management.
# https://www.opm.gov/policy-data-oversight/pay-leave/federal-holidays/
HOLIDAYS = {
    date(2025, 1, 1): "New Year's Day",
    date(2025, 1, 20): "Martin Luther King Jr. Day",
    date(2025, 2, 17): "Washington's Birthday",
    date(2025, 5, 26): "Memorial Day",
    date(2025, 6, 19): "Juneteenth",
    date(2025, 7, 4): "Independence Day",
    date(2025, 9, 1): "Labor Day",
    date(2025, 10, 13): "Columbus Day",
    date(2025, 11, 11): "Veterans Day",
    date(2025, 11, 27): "Thanksgiving Day",
    date(2025, 12, 25): "Christmas Day",
    date(2026, 1, 1): "New Year's Day",
    date(2026, 1, 19): "Martin Luther King Jr. Day",
    date(2026, 2, 16): "Washington's Birthday",
    date(2026, 5, 25): "Memorial Day",
    date(2026, 6, 19): "Juneteenth",
    date(2026, 7, 3): "Independence Day observed",
    date(2026, 9, 7): "Labor Day",
    date(2026, 10, 12): "Columbus Day",
    date(2026, 11, 11): "Veterans Day",
    date(2026, 11, 26): "Thanksgiving Day",
    date(2026, 12, 25): "Christmas Day",
    date(2027, 1, 1): "New Year's Day",
    date(2027, 1, 18): "Martin Luther King Jr. Day",
    date(2027, 2, 15): "Washington's Birthday",
    date(2027, 5, 31): "Memorial Day",
    date(2027, 6, 18): "Juneteenth observed",
    date(2027, 7, 5): "Independence Day observed",
    date(2027, 9, 6): "Labor Day",
    date(2027, 10, 11): "Columbus Day",
    date(2027, 11, 11): "Veterans Day",
    date(2027, 11, 25): "Thanksgiving Day",
    date(2027, 12, 24): "Christmas Day observed",
}


def compare_period(rows, start: date, days: int, gap_days: int):
    """Make baseline and Sunday-proxy predictions from the same past data."""
    baseline = backtest(rows, start, gap_days, days)
    training_end = start - timedelta(days=gap_days)
    training_start = training_end - timedelta(days=LOOKBACK_DAYS)
    sundays = {hour: [] for hour in range(24)}
    for row in rows:
        stamp = datetime.fromisoformat(row["local_hour"])
        if training_start <= stamp.date() < training_end and stamp.weekday() == 6:
            sundays[stamp.hour].append(row["entry_estimate"])

    adjusted = []
    for stamp, prediction, observed in baseline:
        if stamp.date() in HOLIDAYS:
            samples = sundays[stamp.hour]
            if len(samples) not in (7, 8):
                raise ValueError(f"Missing Sunday history for {stamp}: {len(samples)} hours")
            prediction = median(samples)
        adjusted.append((stamp, prediction, observed))
    return baseline, adjusted


def wape(predictions):
    """Return the comparable weighted absolute percentage error."""
    return scores([(prediction, actual) for _, prediction, actual in predictions])[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stations", nargs="+", required=True)
    parser.add_argument("--test-start", default="2026-01-01")
    parser.add_argument("--test-end-exclusive", default="2026-11-01")
    parser.add_argument("--bucket", default=os.getenv("TRANSITIQ_S3_BUCKET"))
    parser.add_argument("--profile", default=os.getenv("AWS_PROFILE", "transitiq"))
    parser.add_argument("--region", default=os.getenv("AWS_REGION", "us-east-1"))
    parser.add_argument("--availability-gap-days", type=int, default=7)
    args = parser.parse_args()
    if not args.bucket or any(not station.isdecimal() for station in args.stations):
        parser.error("Provide the bucket and numeric station-complex IDs")
    if args.availability_gap_days < 0:
        parser.error("Availability gap cannot be negative")

    start = date.fromisoformat(args.test_start)
    end = date.fromisoformat(args.test_end_exclusive)
    if (start >= end or end > date.today() or start.year not in (2025, 2026)
            or (end - timedelta(days=1)).year not in (2025, 2026)):
        parser.error("Choose a completed period within 2025–2026")
    listed_holidays = {day: name for day, name in HOLIDAYS.items() if start <= day < end}
    if not listed_holidays:
        parser.error("The selected period has no listed federal holidays")
    earliest = start - timedelta(days=LOOKBACK_DAYS + args.availability_gap_days)
    last_month = (end - timedelta(days=1)).strftime("%Y-%m")
    months = list(months_between(earliest.strftime("%Y-%m"), last_month))
    session = boto3.Session(profile_name=args.profile, region_name=args.region)
    s3, glue = session.client("s3"), session.client("glue")

    for station in args.stations:
        rows = []
        for month in months:
            selected, set_id = checked_station_rows(s3, glue, args.bucket, month, station)
            rows.extend(selected)
            print(f"Station {station}: approved {month}, set {set_id}")

        baseline, adjusted = [], []
        week_start = start
        while week_start < end:
            days = min(TEST_DAYS, (end - week_start).days)
            usual, holiday_rule = compare_period(rows, week_start, days,
                                                 args.availability_gap_days)
            baseline.extend(usual)
            adjusted.extend(holiday_rule)
            week_start += timedelta(days=TEST_DAYS)

        print(f"\nStation {station}: {start} through {end - timedelta(days=1)}; "
              f"{len(baseline)} matched hours")
        print(f"  All days WAPE: baseline {wape(baseline):.1f}%; "
              f"holiday rule {wape(adjusted):.1f}%")
        for label, selected in (
                ("Known holidays", lambda hour: hour.date() in HOLIDAYS),
                ("Other days", lambda hour: hour.date() not in HOLIDAYS),
                ("January", lambda hour: hour.month == 1)):
            usual = [row for row in baseline if selected(row[0])]
            changed = [row for row in adjusted if selected(row[0])]
            if not usual:
                continue
            print(f"  {label}: {len(usual)} hours; baseline {wape(usual):.1f}%; "
                  f"holiday rule {wape(changed):.1f}%")
        print("  Each listed holiday:")
        for day, name in listed_holidays.items():
            usual = [row for row in baseline if row[0].date() == day]
            changed = [row for row in adjusted if row[0].date() == day]
            print(f"    {day} {name}: baseline {wape(usual):.1f}%; "
                  f"holiday rule {wape(changed):.1f}%")

    print("Exploratory comparison only. Disruption days remain in overall error; "
          "the holiday rule is not selected or published by this command.")


if __name__ == "__main__":
    main()
