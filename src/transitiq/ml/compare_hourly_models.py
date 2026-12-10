"""Compare two small models with the approved hourly baseline on past weeks.

Each week trains from eight weeks ending before its assumed availability gap.
Only the future hour's weekday, hour, and date are model inputs. No S3 writes.
"""

import argparse
from datetime import date, datetime, timedelta
from decimal import Decimal
import os

import boto3
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.linear_model import Ridge

from src.transitiq.ml.backtest_hourly_baseline import (
    LOOKBACK_DAYS, TEST_DAYS, backtest, scores, validated_local_hours,
)
from src.transitiq.ml.inspect_hourly_coverage import months_between
from src.transitiq.ml.inspect_station_hours import checked_station_rows


def calendar_features(hour: datetime, first_day: date):
    """Describe a known calendar hour without using observed entry counts."""
    weeks_since_start = (hour.date() - first_day).days / 7
    one_hot_hour = [int(hour.weekday() == day and hour.hour == h)
                    for day in range(7) for h in range(24)]
    ridge = one_hot_hour + [weeks_since_start]
    tree = [hour.weekday(), hour.hour, weeks_since_start]
    return ridge, tree


def compare_week(rows, start: date, gap_days: int, test_days=TEST_DAYS):
    """Fit fixed models on the same permitted eight weeks as the baseline."""
    baseline = backtest(rows, start, gap_days, test_days)
    training_end = start - timedelta(days=gap_days)
    training_start = training_end - timedelta(days=LOOKBACK_DAYS)

    train = []
    seen = set()
    for row in rows:
        hour = datetime.fromisoformat(row["local_hour"])
        if training_start <= hour.date() < training_end:
            if hour in seen or row["entry_estimate"] is None or row["entry_estimate"] < 0:
                raise ValueError(f"Repeated or invalid training hour: {hour}")
            seen.add(hour)
            train.append((hour, float(row["entry_estimate"])))
    validated_local_hours(seen, training_start, LOOKBACK_DAYS)

    ridge_x, tree_x, targets = [], [], []
    for hour, estimate in train:
        ridge_row, tree_row = calendar_features(hour, training_start)
        ridge_x.append(ridge_row)
        tree_x.append(tree_row)
        targets.append(estimate)

    # Keep these settings fixed when comparing across test periods.
    models = {
        "Ridge": (Ridge(alpha=1.0), ridge_x, 0),
        "Histogram boosting": (
            HistGradientBoostingRegressor(max_iter=100, max_leaf_nodes=15,
                                          min_samples_leaf=20, l2_regularization=1.0,
                                          early_stopping=False, random_state=0),
            tree_x, 1),
    }
    outcomes = {"Baseline": baseline}
    for name, (model, training_x, feature_index) in models.items():
        model.fit(training_x, targets)
        future_x = [calendar_features(hour, training_start)[feature_index]
                    for hour, _, _ in baseline]
        estimates = model.predict(future_x)
        outcomes[name] = [(hour, Decimal(str(max(0.0, float(prediction)))), actual)
                          for (hour, _, actual), prediction in zip(baseline, estimates)]
    return outcomes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--station", required=True, help="Subway station-complex ID")
    parser.add_argument("--test-start", required=True, help="First date of a past test week")
    parser.add_argument("--test-weeks", type=int,
                        help="Consecutive seven-day periods to score (default: 4)")
    parser.add_argument("--test-end-exclusive",
                        help="Optional final date, YYYY-MM-DD; includes a shorter last period")
    parser.add_argument("--availability-gap-days", type=int, default=7)
    parser.add_argument("--bucket", default=os.getenv("TRANSITIQ_S3_BUCKET"))
    parser.add_argument("--profile", default=os.getenv("AWS_PROFILE", "transitiq"))
    parser.add_argument("--region", default=os.getenv("AWS_REGION", "us-east-1"))
    args = parser.parse_args()
    if not args.bucket or not args.station.isdecimal():
        parser.error("Provide the bucket and a numeric station-complex ID")
    if args.test_weeks is not None and args.test_end_exclusive:
        parser.error("Use either --test-weeks or --test-end-exclusive")
    if (args.test_weeks is not None and args.test_weeks < 1) or args.availability_gap_days < 0:
        parser.error("Test weeks must be positive and availability gap cannot be negative")
    start = date.fromisoformat(args.test_start)
    end = (date.fromisoformat(args.test_end_exclusive) if args.test_end_exclusive
           else start + timedelta(days=TEST_DAYS * (args.test_weeks or 4)))
    if end <= start or end > date.today():
        parser.error("The test period must be positive and entirely in the past")
    last_day = end - timedelta(days=1)

    first_training_day = start - timedelta(days=LOOKBACK_DAYS + args.availability_gap_days)
    months = months_between(first_training_day.strftime("%Y-%m"),
                            last_day.strftime("%Y-%m"))
    session = boto3.Session(profile_name=args.profile, region_name=args.region)
    s3, glue = session.client("s3"), session.client("glue")
    rows = []
    for month in months:
        selected, set_id = checked_station_rows(s3, glue, args.bucket, month, args.station)
        rows.extend(selected)
        print(f"Approved input: {month}; {len(selected):,} station-hours; set {set_id}")

    all_outcomes = {"Baseline": [], "Ridge": [], "Histogram boosting": []}
    week_start = start
    week = 0
    while week_start < end:
        days = min(TEST_DAYS, (end - week_start).days)
        outcomes = compare_week(rows, week_start, args.availability_gap_days, days)
        print(f"\nWeek {week + 1}: {week_start} through "
              f"{week_start + timedelta(days=days - 1)}")
        for name, predictions in outcomes.items():
            all_outcomes[name].extend(predictions)
            mae, wape = scores([(prediction, actual) for _, prediction, actual in predictions])
            print(f"  {name}: MAE {mae:,.1f}; WAPE {wape:.1f}%")
        week_start += timedelta(days=TEST_DAYS)
        week += 1

    print(f"\nPASS: {args.station}; {start} through {last_day}; "
          f"{len(all_outcomes['Baseline'])} matched hours; "
          f"{args.availability_gap_days}-day assumed availability gap")
    print("Monthly WAPE (%):")
    for month in months_between(start.strftime("%Y-%m"), last_day.strftime("%Y-%m")):
        parts = []
        for name, predictions in all_outcomes.items():
            pairs = [(prediction, actual) for hour, prediction, actual in predictions
                     if hour.strftime("%Y-%m") == month]
            _, wape = scores(pairs)
            parts.append(f"{name} {wape:.1f}")
        print(f"  {month}: {'; '.join(parts)}")
    for name, predictions in all_outcomes.items():
        mae, wape = scores([(prediction, actual) for _, prediction, actual in predictions])
        print(f"{name} overall: MAE {mae:,.1f}; WAPE {wape:.1f}%")
    print("Historical comparison only. The assumed gap and current source revision "
          "do not reproduce exact past publication snapshots.")


if __name__ == "__main__":
    main()
