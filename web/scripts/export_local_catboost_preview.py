"""Validate and export the saved CatBoost preview for a dated website demo."""

from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
import hashlib
import json
from pathlib import Path

from dateutil import tz


ROOT = Path("outputs/ml")
PREVIEW = ROOT / "forecast_preview_2026-12-05_catboost.json"
MODEL_MANIFEST = ROOT / "catboost_candidate_through_2026-10_manifest.json"
CATALOG = Path("web/public/data/stations.json")
OUTPUT = Path("web/public/data/ridership-catboost-preview.json")


def main() -> None:
    raw = PREVIEW.read_bytes()
    preview = json.loads(raw)
    manifest = json.loads(MODEL_MANIFEST.read_text(encoding="utf-8"))
    model_path = MODEL_MANIFEST.parent / manifest["model_file"]
    model_hash = hashlib.sha256(model_path.read_bytes()).hexdigest()
    eligibility = preview["eligibility_report"]
    if (preview["status"] != "future_preview"
            or preview["model"] != "catboost_stationwide_residual"
            or manifest["status"] != "local_candidate_not_published"
            or model_hash != manifest["model_sha256"]
            or eligibility["model_sha256"] != model_hash
            or preview["forecast_start_local"] != "2026-12-05"
            or preview["forecast_end_exclusive_local"] != "2026-12-12"
            or preview["latest_used_source_day"] != "2026-11-24"
            or any(preview["source_sets"].get(month) != set_id
                   for month, set_id in manifest["source_sets"].items()
                   if month in preview["source_sets"])):
        raise ValueError("Preview, source sets, or local model do not match")

    names = {str(row["id"]): row["name"] for row in
             json.loads(CATALOG.read_text(encoding="utf-8"))["stations"]}
    first = date.fromisoformat(preview["forecast_start_local"])
    end = date.fromisoformat(preview["forecast_end_exclusive_local"])
    new_york = tz.gettz("America/New_York")
    if new_york is None or end - first != timedelta(days=7):
        raise ValueError("Invalid forecast dates or timezone")
    first_utc = datetime.combine(first, time.min, new_york).astimezone(timezone.utc)
    end_utc = datetime.combine(end, time.min, new_york).astimezone(timezone.utc)
    expected = [first_utc + timedelta(hours=i)
                for i in range(int((end_utc - first_utc).total_seconds() // 3600))]
    labels = [instant.astimezone(new_york).isoformat() for instant in expected]
    stations = []
    for station in preview["stations"]:
        station_id = station["station_complex_id"]
        if station_id not in names or len(station["hours"]) != len(expected):
            raise ValueError(f"Missing reference or incomplete hours for {station_id}")
        estimates, usuals = [], []
        for row, instant, label in zip(station["hours"], expected, labels):
            estimate = Decimal(row["entry_estimate"])
            usual = Decimal(row["usual_entry_estimate"])
            difference = Decimal(row["difference_from_usual"])
            if (row["utc_hour"] != instant.isoformat()
                    or row["local_hour"] != label
                    or not estimate.is_finite() or estimate < 0
                    or not usual.is_finite() or usual < 0
                    or not difference.is_finite()
                    or estimate - usual != difference):
                raise ValueError(f"Invalid forecast value for {station_id} at {label}")
            estimates.append(float(estimate))
            usuals.append(float(usual))
        past = station["past_error"]
        if (past.get("july_october_catboost_wape_pct") is None
                or past.get("july_october_scored_hour_pct") is None):
            raise ValueError(f"Missing historical review for {station_id}")
        stations.append({
            "id": station_id, "name": names[station_id],
            "estimates": estimates, "usualEstimates": usuals,
            "pastErrorPct": past["july_october_catboost_wape_pct"],
        })
    ids = [item["id"] for item in stations]
    unavailable = [item["station_complex_id"] for item in preview["unavailable_stations"]]
    if (len(ids) != 330 or len(unavailable) != 95
            or len(set(ids + unavailable)) != 425):
        raise ValueError("CatBoost station coverage differs from the saved preview")

    output = {
        "status": "validated_local_catboost_preview",
        "model": preview["model"],
        "forecastStartLocal": preview["forecast_start_local"],
        "forecastEndExclusiveLocal": preview["forecast_end_exclusive_local"],
        "generatedAtUtc": preview["generated_at_utc"],
        "sourceThrough": preview["latest_used_source_day"],
        "sourceFileSha256": hashlib.sha256(raw).hexdigest(),
        "modelSha256": model_hash,
        "hoursLocal": labels,
        "stations": stations,
        "unavailableCount": len(unavailable),
        "warning": preview["warning"],
    }
    OUTPUT.write_text(json.dumps(output, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"PASS: {len(stations)} CatBoost preview stations; {len(labels)} hours each; "
          f"{len(unavailable)} unavailable; model and hourly values checked")
    print(f"Website export: {OUTPUT}")


if __name__ == "__main__":
    main()
