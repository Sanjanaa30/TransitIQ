"""Fit the reviewed CatBoost candidate on all eligible 2025–October 2026 hours.

The expanding-split evaluation must pass before this refit. This saves a local
model for a future forecast builder; it does not publish predictions.
"""

import argparse
from collections import defaultdict
from datetime import datetime, timedelta
import hashlib
import json
import os
from pathlib import Path

import boto3

from src.transitiq.ml.compare_catboost import fit_model, monthly_rows
from src.transitiq.ml.compare_stationwide_features import next_month
from src.transitiq.ml.inspect_hourly_coverage import months_between
from src.transitiq.ml.screen_all_stations import read_month
from src.transitiq.ml.train_stationwide_model import GAP_DAYS, LOOKBACK_DAYS


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bucket", default=os.getenv("TRANSITIQ_S3_BUCKET"))
    parser.add_argument("--profile", default=os.getenv("AWS_PROFILE", "transitiq"))
    parser.add_argument("--region", default=os.getenv("AWS_REGION", "us-east-1"))
    args = parser.parse_args()
    if not args.bucket:
        parser.error("Provide the S3 bucket")

    output = Path("outputs/ml")
    comparison = json.loads((output / "catboost_expanding_2026_report.json").read_text(
        encoding="utf-8"))
    review = json.loads((output / "catboost_error_review_2026-07_to_2026-10.json").read_text(
        encoding="utf-8"))
    if (comparison.get("status") != "historical_catboost_comparison"
            or comparison.get("overall_catboost_wape_pct") >= comparison.get("overall_baseline_wape_pct")
            or review.get("status") != "historical_catboost_error_review"
            or review.get("stations_model_better", 0) < 300):
        raise ValueError("The saved historical comparison and station review do not approve a refit")

    session = boto3.Session(profile_name=args.profile, region_name=args.region)
    s3, glue = session.client("s3"), session.client("glue")
    history = defaultdict(list)
    chunks = []
    sets = {}
    stations = set()
    for month in months_between("2025-01", "2026-10"):
        saved, set_id = read_month(s3, glue, args.bucket, month)
        if set_id != comparison["source_sets"].get(month):
            raise ValueError(f"Approved input changed since the evaluation: {month}")
        sets[month] = set_id
        stations.update(saved)
        current = {}
        for station, rows in saved.items():
            converted = sorted((datetime.fromisoformat(hour), float(value))
                               for hour, value in rows)
            if len({hour for hour, _ in converted}) != len(converted):
                raise ValueError(f"Repeated local hour: {station}, {month}")
            current[station] = converted
            history[station].extend(converted)
        chunks.append(monthly_rows(month, current, history))
        keep_from = next_month(month) - timedelta(days=LOOKBACK_DAYS + GAP_DAYS)
        for station in list(history):
            history[station] = [(hour, value) for hour, value in history[station]
                                if hour.date() >= keep_from]
        print(f"Approved {month}: {len(saved)} complexes; set {set_id}")

    print("Fitting the final local candidate on all eligible hours through October...")
    model, rows = fit_model(chunks)
    output.mkdir(parents=True, exist_ok=True)
    model_path = output / "catboost_candidate_through_2026-10.cbm"
    model.save_model(str(model_path))
    manifest = {
        "status": "local_candidate_not_published",
        "train_period": ["2025-01", "2026-10"],
        "eligible_training_hours": int(rows),
        "source_complexes_seen": len(stations),
        "source_sets": sets,
        "assumed_availability_gap_days": GAP_DAYS,
        "model_file": model_path.name,
        "model_sha256": hashlib.sha256(model_path.read_bytes()).hexdigest(),
        "evaluation_report": "catboost_expanding_2026_report.json",
        "station_review": "catboost_error_review_2026-07_to_2026-10.json",
        "note": ("Refit after held-out historical evaluation. This model has not been "
                 "tested on a later month or used for a published forecast."),
    }
    manifest_path = output / "catboost_candidate_through_2026-10_manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"PASS: refit on {rows:,} eligible hours from {len(stations)} source complexes")
    print(f"Local model: {model_path.resolve()}")
    print(f"Local manifest: {manifest_path.resolve()}")
    print("No S3 write or forecast publication.")


if __name__ == "__main__":
    main()
