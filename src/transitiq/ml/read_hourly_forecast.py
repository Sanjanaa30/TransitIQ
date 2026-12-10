"""Read one completed hourly forecast version for the backend.

The reader checks its manifest and every hourly value before returning data.
It refuses an expired forecast by default.
"""

import argparse
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
import hashlib
import json
import os

from botocore.exceptions import ClientError
from dateutil import tz

from src.transitiq.s3_store import read_bytes, s3_client


NEW_YORK = tz.gettz("America/New_York")


def verify_forecast(forecast: dict, manifest: dict, first: date,
                    *, allow_expired: bool = False) -> None:
    """Require a complete seven-day version with valid provenance and hours."""
    if NEW_YORK is None:
        raise ValueError("America/New_York timezone data is unavailable")
    end = first + timedelta(days=7)
    if (manifest.get("status") != "passed"
            or manifest.get("kind") != "experimental_forecast"
            or forecast.get("status") != "experimental_forecast"
            or manifest.get("forecast_start_local") != first.isoformat()
            or forecast.get("forecast_start_local") != first.isoformat()
            or forecast.get("forecast_end_exclusive_local") != end.isoformat()
            or manifest.get("generated_at_utc") != forecast.get("generated_at_utc")
            or manifest.get("source_sets") != forecast.get("source_sets")
            or manifest.get("partial_bronze_input") != forecast.get("partial_bronze_input")
            or manifest.get("eligibility_report") != forecast.get("eligibility_report")
            or manifest.get("unavailable_stations") != forecast.get("unavailable_stations")
            or manifest.get("model") != forecast.get("model")):
        raise ValueError("Forecast and completion manifest describe different versions")
    if not allow_expired and date.today() >= end:
        raise ValueError(f"Forecast for {first} has expired; do not show it as current")
    generated = datetime.fromisoformat(forecast["generated_at_utc"])
    if generated.tzinfo is None or generated.utcoffset() != timedelta(0):
        raise ValueError("Forecast generation time must be UTC")
    cutoff = date.fromisoformat(forecast["latest_used_source_day"])
    if (manifest.get("latest_used_source_day") != cutoff.isoformat()
            or cutoff >= first or not forecast.get("source_sets")
            or (generated.date() - cutoff).days > 10):
        raise ValueError("Forecast source cutoff or input versions are missing")

    start_utc = datetime.combine(first, time.min, NEW_YORK).astimezone(timezone.utc)
    end_utc = datetime.combine(end, time.min, NEW_YORK).astimezone(timezone.utc)
    expected = [start_utc + timedelta(hours=hour)
                for hour in range(int((end_utc - start_utc).total_seconds() // 3600))]
    stations = forecast.get("stations")
    if not isinstance(stations, list) or not stations:
        raise ValueError("Forecast has no station rows")
    ids = [station.get("station_complex_id") for station in stations]
    if len(set(ids)) != len(ids) or ids != manifest.get("station_ids"):
        raise ValueError("Forecast station IDs differ from the manifest")
    if forecast.get("model") == "catboost_stationwide_residual":
        eligibility = forecast.get("eligibility_report")
        unavailable = forecast.get("unavailable_stations")
        if (not isinstance(eligibility, dict)
                or not eligibility.get("model_sha256")
                or manifest.get("model_sha256") != eligibility["model_sha256"]
                or manifest.get("station_count") != len(stations)
                or not isinstance(unavailable, list)
                or manifest.get("unavailable_count") != len(unavailable)):
            raise ValueError("CatBoost model or station coverage is missing")
        unavailable_ids = [item.get("station_complex_id") for item in unavailable]
        if len(set(unavailable_ids)) != len(unavailable_ids) or set(ids) & set(unavailable_ids):
            raise ValueError("Available and unavailable station IDs overlap")
        for station in stations:
            past = station.get("past_error")
            if (not isinstance(past, dict)
                    or past.get("july_october_catboost_wape_pct") is None
                    or past.get("july_october_scored_hour_pct") is None):
                raise ValueError("CatBoost forecast lacks its station error review")
    observed_rows = 0
    for station in stations:
        hours = station.get("hours")
        if not isinstance(hours, list) or len(hours) != len(expected):
            raise ValueError(f"Complex {station['station_complex_id']} has incomplete hours")
        for row, expected_utc in zip(hours, expected):
            utc_hour = datetime.fromisoformat(row["utc_hour"])
            local_hour = datetime.fromisoformat(row["local_hour"])
            estimate = Decimal(row["entry_estimate"])
            if (utc_hour != expected_utc or local_hour.tzinfo is None
                    or row["utc_hour"] != expected_utc.isoformat()
                    or row["local_hour"] != expected_utc.astimezone(NEW_YORK).isoformat()
                    or not estimate.is_finite() or estimate < 0):
                raise ValueError(f"Invalid forecast hour for complex {station['station_complex_id']}")
            if forecast.get("model") == "catboost_stationwide_residual":
                usual = Decimal(row["usual_entry_estimate"])
                difference = Decimal(row["difference_from_usual"])
                if (not usual.is_finite() or usual < 0
                        or not difference.is_finite()
                        or difference != estimate - usual):
                    raise ValueError(f"Invalid usual-hour comparison for complex {station['station_complex_id']}")
        observed_rows += len(hours)
    if observed_rows != manifest.get("forecast_hour_rows"):
        raise ValueError("Forecast row count differs from the manifest")


def load_latest(client, bucket: str, first: date,
                *, allow_expired: bool = False) -> tuple[dict, str]:
    """Select the newest completed version for one forecast-start date."""
    prefix = f"gold/ml/hourly-station-forecast/forecast_start={first}/version="
    listed = client.list_objects_v2(Bucket=bucket, Prefix=prefix, Delimiter="/")
    if listed.get("IsTruncated"):
        raise ValueError("Too many forecast versions; choose one explicitly")
    versions = sorted((item["Prefix"].rstrip("/")
                       for item in listed.get("CommonPrefixes", [])), reverse=True)
    if not versions:
        raise ValueError(f"No forecast version found for {first}")
    for root in versions:
        try:
            manifest_body = read_bytes(client, bucket, root + "/manifest.json")
        except ClientError as error:
            if error.response.get("Error", {}).get("Code") in {"NoSuchKey", "404"}:
                continue  # An interrupted write has no completion manifest.
            raise
        manifest = json.loads(manifest_body)
        if manifest.get("forecast_file") != "forecast.json":
            raise ValueError("Completed version names an unexpected forecast file")
        forecast_body = read_bytes(client, bucket, root + "/forecast.json")
        if hashlib.sha256(forecast_body).hexdigest() != manifest.get("forecast_sha256"):
            raise ValueError("Saved forecast differs from its completion manifest")
        forecast = json.loads(forecast_body)
        verify_forecast(forecast, manifest, first, allow_expired=allow_expired)
        return forecast, f"s3://{bucket}/{root}/manifest.json"
    raise ValueError(f"No completed forecast version found for {first}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--forecast-start", required=True)
    parser.add_argument("--station", help="Show one Subway complex's busiest predicted hour")
    parser.add_argument("--allow-expired", action="store_true", help="Inspect an old version")
    parser.add_argument("--bucket", default=os.getenv("TRANSITIQ_S3_BUCKET"))
    parser.add_argument("--profile", default=os.getenv("AWS_PROFILE", "transitiq"))
    parser.add_argument("--region", default=os.getenv("AWS_REGION", "us-east-1"))
    args = parser.parse_args()
    if not args.bucket:
        parser.error("Provide the S3 bucket")
    first = date.fromisoformat(args.forecast_start)
    client = s3_client(args.profile, args.region)
    forecast, manifest_path = load_latest(client, args.bucket, first,
                                          allow_expired=args.allow_expired)
    stations = forecast["stations"]
    if args.station:
        stations = [station for station in stations
                    if station["station_complex_id"] == args.station]
        if not stations:
            parser.error(f"Complex {args.station} is not in this forecast")
    print(f"PASS: {forecast['status']}; generated {forecast['generated_at_utc']}")
    print(f"Forecast: {first} through {first + timedelta(days=6)}; "
          f"source used through {forecast['latest_used_source_day']}")
    if forecast.get("eligibility_report"):
        print(f"Stations available: {len(forecast['stations'])}; "
              f"unavailable: {len(forecast['unavailable_stations'])}")
    for station in stations:
        busiest = max(station["hours"], key=lambda row: Decimal(row["entry_estimate"]))
        print(f"Complex {station['station_complex_id']}: {len(station['hours'])} hours; "
              f"busiest {busiest['local_hour']} at {busiest['entry_estimate']} estimated entries")
        if forecast.get("eligibility_report"):
            past = station["past_error"]
            if forecast["model"] == "catboost_stationwide_residual":
                print(f"  July–October historical model error: "
                      f"{past['july_october_catboost_wape_pct']}% across "
                      f"{past['july_october_scored_hour_pct']}% of hours")
            else:
                print(f"  October historical baseline error: "
                      f"{past['october_baseline_wape_pct']}% across "
                      f"{past['october_scored_hour_pct']}% of hours")
    print(f"Checked manifest: {manifest_path}")


if __name__ == "__main__":
    main()
