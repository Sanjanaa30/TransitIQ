"""Time-ordered, one-month-ahead SIR 7-Day OTP model review.

Uses the previously hash-checked service overview export. The output is a
historical test, never a current forecast or a publication of future values.
"""

import argparse
import json
import math
from pathlib import Path
from statistics import mean, median

import numpy as np
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from statsmodels.tsa.statespace.sarimax import SARIMAX


SOURCE = Path("web/public/data/service-overview.json")
OUTPUT = Path("web/public/data/sir-otp-review.json")
MODELS = ("previous_month", "three_month_average", "same_month_last_year", "ridge_lags", "arima", "sarima")
LABELS = {
    "previous_month": "Previous month",
    "three_month_average": "Previous 3-month average",
    "same_month_last_year": "Same month last year",
    "ridge_lags": "Ridge with prior months",
    "arima": "ARIMA (1,1,0)",
    "sarima": "SARIMA (1,0,0) × (1,0,0,12)",
}


def features(values, index):
    prior = values[:index]
    month = index % 12
    return [prior[-1], prior[-2], prior[-3], prior[-12], mean(prior[-3:]),
            mean(prior[-12:]), math.sin(2 * math.pi * month / 12),
            math.cos(2 * math.pi * month / 12)]


def predict(values, index, model):
    prior = values[:index]
    if model == "previous_month":
        estimate = prior[-1]
    elif model == "three_month_average":
        estimate = mean(prior[-3:])
    elif model == "same_month_last_year":
        estimate = prior[-12]
    elif model in ("arima", "sarima"):
        seasonal_order = (1, 0, 0, 12) if model == "sarima" else (0, 0, 0, 0)
        order = (1, 0, 0) if model == "sarima" else (1, 1, 0)
        fitted = SARIMAX(prior, order=order, seasonal_order=seasonal_order,
                         trend="c" if model == "sarima" else "n",
                         enforce_stationarity=False,
                         enforce_invertibility=False).fit(disp=False, maxiter=100)
        if not fitted.mle_retvals.get("converged", False):
            raise ValueError(f"{model} did not converge before month {index}")
        estimate = float(fitted.forecast(steps=1)[0])
    else:
        training = list(range(12, index))
        if len(training) < 24:
            raise ValueError("Not enough prior months for Ridge")
        x = np.asarray([features(values, earlier) for earlier in training])
        y = np.asarray([values[earlier] for earlier in training])
        fitted = make_pipeline(StandardScaler(), Ridge(alpha=10.0))
        fitted.fit(x, y)
        estimate = float(fitted.predict(np.asarray([features(values, index)]))[0])
    return min(100.0, max(0.0, float(estimate)))


def scores(rows):
    errors = [abs(row["actualPct"] - row["predictedPct"]) for row in rows]
    return {"months": len(rows), "maePoints": round(mean(errors), 3),
            "rmsePoints": round(math.sqrt(mean(error * error for error in errors)), 3),
            "medianAbsoluteErrorPoints": round(median(errors), 3),
            "maxAbsoluteErrorPoints": round(max(errors), 3)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=SOURCE)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args()
    source = json.loads(args.source.read_text(encoding="utf-8"))
    if source.get("status") != "approved":
        raise ValueError("Service overview export is not approved")
    family = source["families"]["SIR"]
    rows = sorted((row for row in family["rows"] if row["time_group"] == "7-Day"),
                  key=lambda row: row["month"])
    if len(rows) != family["coverage"]["observed_months"]:
        raise ValueError("SIR 7-Day month coverage differs from approved source")
    months = [row["month"] for row in rows]
    expected = []
    year, month = map(int, months[0].split("-"))
    while (year, month) <= tuple(map(int, months[-1].split("-"))):
        expected.append(f"{year:04d}-{month:02d}")
        month += 1
        if month == 13:
            year, month = year + 1, 1
    if months != expected or months[0] != "2019-01" or months[-1] != "2026-09":
        raise ValueError("SIR history has missing or unexpected months")
    values = [float(row["published_on_time_pct"]) for row in rows]
    if not all(0 <= value <= 100 for value in values):
        raise ValueError("SIR OTP percentage outside 0–100")
    predictions = {model: [] for model in MODELS}
    for index, month in enumerate(months):
        if month < "2024-01":
            continue
        for model in MODELS:
            predictions[model].append({"month": month, "actualPct": values[index],
                                       "predictedPct": round(predict(values, index, model), 4)})
    validation = {model: scores([row for row in predictions[model] if row["month"] <= "2024-12"])
                  for model in MODELS}
    chosen = min(MODELS, key=lambda model: validation[model]["maePoints"])
    test_rows = {model: [row for row in predictions[model] if row["month"] >= "2025-01"]
                 for model in MODELS}
    test = {model: scores(rows) for model, rows in test_rows.items()}
    if any(result["months"] != 21 for result in test.values()):
        raise ValueError("Held-out test month count differs")
    report = {
        "status": "historical_backtest", "target": "SIR 7-Day on-time percentage without boat",
        "sourceVersion": family["version"], "sourceThrough": months[-1],
        "sourceUrl": family["sourceUrl"],
        "assumption": "Each origin uses all prior published monthly values as if the preceding month were available. Actual publication lag was not simulated. ARIMA and SARIMA orders were fixed before comparing validation results.",
        "validationPeriod": {"first": "2024-01", "last": "2024-12"},
        "testPeriod": {"first": "2025-01", "last": "2026-09"},
        "selection": chosen, "models": [
            {"id": model, "label": LABELS[model], "validation": validation[model], "test": test[model]}
            for model in MODELS],
        "heldOutPredictions": test_rows[chosen],
        "publication": "No current or future OTP forecast is published by this test.",
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"PASS: selected {LABELS[chosen]} on 12 validation months")
    for model in report["models"]:
        print(f"{model['label']}: validation MAE {model['validation']['maePoints']:.3f} pp; "
              f"test MAE {model['test']['maePoints']:.3f} pp")
    print(f"PASS: 21 held-out months through 2026-09 -> {args.output}")


if __name__ == "__main__":
    main()
