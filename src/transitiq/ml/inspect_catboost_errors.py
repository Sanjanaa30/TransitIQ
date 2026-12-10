"""Inspect the saved CatBoost model by station and busy-hour period.

Rebuild July–October 2026 test features from approved Silver data. The saved
model is loaded locally; it is not retrained or published.
"""

import argparse
from collections import defaultdict
import csv
from datetime import datetime, timedelta
import hashlib
import json
import os
from pathlib import Path

import boto3
from catboost import CatBoostRegressor, Pool
import numpy as np

from src.transitiq.ml.compare_catboost import frame, monthly_rows
from src.transitiq.ml.compare_stationwide_features import next_month
from src.transitiq.ml.inspect_hourly_coverage import months_between
from src.transitiq.ml.screen_all_stations import read_month
from src.transitiq.ml.train_stationwide_model import GAP_DAYS, LOOKBACK_DAYS


TEST_MONTHS = ("2026-07", "2026-08", "2026-09", "2026-10")
EXPECTED_HOURS = 2_952  # July–October 2026 has 123 calendar days.


def error_totals(actual, baseline, predicted, mask):
    """Return observed entries and both absolute-error sums for one group."""
    return (float(actual[mask].sum(dtype=np.float64)),
            float(np.abs(actual[mask] - baseline[mask]).sum(dtype=np.float64)),
            float(np.abs(actual[mask] - predicted[mask]).sum(dtype=np.float64)),
            int(np.count_nonzero(mask)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bucket", default=os.getenv("TRANSITIQ_S3_BUCKET"))
    parser.add_argument("--profile", default=os.getenv("AWS_PROFILE", "transitiq"))
    parser.add_argument("--region", default=os.getenv("AWS_REGION", "us-east-1"))
    args = parser.parse_args()
    if not args.bucket:
        parser.error("Provide the S3 bucket")

    output = Path("outputs/ml")
    report = json.loads((output / "catboost_expanding_2026_report.json").read_text(
        encoding="utf-8"))
    if (report.get("status") != "historical_catboost_comparison"
            or report.get("saved_model_trained_through") != "2026-06"):
        raise ValueError("Expected the approved expanding-split CatBoost report")
    model_path = output / "catboost_expanding_trained_through_2026-06.cbm"
    model = CatBoostRegressor()
    model.load_model(str(model_path))

    session = boto3.Session(profile_name=args.profile, region_name=args.region)
    s3, glue = session.client("s3"), session.client("glue")
    history = defaultdict(list)
    by_station = defaultdict(lambda: [0.0, 0.0, 0.0, 0])
    by_period = defaultdict(lambda: [0.0, 0.0, 0.0, 0])

    for month in months_between("2026-04", TEST_MONTHS[-1]):
        saved, set_id = read_month(s3, glue, args.bucket, month)
        if set_id != report["source_sets"].get(month):
            raise ValueError(f"Approved input changed since the model comparison: {month}")
        current = {}
        for station, rows in saved.items():
            converted = sorted((datetime.fromisoformat(hour), float(value))
                               for hour, value in rows)
            if len({hour for hour, _ in converted}) != len(converted):
                raise ValueError(f"Repeated local hour: {station}, {month}")
            current[station] = converted
            history[station].extend(converted)

        if month in TEST_MONTHS:
            x, stations, baseline, actual = monthly_rows(month, current, history)
            residual = model.predict(Pool(frame(x, stations),
                                          cat_features=["station_id"]))
            predicted = np.maximum(0, np.expm1(np.log1p(baseline) + residual))
            month_totals = error_totals(actual, baseline, predicted,
                                        np.ones(len(actual), dtype=bool))
            expected = report["months"][month]
            if (month_totals[3] != expected["scored_hours"]
                    or abs(month_totals[1] - expected["baseline_absolute_error"]) > 0.01
                    or abs(month_totals[2] - expected["model_absolute_error"]) > 0.01):
                raise ValueError(f"Saved model does not reproduce {month} test results")

            for station in np.unique(stations):
                mask = stations == station
                values = error_totals(actual, baseline, predicted, mask)
                totals = by_station[int(station)]
                for index, value in enumerate(values):
                    totals[index] += value

            weekday = x[:, 0] < 5
            hour = x[:, 1]
            morning = weekday & (hour >= 7) & (hour <= 9)
            evening = weekday & (hour >= 16) & (hour <= 19)
            masks = {
                "weekday_morning_07_to_09": morning,
                "weekday_evening_16_to_19": evening,
                "other_hours": ~(morning | evening),
                "listed_federal_holidays": x[:, 5] > 0,
            }
            for name, mask in masks.items():
                values = error_totals(actual, baseline, predicted, mask)
                totals = by_period[name]
                for index, value in enumerate(values):
                    totals[index] += value
            print(f"Reproduced {month}: {len(actual):,} scored hours")

        keep_from = next_month(month) - timedelta(days=LOOKBACK_DAYS + GAP_DAYS)
        for station in list(history):
            history[station] = [(hour, value) for hour, value in history[station]
                                if hour.date() >= keep_from]
        print(f"Approved {month}: set {set_id}")

    station_rows = []
    for station, (entries, baseline_error, model_error, hours) in sorted(by_station.items()):
        station_rows.append({
            "station_complex_id": station,
            "scored_hours": int(hours),
            "scored_hour_pct": round(100 * hours / EXPECTED_HOURS, 2),
            "baseline_wape_pct": round(100 * baseline_error / entries, 2) if entries else "",
            "catboost_wape_pct": round(100 * model_error / entries, 2) if entries else "",
            "model_better": bool(model_error < baseline_error),
        })
    period_rows = {}
    for name, (entries, baseline_error, model_error, hours) in by_period.items():
        period_rows[name] = {
            "scored_hours": int(hours),
            "baseline_wape_pct": round(100 * baseline_error / entries, 2) if entries else None,
            "catboost_wape_pct": round(100 * model_error / entries, 2) if entries else None,
        }

    output.mkdir(parents=True, exist_ok=True)
    csv_path = output / "catboost_station_errors_2026-07_to_2026-10.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=station_rows[0].keys())
        writer.writeheader()
        writer.writerows(station_rows)
    summary = {
        "status": "historical_catboost_error_review",
        "test_months": list(TEST_MONTHS),
        "model_sha256": hashlib.sha256(model_path.read_bytes()).hexdigest(),
        "source_sets": {month: report["source_sets"][month]
                        for month in months_between("2026-04", TEST_MONTHS[-1])},
        "stations_scored": len(station_rows),
        "stations_model_better": sum(row["model_better"] for row in station_rows),
        "periods": period_rows,
        "note": ("Only scored observed hours appear. Morning and evening are fixed "
                 "analysis windows; holidays may overlap these windows. The saved "
                 "model was trained through June 2026."),
    }
    summary_path = output / "catboost_error_review_2026-07_to_2026-10.json"
    summary_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(f"\nPASS: {len(station_rows)} stations reviewed; "
          f"CatBoost improved {summary['stations_model_better']}")
    for name, row in period_rows.items():
        print(f"{name}: baseline {row['baseline_wape_pct']}%; "
              f"CatBoost {row['catboost_wape_pct']}%")
    print(f"Station report: {csv_path.resolve()}")
    print(f"Summary: {summary_path.resolve()}")
    print("Historical error review only; no S3 write or model retraining.")


if __name__ == "__main__":
    main()
