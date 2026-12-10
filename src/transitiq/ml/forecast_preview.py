"""Build a dated seven-day Subway entry forecast from approved station hours.

This uses checked Silver or bounded Bronze station-hours and an eight-week median.
The reviewed CatBoost model can adjust that median. Only a fresh future run
can publish a versioned Gold JSON.
"""

import argparse
from collections import defaultdict
import csv
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
from statistics import median

import boto3
from catboost import CatBoostRegressor, Pool
from dateutil import tz
import numpy as np

from src.transitiq.ml.backtest_hourly_baseline import (
    LOOKBACK_DAYS, expected_local_hours, validated_local_hours,
)
from src.transitiq.ml.inspect_hourly_coverage import months_between
from src.transitiq.ml.screen_all_stations import read_month
from src.transitiq.ingestion.backfill_hourly_month import month_windows, saved_window, window_root
from src.transitiq.ingestion.hourly_aggregates import source_id_for
from src.transitiq.s3_store import put_immutable, read_bytes, split_s3_uri
from src.transitiq.ml.compare_catboost import frame
from src.transitiq.ml.compare_stationwide_features import enhanced_features


NEW_YORK = tz.gettz("America/New_York")

# Initial complexes with nine scored 2026 months and complete October checks.
# These review figures are historical diagnostics, not an accuracy guarantee.
REVIEWED = {
    "611": {"jan_sep_wape_pct": 9.64, "oct_wape_pct": 8.00},
    "607": {"jan_sep_wape_pct": 10.45, "oct_wape_pct": 9.66},
    "612": {"jan_sep_wape_pct": 9.96, "oct_wape_pct": 10.70},
}


def predict_station(rows: list[tuple[str, Decimal]], first: date,
                    gap_days: int, *, min_history: int = 7,
                    min_coverage_pct: float = 100.0) -> list[dict]:
    """Predict each real hour from checked earlier weekday-hour values."""
    training_end = first - timedelta(days=gap_days)
    training_start = training_end - timedelta(days=LOOKBACK_DAYS)
    training = {}
    samples = defaultdict(list)
    for label, estimate in rows:
        hour = datetime.fromisoformat(label)
        if training_start <= hour.date() < training_end:
            if hour in training or estimate is None or estimate < 0:
                raise ValueError(f"Repeated or invalid training hour: {hour}")
            training[hour] = estimate
            samples[(hour.weekday(), hour.hour)].append(estimate)
    expected = set(expected_local_hours(training_start, LOOKBACK_DAYS))
    observed = set(training)
    coverage_pct = len(expected & observed) * 100 / len(expected)
    if min_coverage_pct == 100:
        validated_local_hours(training, training_start, LOOKBACK_DAYS)
    elif coverage_pct < min_coverage_pct:
        raise ValueError(f"Recent training-hour coverage {coverage_pct:.1f}% "
                         f"is below {min_coverage_pct:.1f}%")

    if NEW_YORK is None:
        raise ValueError("America/New_York timezone data is unavailable")
    cursor = datetime.combine(first, time.min, NEW_YORK).astimezone(timezone.utc)
    stop = datetime.combine(first + timedelta(days=7), time.min,
                            NEW_YORK).astimezone(timezone.utc)
    forecast = []
    while cursor < stop:
        local = cursor.astimezone(NEW_YORK)
        history = samples[(local.weekday(), local.hour)]
        if len(history) < min_history or len(history) > 8:
            raise ValueError(f"Only {len(history)} prior matching hours for {local}")
        forecast.append({"utc_hour": cursor.isoformat(),
                         "local_hour": local.isoformat(),
                         "entry_estimate": f"{median(history):.2f}"})
        cursor += timedelta(hours=1)
    return forecast


def expanded_candidates(path: Path) -> tuple[list[str], dict, dict]:
    """Choose preliminary stations from the checked October comparison."""
    body = path.read_bytes()
    report = json.loads(body)
    if (report.get("status") != "historical_model_comparison"
            or report.get("test_period") != "2026-10"
            or report.get("training_mode") != "all_eligible_rows"
            or report.get("source_complexes_seen", 0) < 400):
        raise ValueError("Expected the complete station-wide October report")
    selected = []
    scores = {}
    unavailable = []
    for row in report["stations"]:
        station = row["station_complex_id"]
        coverage = row["scored_october_hours"] / row["expected_october_hours"]
        error = row["baseline_wape_pct"]
        if coverage >= 0.95 and error is not None and error <= 25:
            selected.append(station)
            scores[station] = {"october_baseline_wape_pct": error,
                               "october_scored_hour_pct": round(coverage * 100, 2)}
        else:
            unavailable.append({"station_complex_id": station,
                                "reason": "insufficient October coverage or high baseline error"})
    if not selected:
        raise ValueError("No station meets the preliminary coverage and error marks")
    return selected, scores, {"sha256": hashlib.sha256(body).hexdigest(),
                              "source_sets": report["source_sets"],
                              "coverage_mark_pct": 95,
                              "maximum_october_wape_pct": 25,
                              "unavailable": unavailable}


def catboost_candidates(manifest_path: Path):
    """Choose provisional model stations from the saved four-month review."""
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    review_path = manifest_path.parent / "catboost_error_review_2026-07_to_2026-10.json"
    review = json.loads(review_path.read_text(encoding="utf-8"))
    csv_path = manifest_path.parent / "catboost_station_errors_2026-07_to_2026-10.csv"
    csv_body = csv_path.read_bytes()
    if (manifest.get("status") != "local_candidate_not_published"
            or manifest.get("train_period") != ["2025-01", "2026-10"]
            or review.get("status") != "historical_catboost_error_review"
            or any(manifest["source_sets"].get(month) != set_id
                   for month, set_id in review["source_sets"].items())):
        raise ValueError("CatBoost candidate and station review do not match")
    model_path = manifest_path.parent / manifest["model_file"]
    if hashlib.sha256(model_path.read_bytes()).hexdigest() != manifest["model_sha256"]:
        raise ValueError("Saved CatBoost model differs from its local manifest")
    selected, scores, unavailable = [], {}, []
    rows = list(csv.DictReader(csv_body.decode("utf-8").splitlines()))
    if len(rows) != review["stations_scored"] or len({row["station_complex_id"] for row in rows}) != len(rows):
        raise ValueError("Station review CSV has missing or duplicate complexes")
    for row in rows:
        station = row["station_complex_id"]
        coverage = float(row["scored_hour_pct"])
        error = float(row["catboost_wape_pct"])
        if coverage >= 95 and error <= 20 and row["model_better"] == "True":
            selected.append(station)
            scores[station] = {
                "july_october_catboost_wape_pct": error,
                "july_october_baseline_wape_pct": float(row["baseline_wape_pct"]),
                "july_october_scored_hour_pct": coverage,
            }
        else:
            unavailable.append({"station_complex_id": station,
                                "reason": "low historical coverage, high model error, or baseline performed better"})
    if not selected:
        raise ValueError("No stations meet the provisional CatBoost review marks")
    model = CatBoostRegressor()
    model.load_model(str(model_path))
    eligibility = {"sha256": hashlib.sha256(csv_body).hexdigest(),
                   "source_sets": manifest["source_sets"],
                   "model_sha256": manifest["model_sha256"],
                   "coverage_mark_pct": 95, "maximum_model_wape_pct": 20,
                   "requires_model_better_than_baseline": True}
    return selected, scores, eligibility, unavailable, model


def predict_catboost_station(rows, station, first, gap_days, model):
    """Adjust the checked eight-week baseline using the saved CatBoost model."""
    hourly = predict_station(rows, first, gap_days,
                             min_history=4, min_coverage_pct=95)
    training_end = first - timedelta(days=gap_days)
    training_start = training_end - timedelta(days=LOOKBACK_DAYS)
    samples = defaultdict(list)
    for label, estimate in rows:
        hour = datetime.fromisoformat(label)
        if training_start <= hour.date() < training_end:
            samples[(hour.weekday(), hour.hour)].append((hour, float(estimate)))
    ordered = {key: [value for _, value in sorted(values)]
               for key, values in samples.items()}
    x = []
    baselines = []
    for row in hourly:
        local = datetime.fromisoformat(row["local_hour"])
        baseline = float(row["entry_estimate"])
        earlier = ordered[(local.weekday(), local.hour)]
        x.append(enhanced_features(local, baseline, len(earlier), earlier))
        baselines.append(baseline)
    matrix = np.asarray(x, dtype=np.float32)
    stations = np.full(len(hourly), int(station), dtype=np.int32)
    residual = model.predict(Pool(frame(matrix, stations), cat_features=["station_id"]))
    predicted = np.maximum(0, np.expm1(np.log1p(baselines) + residual))
    if not np.all(np.isfinite(predicted)):
        raise ValueError(f"Nonfinite CatBoost estimate for complex {station}")
    for row, estimate in zip(hourly, predicted):
        usual = Decimal(row["entry_estimate"])
        forecast = Decimal(f"{estimate:.2f}")
        row["entry_estimate"] = f"{forecast:.2f}"
        row["usual_entry_estimate"] = f"{usual:.2f}"
        row["difference_from_usual"] = f"{forecast - usual:.2f}"
    return hourly


def read_partial_bronze(s3, bucket: str, month: str, through: date,
                        selected: list[str]) -> tuple[dict, dict]:
    """Use only contiguous, independently checked source-summary windows."""
    windows = month_windows(month)
    included = [(first, end) for first, end in windows
                if end <= through + timedelta(days=1)]
    if (not included or included[0][0] != windows[0][0]
            or included[-1][1] != through + timedelta(days=1)):
        raise ValueError("Partial source date must end on a completed source window")
    source_id = source_id_for(*windows[0])
    first_prefix = window_root(source_id, *included[0]) + "/run_id="
    listed = s3.list_objects_v2(Bucket=bucket, Prefix=first_prefix, Delimiter="/")
    runs = listed.get("CommonPrefixes", [])
    if listed.get("IsTruncated") or len(runs) != 1:
        raise ValueError("Expected one saved version of the first partial Bronze window")
    first_manifest = json.loads(read_bytes(
        s3, bucket, runs[0]["Prefix"].rstrip("/") + "/manifest.json"))
    saved_revision = first_manifest["source_rows_updated_at_utc"]
    rows = {station: [] for station in selected}
    manifests = []
    for first, end in included:
        item = saved_window(s3, bucket, source_id, first, end, saved_revision)
        if item is None:
            raise ValueError(f"No approved Bronze summary for {first} through {end}")
        file_bucket, key = split_s3_uri(item["manifest_path"])
        if file_bucket != bucket:
            raise ValueError("Bronze manifest points to a different bucket")
        body = read_bytes(s3, bucket, key.removesuffix("manifest.json") + "complex_hour.json")
        manifest = json.loads(read_bytes(s3, bucket, key))
        info = next((part for part in manifest["summaries"]
                     if part["file"] == "complex_hour.json"), None)
        if (info is None or len(body) != info["bytes"]
                or hashlib.sha256(body).hexdigest() != info["sha256"]):
            raise ValueError(f"Saved complex-hour summary differs from {first} manifest")
        for record in json.loads(body):
            station = record["station_complex_id"]
            if record["transit_mode"] == "subway" and station in rows:
                rows[station].append((record["transit_timestamp"],
                                      Decimal(record["entry_estimate"])))
        manifests.append({"path": item["manifest_path"],
                          "sha256": item["manifest_sha256"]})
        print(f"Approved partial Bronze {first} through {end - timedelta(days=1)}")
    version = hashlib.sha256(json.dumps(manifests, sort_keys=True).encode()).hexdigest()[:16]
    return rows, {"month": month, "through": through.isoformat(),
                  "source_id": source_id, "source_revision": saved_revision,
                  "window_count": len(included), "window_manifests": manifests,
                  "partial_set_id": version}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--forecast-start", required=True, help="First local date, YYYY-MM-DD")
    choice = parser.add_mutually_exclusive_group(required=True)
    choice.add_argument("--stations", nargs="+", help="Subway complex IDs")
    choice.add_argument("--expand-from-report", type=Path,
                        help="Use the checked all-row October station report")
    choice.add_argument("--catboost-manifest", type=Path,
                        help="Use the locally reviewed CatBoost candidate")
    parser.add_argument("--availability-gap-days", type=int, default=7)
    parser.add_argument("--bucket", default=os.getenv("TRANSITIQ_S3_BUCKET"))
    parser.add_argument("--profile", default=os.getenv("AWS_PROFILE", "transitiq"))
    parser.add_argument("--region", default=os.getenv("AWS_REGION", "us-east-1"))
    parser.add_argument("--output", help="Local JSON path under outputs/ml by default")
    parser.add_argument("--partial-bronze-through", help="Last included day in saved partial Bronze")
    parser.add_argument("--publish", action="store_true",
                        help="Publish a fresh, reviewed future forecast to Gold S3")
    args = parser.parse_args()
    eligibility = None
    unavailable = []
    model = None
    if args.catboost_manifest:
        args.stations, reviewed, eligibility, unavailable, model = catboost_candidates(
            args.catboost_manifest)
    elif args.expand_from_report:
        args.stations, reviewed, eligibility = expanded_candidates(args.expand_from_report)
        unavailable = eligibility.pop("unavailable")
    else:
        reviewed = {station: REVIEWED[station] for station in args.stations
                    if station in REVIEWED}
    if (not args.bucket or args.availability_gap_days < 0
            or any(not station.isdecimal() for station in args.stations)
            or len(set(args.stations)) != len(args.stations)):
        parser.error("Provide a bucket, unique numeric stations, and a nonnegative gap")
    first = date.fromisoformat(args.forecast_start)
    training_end = first - timedelta(days=args.availability_gap_days)
    training_start = training_end - timedelta(days=LOOKBACK_DAYS)
    last_training_day = training_end - timedelta(days=1)
    partial_through = (date.fromisoformat(args.partial_bronze_through)
                       if args.partial_bronze_through else None)
    if partial_through and partial_through != last_training_day:
        parser.error("Partial Bronze must end on the last training day")
    if last_training_day >= date.today():
        parser.error("The training cutoff must be in the past")
    if args.publish:
        if first < date.today() or first > date.today() + timedelta(days=7):
            parser.error("Publish only a forecast starting within the next seven days")
        if (date.today() - last_training_day).days > 10:
            parser.error("Source cutoff is more than ten days old; refresh hourly data")
        if (not args.expand_from_report and model is None
                and any(station not in REVIEWED for station in args.stations)):
            parser.error("Publish only the initially reviewed complexes 611, 607, and 612")
    months = list(months_between(training_start.strftime("%Y-%m"),
                                 last_training_day.strftime("%Y-%m")))

    session = boto3.Session(profile_name=args.profile, region_name=args.region)
    s3, glue = session.client("s3"), session.client("glue")
    station_rows = {station: [] for station in args.stations}
    source_sets = {}
    seen_source_ids = set()
    partial_input = None
    for month in months:
        if partial_through and month == partial_through.strftime("%Y-%m"):
            stations, partial_input = read_partial_bronze(
                s3, args.bucket, month, partial_through, args.stations)
            set_id = "partial:" + partial_input["partial_set_id"]
        else:
            stations, set_id = read_month(s3, glue, args.bucket, month)
        seen_source_ids.update(stations)
        source_sets[month] = set_id
        for station in args.stations:
            station_rows[station].extend(stations.get(station, []))
        print(f"Approved {month}; set {set_id}")
    if model is not None:
        reviewed_ids = set(args.stations) | {
            item["station_complex_id"] for item in unavailable}
        unavailable.extend({"station_complex_id": station,
                            "reason": "no July–October station error review"}
                           for station in sorted(seen_source_ids - reviewed_ids, key=int))
    if eligibility:
        for month, set_id in source_sets.items():
            expected = eligibility["source_sets"].get(month)
            if expected and expected != set_id:
                raise ValueError(f"Approved {month} version differs from the eligibility report")

    forecasts = []
    for station in args.stations:
        try:
            if model is not None:
                hourly = predict_catboost_station(
                    station_rows[station], station, first, args.availability_gap_days, model)
            else:
                hourly = predict_station(
                    station_rows[station], first, args.availability_gap_days,
                    min_history=4 if eligibility else 7,
                    min_coverage_pct=95 if eligibility else 100)
        except ValueError as error:
            if not eligibility:
                raise
            unavailable.append({"station_complex_id": station, "reason": str(error)})
            continue
        forecasts.append({"station_complex_id": station, "hours": hourly,
                          "past_error": reviewed[station]})
        if not eligibility or len(forecasts) <= 5:
            print(f"Complex {station}: {len(hourly)} forecast hours; "
                  f"busiest {max(hourly, key=lambda row: Decimal(row['entry_estimate']))['local_hour']}")
    if not forecasts:
        raise ValueError("No station has enough checked recent history to forecast")
    if eligibility:
        print(f"Expanded {'CatBoost' if model is not None else 'baseline'} preview: "
              f"{len(forecasts)} stations available; "
              f"{len(unavailable)} unavailable")
        for item in unavailable[:5]:
            print(f"  Unavailable {item['station_complex_id']}: {item['reason']}")

    historical = first < date.today()
    preview = {
        "status": ("experimental_forecast" if args.publish else
                   "historical_preview" if historical else "future_preview"),
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "forecast_start_local": first.isoformat(),
        "forecast_end_exclusive_local": (first + timedelta(days=7)).isoformat(),
        "training_start_local": training_start.isoformat(),
        "training_end_exclusive_local": training_end.isoformat(),
        "latest_used_source_day": last_training_day.isoformat(),
        "assumed_availability_gap_days": args.availability_gap_days,
        "model": ("catboost_stationwide_residual" if model is not None
                  else "eight_week_same_weekday_hour_median"),
        "measure": "estimated fare entries, not unique riders",
        "source_sets": source_sets,
        "partial_bronze_input": partial_input,
        "reviewed_station_error_pct": {station["station_complex_id"]: reviewed[station["station_complex_id"]]
                                       for station in forecasts},
        "eligibility_report": eligibility,
        "unavailable_stations": unavailable,
        "warning": ("Experimental estimate; unusual service or weather may cause large "
                    "errors. Source availability gap is assumed. Partial-month Bronze "
                    "is used when recorded above."
                    if args.publish else
                    "Uses currently saved source versions; historical availability "
                    "and future accuracy have not been established. Not published."),
        "stations": forecasts,
    }
    suffix = "_catboost" if model is not None else "_expanded" if eligibility else ""
    output = Path(args.output or f"outputs/ml/forecast_preview_{first}{suffix}.json")
    output.parent.mkdir(parents=True, exist_ok=True)
    forecast_body = (json.dumps(preview, indent=2, sort_keys=True) + "\n").encode()
    output.write_bytes(forecast_body)
    print(f"Local preview: {output.resolve()}")
    if not args.publish:
        print("Preview only: no S3 write and no current-week forecast published.")
        return

    version_time = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    version = f"{version_time}-{hashlib.sha256(forecast_body).hexdigest()[:8]}"
    root = ("gold/ml/hourly-station-forecast/"
            f"forecast_start={first}/version={version}")
    manifest = {
        "status": "passed", "kind": "experimental_forecast",
        "forecast_start_local": first.isoformat(),
        "generated_at_utc": preview["generated_at_utc"],
        "latest_used_source_day": last_training_day.isoformat(),
        "model": preview["model"], "source_sets": source_sets,
        "partial_bronze_input": partial_input,
        "eligibility_report": eligibility,
        "unavailable_stations": unavailable,
        "station_count": len(forecasts),
        "unavailable_count": len(unavailable),
        "model_sha256": eligibility.get("model_sha256") if eligibility else None,
        "station_ids": [station["station_complex_id"] for station in forecasts],
        "forecast_hour_rows": sum(len(station["hours"]) for station in forecasts),
        "forecast_file": "forecast.json",
        "forecast_sha256": hashlib.sha256(forecast_body).hexdigest(),
    }
    put_immutable(s3, args.bucket, root + "/forecast.json",
                  forecast_body, "application/json")
    put_immutable(s3, args.bucket, root + "/manifest.json",
                  (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode(),
                  "application/json")
    print(f"PASS: versioned Gold forecast: s3://{args.bucket}/{root}/manifest.json")


if __name__ == "__main__":
    main()
