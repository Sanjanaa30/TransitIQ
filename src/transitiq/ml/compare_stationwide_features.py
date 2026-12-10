"""Compare a holiday and recent-trend model with the hourly baseline.

Fit on approved January–June 2026 hours and score July–October 2026.
Only hours available before each forecast week become model inputs.
"""

import argparse
from collections import defaultdict
from datetime import date, datetime, timedelta
import json
import math
import os
from pathlib import Path
from statistics import median

import boto3
import joblib
import numpy as np
from sklearn.ensemble import HistGradientBoostingRegressor

from src.transitiq.ml.compare_holiday_baseline import HOLIDAYS
from src.transitiq.ml.inspect_hourly_coverage import months_between
from src.transitiq.ml.screen_all_stations import read_month
from src.transitiq.ml.train_stationwide_model import (
    GAP_DAYS, LOOKBACK_DAYS, features, station_weeks,
)


TRAIN_END = "2026-06"
TEST_MONTHS = ("2026-07", "2026-08", "2026-09", "2026-10")


def enhanced_features(hour, baseline, sample_count, samples):
    """Add a known holiday and the change in earlier matching hours."""
    midpoint = len(samples) // 2
    older = median(samples[:midpoint])
    newer = median(samples[midpoint:])
    recent_change = math.log1p(newer) - math.log1p(older)
    return features(hour, baseline, sample_count) + [
        float(hour.date() in HOLIDAYS), recent_change,
    ]


def next_month(month):
    first = date.fromisoformat(month + "-01")
    return date(first.year + (first.month == 12), first.month % 12 + 1, 1)


def score_month(model, rows):
    """Evaluate the same observed hours for both methods."""
    if not rows:
        raise ValueError("No eligible station-hours in test month")
    x = np.asarray([row[2] for row in rows], dtype=np.float32)
    residual = model.predict(x)
    actual = np.asarray([row[4] for row in rows], dtype=np.float64)
    baseline = np.asarray([row[3] for row in rows], dtype=np.float64)
    predicted = np.maximum(0, np.expm1(np.log1p(baseline) + residual))
    by_station = defaultdict(lambda: [0.0, 0.0, 0.0, 0])
    for (station, _, _, _, _), truth, usual, fitted in zip(
            rows, actual, baseline, predicted):
        scores = by_station[station]
        scores[0] += truth
        scores[1] += abs(truth - usual)
        scores[2] += abs(truth - fitted)
        scores[3] += 1
    total = float(actual.sum())
    baseline_error = float(np.abs(actual - baseline).sum())
    model_error = float(np.abs(actual - predicted).sum())
    return {
        "scored_hours": len(rows),
        "scored_complexes": len(by_station),
        "observed_entries": total,
        "baseline_absolute_error": baseline_error,
        "model_absolute_error": model_error,
        "baseline_wape_pct": round(100 * baseline_error / total, 2),
        "model_wape_pct": round(100 * model_error / total, 2),
        "complexes_model_improved": int(sum(
            value[2] < value[1] for value in by_station.values())),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bucket", default=os.getenv("TRANSITIQ_S3_BUCKET"))
    parser.add_argument("--profile", default=os.getenv("AWS_PROFILE", "transitiq"))
    parser.add_argument("--region", default=os.getenv("AWS_REGION", "us-east-1"))
    args = parser.parse_args()
    if not args.bucket:
        parser.error("Provide the S3 bucket")

    session = boto3.Session(profile_name=args.profile, region_name=args.region)
    s3, glue = session.client("s3"), session.client("glue")
    history = defaultdict(list)
    source_sets = {}
    capacity = 500_000
    training_x = np.empty((capacity, 7), dtype=np.float32)
    training_y = np.empty(capacity, dtype=np.float32)
    count = 0
    month_results = {}
    model = None

    for month in months_between("2025-10", TEST_MONTHS[-1]):
        saved, set_id = read_month(s3, glue, args.bucket, month)
        source_sets[month] = set_id
        current = {}
        for station, rows in saved.items():
            converted = sorted((datetime.fromisoformat(label), float(value))
                               for label, value in rows)
            if len({hour for hour, _ in converted}) != len(converted):
                raise ValueError(f"Repeated local hour: {station}, {month}")
            current[station] = converted
            history[station].extend(converted)

        if "2026-01" <= month <= TRAIN_END:
            for _, _, row, baseline, actual in station_weeks(
                    month, current, history, enhanced_features):
                if count == capacity:
                    larger_x = np.empty((capacity * 2, 7), dtype=np.float32)
                    larger_y = np.empty(capacity * 2, dtype=np.float32)
                    larger_x[:count] = training_x
                    larger_y[:count] = training_y
                    training_x, training_y = larger_x, larger_y
                    capacity *= 2
                training_x[count] = row
                training_y[count] = math.log1p(actual) - math.log1p(baseline)
                count += 1
        elif month == TEST_MONTHS[0]:
            if count < 10_000:
                raise ValueError("Insufficient January–June training hours")
            model = HistGradientBoostingRegressor(
                max_iter=100, max_leaf_nodes=31, min_samples_leaf=100,
                learning_rate=0.05, l2_regularization=1.0,
                early_stopping=True, random_state=42,
            )
            model.fit(training_x[:count], training_y[:count])
            del training_x, training_y
        if month in TEST_MONTHS:
            matched = list(station_weeks(month, current, history, enhanced_features))
            month_results[month] = score_month(model, matched)
            result = month_results[month]
            print(f"{month}: {result['scored_hours']:,} matched hours; "
                  f"baseline WAPE {result['baseline_wape_pct']:.2f}%; "
                  f"enhanced WAPE {result['model_wape_pct']:.2f}%")
            del matched

        keep_from = next_month(month) - timedelta(days=LOOKBACK_DAYS + GAP_DAYS)
        for station in list(history):
            history[station] = [(hour, value) for hour, value in history[station]
                                if hour.date() >= keep_from]
        print(f"Approved {month}: {len(saved)} complexes; set {set_id}")

    total = sum(result["observed_entries"] for result in month_results.values())
    baseline_error = sum(result["baseline_absolute_error"]
                         for result in month_results.values())
    model_error = sum(result["model_absolute_error"]
                      for result in month_results.values())
    report = {
        "status": "historical_model_comparison",
        "train_period": ["2026-01", TRAIN_END],
        "test_period": list(TEST_MONTHS),
        "fitted_training_rows": count,
        "assumed_availability_gap_days": GAP_DAYS,
        "lookback_days": LOOKBACK_DAYS,
        "features": ["weekday", "hour", "month", "log_baseline",
                     "matching_sample_count", "known_federal_holiday",
                     "recent_matching_hour_change"],
        "source_sets": source_sets,
        "months": month_results,
        "overall_baseline_wape_pct": round(100 * baseline_error / total, 2),
        "overall_model_wape_pct": round(100 * model_error / total, 2),
        "note": ("Held-out July–October months use the same scored hours for both "
                 "methods. The model was fit only through June. Source revisions "
                 "are current saved versions; the availability gap is assumed."),
    }
    output = Path("outputs/ml")
    output.mkdir(parents=True, exist_ok=True)
    report_path = output / "stationwide_features_2026-07_to_2026-10_report.json"
    model_path = output / "stationwide_features_2026-07_to_2026-10.joblib"
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    joblib.dump(model, model_path)
    print(f"\nPASS: trained on {count:,} eligible January–June hours")
    print(f"July–October baseline WAPE: {report['overall_baseline_wape_pct']:.2f}%; "
          f"enhanced model WAPE: {report['overall_model_wape_pct']:.2f}%")
    print(f"Local report: {report_path.resolve()}")
    print(f"Local model: {model_path.resolve()}")
    print("Historical comparison only; published forecasts still use the baseline.")


if __name__ == "__main__":
    main()
