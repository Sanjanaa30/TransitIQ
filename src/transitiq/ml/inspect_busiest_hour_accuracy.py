"""Check whether CatBoost picks the right busiest hours on past complete days."""

import argparse
from collections import defaultdict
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
from src.transitiq.ml.train_stationwide_model import GAP_DAYS, LOOKBACK_DAYS, station_weeks
from src.transitiq.ml.compare_stationwide_features import enhanced_features


def score_periods(labels, actual, baseline, model_values, *, days):
    """Compare top hours only when an entire day or seven-day window was scored."""
    periods = defaultdict(list)
    for index, (station, hour) in enumerate(labels):
        period = hour.date() if days == 1 else (hour.day - 1) // 7
        periods[(station, period)].append(index)
    totals = {name: {"exact_busiest_hour": 0, "actual_busiest_in_predicted_top_3": 0,
                     "top_3_hours_matched": 0}
              for name in ("baseline", "catboost")}
    complete = 0
    for indices in periods.values():
        if len(indices) != 24 * days or len({labels[i][1] for i in indices}) != 24 * days:
            continue
        complete += 1
        actual_rank = sorted(indices, key=lambda i: (-actual[i], labels[i][1]))
        for name, values in (("baseline", baseline), ("catboost", model_values)):
            predicted_rank = sorted(indices, key=lambda i: (-values[i], labels[i][1]))
            row = totals[name]
            row["exact_busiest_hour"] += predicted_rank[0] == actual_rank[0]
            row["actual_busiest_in_predicted_top_3"] += actual_rank[0] in predicted_rank[:3]
            row["top_3_hours_matched"] += len(set(actual_rank[:3]) & set(predicted_rank[:3]))
    if not complete:
        raise ValueError("No complete station periods could be ranked")
    return {"complete_station_periods": complete,
            "excluded_incomplete_station_periods": len(periods) - complete,
            "methods": {name: {**row,
                               "exact_busiest_hour_pct": round(100 * row["exact_busiest_hour"] / complete, 2),
                               "actual_busiest_in_predicted_top_3_pct": round(
                                   100 * row["actual_busiest_in_predicted_top_3"] / complete, 2),
                               "top_3_overlap_pct": round(
                                   100 * row["top_3_hours_matched"] / (3 * complete), 2)}
                        for name, row in totals.items()}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bucket", default=os.getenv("TRANSITIQ_S3_BUCKET"))
    parser.add_argument("--profile", default=os.getenv("AWS_PROFILE", "transitiq"))
    parser.add_argument("--region", default=os.getenv("AWS_REGION", "us-east-1"))
    args = parser.parse_args()
    if not args.bucket:
        parser.error("Pass --bucket")

    folder = Path("outputs/ml")
    model_path = folder / "catboost_expanding_trained_through_2026-06.cbm"
    review = json.loads((folder / "catboost_error_review_2026-07_to_2026-10.json").read_text(encoding="utf-8"))
    report = json.loads((folder / "catboost_expanding_2026_report.json").read_text(encoding="utf-8"))
    model_hash = hashlib.sha256(model_path.read_bytes()).hexdigest()
    if (review.get("status") != "historical_catboost_error_review"
            or report.get("saved_model_trained_through") != "2026-06"
            or review.get("model_sha256") != model_hash):
        raise ValueError("Saved CatBoost model does not match its earlier review")
    model = CatBoostRegressor()
    model.load_model(str(model_path))

    session = boto3.Session(profile_name=args.profile, region_name=args.region)
    s3, glue = session.client("s3"), session.client("glue")
    history = defaultdict(list)
    monthly = {}
    for month in months_between("2026-04", "2026-10"):
        saved, set_id = read_month(s3, glue, args.bucket, month)
        if set_id != report["source_sets"].get(month):
            raise ValueError(f"Approved source set changed for {month}")
        current = {}
        for station, rows in saved.items():
            converted = sorted((datetime.fromisoformat(hour), float(value)) for hour, value in rows)
            if len({hour for hour, _ in converted}) != len(converted):
                raise ValueError(f"Repeated local hour for complex {station} in {month}")
            current[station] = converted
            history[station].extend(converted)
        if month >= "2026-07":
            x, stations, baseline, actual = monthly_rows(month, current, history)
            labels = [(station, hour) for station, hour, _, _, _ in station_weeks(
                month, current, history, enhanced_features)]
            if len(labels) != len(actual) or any(int(station) != int(stations[i])
                                                 for i, (station, _) in enumerate(labels)):
                raise ValueError(f"Scored station-hour labels differ in {month}")
            residual = model.predict(Pool(frame(x, stations), cat_features=["station_id"]))
            predicted = np.maximum(0, np.expm1(np.log1p(baseline) + residual))
            expected = report["months"][month]
            if (len(actual) != expected["scored_hours"]
                    or abs(float(np.abs(actual - baseline).sum(dtype=np.float64))
                           - expected["baseline_absolute_error"]) > 0.01
                    or abs(float(np.abs(actual - predicted).sum(dtype=np.float64))
                           - expected["model_absolute_error"]) > 0.01):
                raise ValueError(f"CatBoost predictions do not reproduce {month} review")
            monthly[month] = {
                "daily": score_periods(labels, actual, baseline, predicted, days=1),
                "seven_day": score_periods(labels, actual, baseline, predicted, days=7),
            }
            print(f"{month}: {monthly[month]['daily']['complete_station_periods']:,} "
                  f"complete station-days; "
                  f"{monthly[month]['seven_day']['complete_station_periods']:,} "
                  "complete seven-day station windows")
        keep_from = next_month(month) - timedelta(days=LOOKBACK_DAYS + GAP_DAYS)
        for station in list(history):
            history[station] = [(hour, value) for hour, value in history[station]
                                if hour.date() >= keep_from]

    overall = {}
    for period in ("daily", "seven_day"):
        count = sum(row[period]["complete_station_periods"] for row in monthly.values())
        methods = {}
        for name in ("baseline", "catboost"):
            exact = sum(row[period]["methods"][name]["exact_busiest_hour"] for row in monthly.values())
            top = sum(row[period]["methods"][name]["actual_busiest_in_predicted_top_3"] for row in monthly.values())
            overlap = sum(row[period]["methods"][name]["top_3_hours_matched"] for row in monthly.values())
            methods[name] = {"exact_busiest_hour_pct": round(100 * exact / count, 2),
                             "actual_busiest_in_predicted_top_3_pct": round(100 * top / count, 2),
                             "top_3_overlap_pct": round(100 * overlap / (3 * count), 2)}
        overall[period] = {"complete_station_periods": count, "methods": methods}
    result = {"status": "historical_busiest_hour_review", "test_months": list(monthly),
              "monthly": monthly, "overall": overall,
              "model_sha256": model_hash,
              "source_sets": {month: report["source_sets"][month]
                              for month in months_between("2026-04", "2026-10")},
              "note": "The model was trained through June. Only complete past days and seven-day windows within a test month are ranked. Ties use the earliest hour. These are historical results, not a guarantee about future busiest hours."}
    path = folder / "busiest_hour_review_2026-07_to_2026-10.json"
    path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    for period, result in overall.items():
        print(f"PASS: {result['complete_station_periods']:,} complete {period} station periods")
        for name, values in result["methods"].items():
            print(f"{name}: exact busiest hour {values['exact_busiest_hour_pct']}%; "
                  f"actual busiest in predicted top 3 {values['actual_busiest_in_predicted_top_3_pct']}%; "
                  f"top-3 overlap {values['top_3_overlap_pct']}%")
    print(f"Local review: {path.resolve()}; no S3 write")


if __name__ == "__main__":
    main()
