"""Export one verified, unexpired Gold forecast for the public website."""

import argparse
from datetime import date
from decimal import Decimal
import json
from pathlib import Path

from src.transitiq.ml.read_hourly_forecast import load_latest
from src.transitiq.s3_store import s3_client


CATALOG = Path("web/public/data/stations.json")
OUTPUT = Path("web/public/data/ridership-forecast.json")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--forecast-start", required=True)
    parser.add_argument("--bucket", required=True)
    parser.add_argument("--profile", default="transitiq")
    parser.add_argument("--region", default="us-east-1")
    args = parser.parse_args()

    first = date.fromisoformat(args.forecast_start)
    forecast, manifest_path = load_latest(
        s3_client(args.profile, args.region), args.bucket, first
    )
    names = {str(row["id"]): row["name"] for row in
             json.loads(CATALOG.read_text(encoding="utf-8"))["stations"]}
    labels = [row["local_hour"] for row in forecast["stations"][0]["hours"]]
    stations = []
    for station in forecast["stations"]:
        station_id = station["station_complex_id"]
        if station_id not in names or [row["local_hour"] for row in station["hours"]] != labels:
            raise ValueError(f"Station {station_id} is missing from the reference or has different hours")
        past = station.get("past_error") or {}
        stations.append({
            "id": station_id,
            "name": names[station_id],
            "estimates": [float(Decimal(row["entry_estimate"])) for row in station["hours"]],
            "pastErrorPct": past.get("october_baseline_wape_pct")
            if forecast["model"] == "eight_week_same_weekday_hour_median"
            else past.get("july_october_catboost_wape_pct"),
        })

    output = {
        "status": "verified_experimental_forecast",
        "model": forecast["model"],
        "forecastStartLocal": forecast["forecast_start_local"],
        "forecastEndExclusiveLocal": forecast["forecast_end_exclusive_local"],
        "generatedAtUtc": forecast["generated_at_utc"],
        "sourceThrough": forecast["latest_used_source_day"],
        "manifest": manifest_path,
        "hoursLocal": labels,
        "stations": stations,
        "unavailableCount": len(forecast.get("unavailable_stations") or []),
        "warning": forecast["warning"],
    }
    OUTPUT.write_text(json.dumps(output, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"PASS: {len(stations)} verified experimental station forecasts; "
          f"{len(labels)} hours each; source through {output['sourceThrough']}")
    print(f"Website export: {OUTPUT}")


if __name__ == "__main__":
    main()
