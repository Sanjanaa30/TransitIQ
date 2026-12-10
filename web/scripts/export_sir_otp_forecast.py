"""Export a dated, local SIR monthly OTP forecast from a checked MTA response.

This is an experimental website preview. It does not publish a Gold model or
claim that an unreported month has an observed on-time result.
Run from the repository root: python -m web.scripts.export_sir_otp_forecast
"""

import argparse
from datetime import datetime
from decimal import Decimal
import json
import math
from pathlib import Path
from statistics import mean
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from statsmodels.tsa.statespace.sarimax import SARIMAX

from src.transitiq.ingestion.sir_otp import SOURCE_URL, collect, fetch, next_month


APPROVED = Path("web/public/data/service-overview.json")
OUTPUT = Path("web/public/data/sir-otp-forecast.json")
MODELS = {
    "same_month_last_year": "Same month last year",
    "arima": "ARIMA (1,1,0)",
    "sarima": "SARIMA (1,0,0) x (1,0,0,12)",
}


def fitted_predictions(values: list[float], origin: int, model: str) -> list[float]:
    if model == "same_month_last_year":
        return [values[origin + step - 12] for step in range(3)]
    seasonal = (1, 0, 0, 12) if model == "sarima" else (0, 0, 0, 0)
    order = (1, 0, 0) if model == "sarima" else (1, 1, 0)
    result = SARIMAX(values[:origin], order=order, seasonal_order=seasonal,
                     trend="c" if model == "sarima" else "n",
                     enforce_stationarity=False,
                     enforce_invertibility=False).fit(disp=False, maxiter=100)
    if not result.mle_retvals.get("converged", False):
        raise ValueError(f"{model} did not converge at origin {origin}")
    return [max(0.0, min(100.0, float(value)))
            for value in result.forecast(steps=3)]


def score(rows: list[dict]) -> dict:
    misses = [abs(row["actualPct"] - row["predictedPct"]) for row in rows]
    return {"months": len(rows), "maePoints": round(mean(misses), 3),
            "rmsePoints": round(math.sqrt(mean(miss * miss for miss in misses)), 3)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--approved", type=Path, default=APPROVED)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args()

    latest_response = json.loads(fetch(SOURCE_URL + "?" + urlencode(
        {"$select": "max(month) as latest"})))
    latest = latest_response[0]["latest"][:7]
    current = datetime.now(ZoneInfo("America/New_York")).strftime("%Y-%m")
    if latest >= current:
        raise ValueError(f"Latest source month {latest} may still be incomplete")
    body, source = collect("2019-01", latest)
    raw = json.loads(body)
    seven_day = sorted((row for row in raw if row["day_time"] == "7-Day"),
                       key=lambda row: row["month"])
    months = [row["month"][:7] for row in seven_day]
    expected = []
    month = "2019-01"
    while month <= latest:
        expected.append(month)
        month = next_month(month)
    if months != expected:
        raise ValueError("SIR 7-Day months are incomplete or repeated")

    values = []
    for row in seven_day:
        scheduled = int(row["scheduled_trips"])
        on_time = int(row["on_time_trips"])
        delayed = int(row["delayed_trains"])
        rate = Decimal(row["on_time_performance"])
        if scheduled <= 0 or on_time + delayed != scheduled or (
                abs(rate - Decimal(on_time) / scheduled) > Decimal("0.0005")):
            raise ValueError(f"SIR 7-Day rate and trip counts differ for {row['month']}")
        values.append(float(rate * 100))

    approved = json.loads(args.approved.read_text(encoding="utf-8"))
    if approved.get("status") != "approved":
        raise ValueError("Saved Gold website export is not approved")
    saved = {row["month"]: float(row["published_on_time_pct"])
             for row in approved["families"]["SIR"]["rows"]
             if row["time_group"] == "7-Day"}
    if any(month not in months or values[months.index(month)] != value
           for month, value in saved.items()):
        raise ValueError("Live historical SIR rates differ from the checked Gold export")

    # For each historical origin, forecast the next three months using only
    # values before that origin. 2024 selects the method; 2025 onward tests it.
    predictions = {model: [] for model in MODELS}
    start_origin = months.index("2024-01") - 2
    for origin in range(start_origin, len(values)):
        for model in MODELS:
            forecast = fitted_predictions(values, origin, model)
            for step, estimate in enumerate(forecast):
                target = origin + step
                if target >= len(values) or months[target] < "2024-01":
                    continue
                predictions[model].append({"month": months[target], "horizon": step + 1,
                                           "actualPct": values[target],
                                           "predictedPct": round(estimate, 4)})

    validation = {model: score([row for row in rows if "2024-01" <= row["month"] <= "2024-12"])
                  for model, rows in predictions.items()}
    selected = min(MODELS, key=lambda model: validation[model]["maePoints"])
    tests = {model: [row for row in rows if row["month"] >= "2025-01"]
             for model, rows in predictions.items()}
    test = {model: score(rows) for model, rows in tests.items()}
    by_horizon = {model: {str(horizon): score([row for row in rows if row["horizon"] == horizon])
                          for horizon in (1, 2, 3)}
                  for model, rows in tests.items()}
    test_months = len([month for month in months if month >= "2025-01"])
    if any(test[model]["months"] != test_months * 3 or
           any(by_horizon[model][str(horizon)]["months"] != test_months
               for horizon in (1, 2, 3)) for model in MODELS):
        raise ValueError("Historical horizon comparison is incomplete")

    future = fitted_predictions(values, len(values), selected)
    forecast_months = []
    month = next_month(latest)
    for _ in range(3):
        forecast_months.append(month)
        month = next_month(month)
    generated = datetime.now(ZoneInfo("America/New_York"))
    report = {
        "status": "experimental_forecast", "target": "SIR 7-Day on-time percentage without boat",
        "generatedAtEt": generated.isoformat(), "sourceThrough": latest,
        "sourceRevisionUtc": source["source_rows_updated_at_utc"],
        "sourceUrl": SOURCE_URL, "sourceRows": source["row_count"],
        "savedGoldThrough": approved["families"]["SIR"]["coverage"]["last_month"],
        "savedGoldVersion": approved["families"]["SIR"]["version"],
        "selectedModel": selected,
        "selectionRule": "Lowest combined one-, two-, and three-month MAE in 2024 validation; 2025 onward held out for review.",
        "validationPeriod": {"first": "2024-01", "last": "2024-12"},
        "testPeriod": {"first": "2025-01", "last": latest},
        "models": [{"id": model, "label": label, "validation": validation[model],
                    "test": test[model], "testByHorizon": by_horizon[model]}
                   for model, label in MODELS.items()],
        "lastObservedPct": values[-1],
        "forecasts": [{"month": month, "horizon": index + 1,
                       "predictedPct": round(future[index], 2)}
                      for index, month in enumerate(forecast_months)],
        "limits": "The last published source month is October 2026. Later months are estimates, including past but unreported months. A prior month's value is assumed available at every historical origin; actual publication delays were not simulated. No prediction interval has been validated. This is a local website export, not an S3 Gold forecast.",
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"PASS: checked {source['row_count']} SIR source rows through {latest}; source revision {source['source_rows_updated_at_utc']}")
    print(f"Selected on 2024 validation: {MODELS[selected]}")
    for item in report["models"]:
        print(f"{item['label']}: validation MAE {item['validation']['maePoints']:.3f} pp; test MAE {item['test']['maePoints']:.3f} pp")
    print("Forecast: " + ", ".join(f"{item['month']} {item['predictedPct']:.2f}%"
                                     for item in report["forecasts"]))
    print(f"PASS: local experimental preview at {args.output}")


if __name__ == "__main__":
    main()
