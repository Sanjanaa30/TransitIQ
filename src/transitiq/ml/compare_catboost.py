"""Compare CatBoost with the hourly baseline using expanding time splits.

Every approved 2025–October 2026 month is read once. Each test block uses a
model fitted only on earlier observed hours; missing source hours stay missing.
"""

import argparse
from collections import defaultdict
from datetime import datetime, timedelta
import json
import math
import os
from pathlib import Path

import boto3
from catboost import CatBoostRegressor, Pool
import numpy as np
import pandas as pd

from src.transitiq.ml.compare_stationwide_features import enhanced_features, next_month
from src.transitiq.ml.inspect_hourly_coverage import months_between
from src.transitiq.ml.screen_all_stations import read_month
from src.transitiq.ml.train_stationwide_model import GAP_DAYS, LOOKBACK_DAYS, station_weeks


FEATURES = ("weekday", "hour", "month", "log_baseline", "matching_samples",
            "known_holiday", "recent_change")
SPLITS = {
    "2026-01": "2025-12",
    "2026-04": "2026-03",
    "2026-07": "2026-06",
}


def monthly_rows(month, current, history):
    """Build compact arrays from eligible observed station-hours."""
    capacity = sum(len(rows) for rows in current.values())
    x = np.empty((capacity, len(FEATURES)), dtype=np.float32)
    station_ids = np.empty(capacity, dtype=np.int32)
    baseline = np.empty(capacity, dtype=np.float32)
    actual = np.empty(capacity, dtype=np.float32)
    count = 0
    for station, _, row, usual, truth in station_weeks(
            month, current, history, enhanced_features):
        x[count] = row
        station_ids[count] = int(station)
        baseline[count] = usual
        actual[count] = truth
        count += 1
    return x[:count], station_ids[:count], baseline[:count], actual[:count]


def frame(x, station_ids):
    """Tell CatBoost station IDs are categories rather than ordered numbers."""
    data = pd.DataFrame(x, columns=FEATURES)
    data.insert(0, "station_id", pd.Categorical(station_ids))
    return data


def fit_model(chunks):
    """Fit on every eligible row from earlier months, with no sampling."""
    x = np.concatenate([part[0] for part in chunks])
    stations = np.concatenate([part[1] for part in chunks])
    baseline = np.concatenate([part[2] for part in chunks])
    actual = np.concatenate([part[3] for part in chunks])
    if len(x) < 10_000:
        raise ValueError("Not enough earlier station-hours to fit CatBoost")
    residual = np.log1p(actual) - np.log1p(baseline)
    model = CatBoostRegressor(
        iterations=200, depth=6, learning_rate=0.06, l2_leaf_reg=5,
        loss_function="RMSE", random_seed=42, thread_count=4,
        allow_writing_files=False, verbose=50,
    )
    model.fit(Pool(frame(x, stations), label=residual,
                   cat_features=["station_id"]))
    return model, len(x)


def score_month(model, part):
    """Score the same observed hours for CatBoost and the baseline."""
    x, stations, baseline, actual = part
    if not len(x):
        raise ValueError("No eligible station-hours in test month")
    residual = model.predict(Pool(frame(x, stations), cat_features=["station_id"]))
    predicted = np.maximum(0, np.expm1(np.log1p(baseline) + residual))
    usual_error = np.abs(actual - baseline)
    model_error = np.abs(actual - predicted)
    total = float(np.sum(actual, dtype=np.float64))
    unique, group = np.unique(stations, return_inverse=True)
    usual_by_station = np.bincount(group, weights=usual_error)
    model_by_station = np.bincount(group, weights=model_error)
    station_improved = int(np.count_nonzero(model_by_station < usual_by_station))
    return {
        "scored_hours": int(len(x)),
        "scored_complexes": int(len(unique)),
        "complexes_model_improved": station_improved,
        "observed_entries": total,
        "baseline_absolute_error": float(usual_error.sum(dtype=np.float64)),
        "model_absolute_error": float(model_error.sum(dtype=np.float64)),
        "baseline_wape_pct": round(100 * float(usual_error.sum(dtype=np.float64)) / total, 2),
        "catboost_wape_pct": round(100 * float(model_error.sum(dtype=np.float64)) / total, 2),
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
    training = []
    source_sets = {}
    results = {}
    folds = []
    source_complexes = set()
    model = None
    trained_through = None

    for month in months_between("2025-01", "2026-10"):
        saved, set_id = read_month(s3, glue, args.bucket, month)
        source_sets[month] = set_id
        source_complexes.update(saved)
        current = {}
        for station, rows in saved.items():
            converted = sorted((datetime.fromisoformat(hour), float(value))
                               for hour, value in rows)
            if len({hour for hour, _ in converted}) != len(converted):
                raise ValueError(f"Repeated local hour: {station}, {month}")
            current[station] = converted
            history[station].extend(converted)
        part = monthly_rows(month, current, history)

        if month in SPLITS:
            trained_through = SPLITS[month]
            print(f"Fitting CatBoost on all eligible hours through {trained_through}...")
            model, fitted = fit_model(training)
            folds.append({"train_through": trained_through, "train_rows": int(fitted),
                          "test_start": month})
        if month >= "2026-01":
            result = score_month(model, part)
            results[month] = result
            folds[-1]["test_end"] = month
            print(f"{month}: {result['scored_hours']:,} matched hours; "
                  f"baseline WAPE {result['baseline_wape_pct']:.2f}%; "
                  f"CatBoost WAPE {result['catboost_wape_pct']:.2f}%")
        training.append(part)

        keep_from = next_month(month) - timedelta(days=LOOKBACK_DAYS + GAP_DAYS)
        for station in list(history):
            history[station] = [(hour, value) for hour, value in history[station]
                                if hour.date() >= keep_from]
        print(f"Approved {month}: {len(saved)} complexes; set {set_id}")

    total = sum(row["observed_entries"] for row in results.values())
    baseline_error = sum(row["baseline_absolute_error"] for row in results.values())
    model_error = sum(row["model_absolute_error"] for row in results.values())
    for fold in folds:
        tested = [row for month, row in results.items()
                  if fold["test_start"] <= month <= fold["test_end"]]
        entries = sum(row["observed_entries"] for row in tested)
        fold["scored_hours"] = sum(row["scored_hours"] for row in tested)
        fold["baseline_wape_pct"] = round(
            100 * sum(row["baseline_absolute_error"] for row in tested) / entries, 2)
        fold["catboost_wape_pct"] = round(
            100 * sum(row["model_absolute_error"] for row in tested) / entries, 2)
    report = {
        "status": "historical_catboost_comparison",
        "period": ["2025-01", "2026-10"],
        "source_complexes_seen": len(source_complexes),
        "assumed_availability_gap_days": GAP_DAYS,
        "lookback_days": LOOKBACK_DAYS,
        "features": ["station_id"] + list(FEATURES),
        "folds": folds,
        "months": results,
        "overall_baseline_wape_pct": round(100 * baseline_error / total, 2),
        "overall_catboost_wape_pct": round(100 * model_error / total, 2),
        "source_sets": source_sets,
        "saved_model_trained_through": trained_through,
        "note": ("Every scored hour is observed and eligible. Each fold trains only "
                 "on prior months; its test months are held out. The final saved "
                 "model was fit through June 2026, not on July–October. Current "
                 "saved source revisions and a seven-day availability gap are "
                 "assumptions, not historical publication snapshots."),
    }
    output = Path("outputs/ml")
    output.mkdir(parents=True, exist_ok=True)
    report_path = output / "catboost_expanding_2026_report.json"
    model_path = output / "catboost_expanding_trained_through_2026-06.cbm"
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    model.save_model(str(model_path))
    print(f"\nPASS: {len(source_complexes)} source complexes; "
          f"{sum(row['scored_hours'] for row in results.values()):,} matched test hours")
    print(f"January–October baseline WAPE: {report['overall_baseline_wape_pct']:.2f}%; "
          f"CatBoost WAPE: {report['overall_catboost_wape_pct']:.2f}%")
    print(f"Local report: {report_path.resolve()}")
    print(f"Local model: {model_path.resolve()}")
    print("Historical comparison only; published forecasts still use the baseline.")


if __name__ == "__main__":
    main()
