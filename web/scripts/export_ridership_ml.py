"""Build the Ridership page's checked historical ML summary from local results.

The named station-group file is the same content as the approved S3 Gold
version whose ID is its SHA-256 prefix. Model comparisons remain labeled as
historical evaluations. This script does not publish a current forecast.
Run from the repository root.
"""

import hashlib
import json
from pathlib import Path


ROOT = Path("outputs/ml")
OUTPUT = Path("web/public/data/ridership-ml.json")
GROUP_VERSION = "4113c75c131d"
GROUPS = {"Morning-entry pattern", "Evening-entry pattern"}


def read(name: str) -> dict:
    return json.loads((ROOT / name).read_text(encoding="utf-8"))


def main() -> None:
    group_path = ROOT / "station_groups_2026-01_to_2026-10_named.json"
    group_body = group_path.read_bytes()
    if hashlib.sha256(group_body).hexdigest()[:12] != GROUP_VERSION:
        raise ValueError("Named groups differ from the approved Gold version")
    groups = json.loads(group_body)
    stations = groups["stations"]
    diagnostics = read("station_groups_2026-01_to_2026-10_diagnostics.json")
    centers = diagnostics["centroids_weekday_weekend"]
    if (groups.get("status") != "historical_usage_groups" or len(stations) != 316
            or groups["assigned_station_count"] != len(stations)
            or len({row["station_complex_id"] for row in stations}) != len(stations)
            or {row["group"] for row in stations} != GROUPS
            or diagnostics["source_sets"] != groups["source_sets"]
            or len(centers) != 2 or any(len(center) != 48 for center in centers)
            or any(abs(sum(center[:24]) - 1) > 0.01 for center in centers)
            or any(abs(sum(center[24:]) - 1) > 0.01 for center in centers)
            or sum(centers[0][7:10]) <= sum(centers[1][7:10])
            or sum(centers[1][16:20]) <= sum(centers[0][16:20])):
        raise ValueError("Station-group coverage or labels are invalid")

    comparison = read("catboost_expanding_2026_report.json")
    errors = read("catboost_error_review_2026-07_to_2026-10.json")
    busy = read("busiest_hour_review_2026-07_to_2026-10.json")
    if (comparison.get("status") != "historical_catboost_comparison"
            or errors.get("status") != "historical_catboost_error_review"
            or busy.get("status") != "historical_busiest_hour_review"
            or errors["test_months"] != busy["test_months"]
            or comparison["overall_catboost_wape_pct"] >= comparison["overall_baseline_wape_pct"]):
        raise ValueError("Historical model reports are inconsistent")

    output = {
        "status": "historical_results",
        "groups": {
            "status": "approved_gold",
            "version": GROUP_VERSION,
            "period": groups["period"],
            "referenceVersion": groups["reference_version"],
            "assignedCount": len(stations),
            "unassignedLowCoverageCount": groups["unassigned_low_coverage_count"],
            "profiles": {
                label: {"weekdayMorningPct": round(sum(center[7:10]) * 100),
                        "weekdayEveningPct": round(sum(center[16:20]) * 100)}
                for label, center in zip(("Morning-entry pattern", "Evening-entry pattern"), centers)
            },
            "stations": [{
                "id": row["station_complex_id"],
                "name": row["station_name"],
                "borough": row["borough"],
                "routes": row["daytime_routes"],
                "group": row["group"],
                "completeDayPct": row["complete_day_pct"],
            } for row in stations],
        },
        "modelReview": {
            "status": "historical_local_evaluation",
            "testPeriod": "2026-01 to 2026-10",
            "availabilityGapAssumptionDays": comparison["assumed_availability_gap_days"],
            "baselineWapePct": comparison["overall_baseline_wape_pct"],
            "catboostWapePct": comparison["overall_catboost_wape_pct"],
            "scoredHours": sum(row["scored_hours"] for row in comparison["months"].values()),
            "laterReview": {
                "testPeriod": "2026-07 to 2026-10",
                "stationsScored": errors["stations_scored"],
                "stationsModelBetter": errors["stations_model_better"],
                "sevenDayTopThreePct": busy["overall"]["seven_day"]["methods"]["catboost"]["actual_busiest_in_predicted_top_3_pct"],
                "sevenDayExactPct": busy["overall"]["seven_day"]["methods"]["catboost"]["exact_busiest_hour_pct"],
            },
        },
        "forecastStatus": "No current public CatBoost forecast: the wider 330-complex result is a local preview and needs newer approved source data.",
    }
    OUTPUT.write_text(json.dumps(output, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"PASS: {len(stations)} approved station groups and historical model review -> {OUTPUT}")


if __name__ == "__main__":
    main()
