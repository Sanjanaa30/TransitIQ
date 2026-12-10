"""Test a simple same-weekday, same-hour Subway entry forecast on a past week.

For each test hour, use the median of that complex's matching hours in eight
weeks ending on the assumed latest available date. Test hours are never used
to make their own predictions.
This command reads approved S3 Silver files and prints results without writing.
"""

import argparse
from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal
import os
from statistics import median

import boto3

from src.transitiq.ml.inspect_hourly_coverage import months_between
from src.transitiq.ml.inspect_station_hours import checked_station_rows, second_sunday_in_march


LOOKBACK_DAYS = 56
TEST_DAYS = 7


def scores(pairs):
    """Mean absolute error and weighted absolute percentage error."""
    errors = [abs(predicted - actual) for predicted, actual in pairs]
    actual_total = sum((actual for _, actual in pairs), Decimal(0))
    if not errors or actual_total <= 0:
        raise ValueError("Cannot score an empty week or zero observed entries")
    return sum(errors, Decimal(0)) / len(errors), sum(errors, Decimal(0)) * 100 / actual_total


def expected_local_hours(first_day: date, days: int):
    """List local hour labels, omitting the nonexistent spring 2 a.m."""
    for offset in range(days):
        day = first_day + timedelta(days=offset)
        for hour in range(24):
            if day == second_sunday_in_march(day.year) and hour == 2:
                continue
            yield datetime(day.year, day.month, day.day, hour)


def validated_local_hours(observed, first_day: date, days: int):
    """Accept only complete source labels, including a possible spring 2 a.m."""
    expected = set(expected_local_hours(first_day, days))
    observed = set(observed)
    missing = expected - observed
    extra = observed - expected
    spring_extras = set()
    for offset in range(days):
        day = first_day + timedelta(days=offset)
        if day == second_sunday_in_march(day.year):
            spring_extras.add(datetime(day.year, day.month, day.day, 2))
    if missing or not extra <= spring_extras:
        raise ValueError(f"Incomplete or unexpected local-hour labels: "
                         f"missing={sorted(missing)[:3]}, extra={sorted(extra)[:3]}")
    return sorted(observed)


def backtest(rows, start: date, availability_gap_days=0, test_days=TEST_DAYS):
    """Predict a past period from eight weeks before its assumed data cutoff."""
    training_end = start - timedelta(days=availability_gap_days)
    training_start = training_end - timedelta(days=LOOKBACK_DAYS)
    end = start + timedelta(days=test_days)
    history = defaultdict(list)
    training = {}
    actual = {}
    for row in rows:
        local_hour = datetime.fromisoformat(row["local_hour"])
        value = row["entry_estimate"]
        if value is None or value < 0:
            raise ValueError(f"Missing or negative entry estimate: {local_hour}")
        key = (local_hour.weekday(), local_hour.hour)
        if training_start <= local_hour.date() < training_end:
            if local_hour in training:
                raise ValueError(f"Repeated training hour: {local_hour}")
            training[local_hour] = value
            history[key].append(value)
        elif start <= local_hour.date() < end:
            if local_hour in actual:
                raise ValueError(f"Repeated test hour: {local_hour}")
            actual[local_hour] = value

    validated_local_hours(training, training_start, LOOKBACK_DAYS)
    expected_test = validated_local_hours(actual, start, test_days)
    predictions = []
    for timestamp in expected_test:
        samples = history[(timestamp.weekday(), timestamp.hour)]
        if len(samples) not in (7, 8):
            raise ValueError(f"Incomplete weekday-hour history: {timestamp}; "
                             f"training examples={len(samples)}")
        predictions.append((timestamp, median(samples), actual[timestamp]))
    return predictions


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--station", required=True, help="Subway station-complex ID")
    parser.add_argument("--test-start", required=True, help="First date of a past test week, YYYY-MM-DD")
    parser.add_argument("--test-weeks", type=int, default=1,
                        help="Consecutive complete weeks to score (default: 1)")
    parser.add_argument("--availability-gap-days", type=int, default=0,
                        help="Assumed days between latest usable observation and test start")
    parser.add_argument("--bucket", default=os.getenv("TRANSITIQ_S3_BUCKET"))
    parser.add_argument("--profile", default=os.getenv("AWS_PROFILE", "transitiq"))
    parser.add_argument("--region", default=os.getenv("AWS_REGION", "us-east-1"))
    args = parser.parse_args()
    if not args.bucket or not args.station.isdecimal():
        parser.error("Provide the bucket and a numeric station-complex ID")
    if args.test_weeks < 1 or args.availability_gap_days < 0:
        parser.error("Test weeks must be positive and availability gap cannot be negative")
    start = date.fromisoformat(args.test_start)
    last_day = start + timedelta(days=TEST_DAYS * args.test_weeks - 1)
    if last_day >= date.today():
        parser.error("All test weeks must be in the past")
    training_start = start - timedelta(days=LOOKBACK_DAYS + args.availability_gap_days)
    months = list(months_between(training_start.strftime("%Y-%m"),
                                 last_day.strftime("%Y-%m")))

    session = boto3.Session(profile_name=args.profile, region_name=args.region)
    s3, glue = session.client("s3"), session.client("glue")
    rows = []
    for month in months:
        selected, set_id = checked_station_rows(s3, glue, args.bucket, month, args.station)
        rows.extend(selected)
        print(f"Approved input: {month}; {len(selected):,} station-hours; set {set_id}")
    predictions = []
    for week in range(args.test_weeks):
        week_start = start + timedelta(days=TEST_DAYS * week)
        week_predictions = backtest(rows, week_start, args.availability_gap_days)
        predictions.extend(week_predictions)
        week_mae, week_wape = scores([(prediction, actual)
                                      for _, prediction, actual in week_predictions])
        print(f"Week {week + 1}: {week_start} through "
              f"{week_start + timedelta(days=TEST_DAYS - 1)}; "
              f"MAE {week_mae:,.1f}; WAPE {week_wape:.1f}%")
    overall_mae, overall_wape = scores([(prediction, actual) for _, prediction, actual in predictions])
    weekday = [(prediction, actual) for time, prediction, actual in predictions
               if time.weekday() < 5]
    weekend = [(prediction, actual) for time, prediction, actual in predictions
               if time.weekday() >= 5]
    weekday_mae, _ = scores(weekday)
    weekend_mae, _ = scores(weekend)

    print(f"\nPASS: {args.station}; historical test {start} through {last_day}; "
          f"{len(predictions)} predicted local hours")
    first_cutoff = start - timedelta(days=args.availability_gap_days + 1)
    print(f"Assumed availability gap: {args.availability_gap_days} days; "
          f"first week uses observations through {first_cutoff}")
    print(f"Each week uses eight earlier values per weekday and hour "
          f"(seven when spring skips an hour); "
          f"first training window: {training_start} through {first_cutoff}")
    print(f"Mean absolute error: {overall_mae:,.1f} estimated entries per hour")
    print(f"Weighted absolute percentage error: {overall_wape:.1f}%")
    print(f"Weekday MAE: {weekday_mae:,.1f}; weekend MAE: {weekend_mae:,.1f}")
    print("Predicted busiest hours in the tested weeks:")
    for time, prediction, observed in sorted(predictions, key=lambda row: row[1], reverse=True)[:5]:
        print(f"  {time}: predicted {prediction:,.1f}; later observed {observed:,.1f}")
    print("Historical benchmark only: the availability gap is an assumption, "
          "and past source revisions may differ from today's saved files.")


if __name__ == "__main__":
    main()
