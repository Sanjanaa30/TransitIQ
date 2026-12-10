"""Train one shared hourly model across Subway complexes and test October 2026.

Approved compact Silver station-hours are the input. Missing hours stay missing.
The model and evaluation are saved locally for review; nothing is published.
"""

import argparse
from collections import defaultdict
from datetime import date, datetime, timedelta
import json
import math
import os
from pathlib import Path
import random
from statistics import median

import boto3
import joblib
import numpy as np
from sklearn.ensemble import HistGradientBoostingRegressor

from src.transitiq.ml.inspect_hourly_coverage import months_between
from src.transitiq.ml.screen_all_stations import read_month


TEST_MONTH = "2026-10"
TEST_START = date(2026, 10, 1)
TEST_END = date(2026, 11, 1)
LOOKBACK_DAYS = 56
GAP_DAYS = 7


def features(hour: datetime, baseline: float, sample_count: int,
             samples=None) -> list[float]:
    """Use calendar information and an earlier-only station baseline."""
    return [hour.weekday(), hour.hour, hour.month,
            math.log1p(baseline), sample_count]


def station_weeks(month: str, current: dict, history: dict, feature_fn=features):
    """Yield observed targets with a baseline fixed before each test week."""
    first = date.fromisoformat(month + "-01")
    end = date(first.year + (first.month == 12), first.month % 12 + 1, 1)
    week_start = first
    while week_start < end:
        week_end = min(week_start + timedelta(days=7), end)
        cutoff = week_start - timedelta(days=GAP_DAYS)
        earliest = cutoff - timedelta(days=LOOKBACK_DAYS)
        for station, targets in current.items():
            earlier = defaultdict(list)
            for hour, value in history[station]:
                if earliest <= hour.date() < cutoff:
                    earlier[(hour.weekday(), hour.hour)].append(value)
            for hour, actual in targets:
                if not week_start <= hour.date() < week_end:
                    continue
                samples = earlier[(hour.weekday(), hour.hour)]
                if len(samples) < 4:
                    continue
                baseline = float(median(samples))
                yield station, hour, feature_fn(hour, baseline, len(samples), samples), baseline, actual
        week_start = week_end


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bucket", default=os.getenv("TRANSITIQ_S3_BUCKET"))
    parser.add_argument("--profile", default=os.getenv("AWS_PROFILE", "transitiq"))
    parser.add_argument("--region", default=os.getenv("AWS_REGION", "us-east-1"))
    parser.add_argument("--max-training-rows", type=int, default=400_000)
    parser.add_argument("--all-training-rows", action="store_true",
                        help="Fit on every eligible January-September station-hour")
    args = parser.parse_args()
    if not args.bucket or args.max_training_rows < 10_000:
        parser.error("Provide a bucket and at least 10,000 training rows")

    session = boto3.Session(profile_name=args.profile, region_name=args.region)
    s3, glue = session.client("s3"), session.client("glue")
    source_sets = {}
    history = defaultdict(list)
    if args.all_training_rows:
        capacity = 500_000
        training_x = np.empty((capacity, 5), dtype=np.float32)
        training_y = np.empty(capacity, dtype=np.float32)
        fitted_rows = 0
    else:
        training_x, training_y = [], []
    test_x, test_base, test_y, test_station = [], [], [], []
    train_candidates = 0
    train_stations = set()
    all_stations_seen = set()
    rng = random.Random(42)
    test_observed = defaultdict(int)

    for month in months_between("2025-10", TEST_MONTH):
        saved, set_id = read_month(s3, glue, args.bucket, month)
        all_stations_seen.update(saved)
        source_sets[month] = set_id
        current = {}
        for station, rows in saved.items():
            converted = sorted((datetime.fromisoformat(label), float(estimate))
                               for label, estimate in rows)
            if len({hour for hour, _ in converted}) != len(converted):
                raise ValueError(f"Repeated hour for complex {station} in {month}")
            current[station] = converted
            history[station].extend(converted)
            if month == TEST_MONTH:
                test_observed[station] = len(converted)

        for station, _, row, baseline, actual in station_weeks(month, current, history):
            if month == TEST_MONTH:
                test_x.append(row)
                test_base.append(baseline)
                test_y.append(actual)
                test_station.append(station)
            elif month >= "2026-01":
                train_candidates += 1
                train_stations.add(station)
                residual = math.log1p(actual) - math.log1p(baseline)
                if args.all_training_rows:
                    if fitted_rows == capacity:
                        larger_x = np.empty((capacity * 2, 5), dtype=np.float32)
                        larger_y = np.empty(capacity * 2, dtype=np.float32)
                        larger_x[:fitted_rows] = training_x[:fitted_rows]
                        larger_y[:fitted_rows] = training_y[:fitted_rows]
                        training_x, training_y = larger_x, larger_y
                        capacity *= 2
                    training_x[fitted_rows] = row
                    training_y[fitted_rows] = residual
                    fitted_rows += 1
                elif len(training_x) < args.max_training_rows:
                    training_x.append(row)
                    training_y.append(residual)
                else:
                    slot = rng.randrange(train_candidates)
                    if slot < args.max_training_rows:
                        training_x[slot] = row
                        training_y[slot] = residual

        next_first = date.fromisoformat(month + "-01")
        next_first = date(next_first.year + (next_first.month == 12),
                          next_first.month % 12 + 1, 1)
        keep_from = next_first - timedelta(days=LOOKBACK_DAYS + GAP_DAYS)
        for station in list(history):
            history[station] = [(hour, value) for hour, value in history[station]
                                if hour.date() >= keep_from]
        print(f"Approved {month}: {len(saved)} complexes; set {set_id}")

    fitted_rows = fitted_rows if args.all_training_rows else len(training_x)
    if fitted_rows < 10_000 or not test_x:
        raise ValueError("Insufficient historical training or October test rows")
    # Keep the input features, but release month and rolling-history objects before fitting.
    del history, current, saved
    model = HistGradientBoostingRegressor(
        max_iter=100, max_leaf_nodes=31, min_samples_leaf=100,
        learning_rate=0.05, l2_regularization=1.0,
        early_stopping=True, random_state=42,
    )
    fit_x = (training_x[:fitted_rows] if args.all_training_rows
             else np.asarray(training_x, dtype=np.float32))
    fit_y = (training_y[:fitted_rows] if args.all_training_rows
             else np.asarray(training_y, dtype=np.float32))
    model.fit(fit_x, fit_y)
    residuals = model.predict(np.asarray(test_x, dtype=np.float32))
    model_predictions = np.maximum(0, np.expm1(np.log1p(test_base) + residuals))

    by_station = defaultdict(lambda: {"hours": 0, "entries": 0.0,
                                      "baseline_error": 0.0, "model_error": 0.0})
    for station, actual, baseline, predicted in zip(
            test_station, test_y, test_base, model_predictions):
        row = by_station[station]
        row["hours"] += 1
        row["entries"] += actual
        row["baseline_error"] += abs(baseline - actual)
        row["model_error"] += abs(float(predicted) - actual)

    per_station = []
    for station in sorted(set(test_observed) | set(by_station), key=int):
        row = by_station[station]
        total = row["entries"]
        per_station.append({
            "station_complex_id": station,
            "observed_october_hours": test_observed[station],
            "scored_october_hours": row["hours"],
            "expected_october_hours": (TEST_END - TEST_START).days * 24,
            "baseline_wape_pct": round(100 * row["baseline_error"] / total, 2)
            if total else None,
            "model_wape_pct": round(100 * row["model_error"] / total, 2)
            if total else None,
        })
    total_entries = sum(row["entries"] for row in by_station.values())
    baseline_error = sum(row["baseline_error"] for row in by_station.values())
    model_error = sum(row["model_error"] for row in by_station.values())
    improved = sum(row["model_wape_pct"] < row["baseline_wape_pct"]
                   for row in per_station if row["model_wape_pct"] is not None)
    report = {
        "status": "historical_model_comparison",
        "train_period": ["2026-01", "2026-09"],
        "test_period": TEST_MONTH,
        "lookback_days": LOOKBACK_DAYS,
        "assumed_availability_gap_days": GAP_DAYS,
        "training_candidates": train_candidates,
        "training_mode": "all_eligible_rows" if args.all_training_rows else "sampled",
        "source_complexes_seen": len(all_stations_seen),
        "training_complexes": len(train_stations),
        "fitted_training_rows": fitted_rows,
        "tested_hours": len(test_x),
        "tested_complexes": len(by_station),
        "unscored_october_complex_ids": sorted(
            set(test_observed) - set(by_station), key=int),
        "complexes_model_improved": improved,
        "baseline_wape_pct": round(100 * baseline_error / total_entries, 2),
        "model_wape_pct": round(100 * model_error / total_entries, 2),
        "source_sets": source_sets,
        "model": "stationwide_histogram_boosting_residual",
        "note": ("Model sees only earlier station baselines and calendar values. "
                 "Missing target hours are excluded, not set to zero. October "
                 "uses today's approved source revisions, not historical snapshots."),
        "stations": per_station,
    }
    folder = Path("outputs/ml")
    folder.mkdir(parents=True, exist_ok=True)
    suffix = "_all_rows" if args.all_training_rows else ""
    report_path = folder / f"stationwide_model_2026-10{suffix}_report.json"
    model_path = folder / f"stationwide_model_2026-10{suffix}.joblib"
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    joblib.dump(model, model_path)
    print(f"\nPASS: trained on {fitted_rows:,} "
          f"{'all eligible' if args.all_training_rows else 'sampled'} rows from "
          f"{train_candidates:,} eligible observed hours")
    print(f"Considered {len(all_stations_seen)} source complexes; "
          f"{len(train_stations)} contributed eligible training hours")
    print(f"October: {len(test_x):,} scored hours across {len(by_station)} complexes")
    print(f"Baseline WAPE: {report['baseline_wape_pct']:.2f}%; "
          f"shared model WAPE: {report['model_wape_pct']:.2f}%")
    print(f"Model improved {improved} of {len(by_station)} scored complexes")
    print(f"Local report: {report_path.resolve()}")
    print(f"Local model: {model_path.resolve()}")
    print("Historical evaluation only; do not replace the published baseline "
          "until station coverage and model gains are reviewed.")


if __name__ == "__main__":
    main()
