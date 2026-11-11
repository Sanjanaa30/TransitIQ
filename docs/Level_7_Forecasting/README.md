# Level 7 — Subway hourly entry forecasting

**Plan agreed on 2026-11-11; no model has been trained or published yet.** Level 7 comes after Level 5 has loaded and checked the supported hourly history. The result will appear in the Rider & Ridership Explorer after evaluation.

## The question

**How many estimated fare entries do we expect at a selected NYC Subway station complex during each hour of the coming week?**

The forecast covers **Subway station complexes with sufficient checked history**. It does not predict unique people, train crowding, line boardings, all SIR stations, or live next-hour demand.

## What we will show

1. **Hourly forecast:** The predicted estimated entries for each eligible local hour in the next seven days at the selected complex.
2. **Expected busiest hours:** Rank those future hours using the forecast. Tab 2's existing busiest-hour view ranks *past observed* hours; label the future ranking clearly as predicted.
3. **Compared with usual:** Compare each prediction with a defined historical baseline for the *same complex, weekday and hour*. We will define the baseline window and a meaningful difference threshold before using “busier than usual.”
4. **Accuracy:** After the MTA publishes the matching observations, compare predictions with them. Report error by complex, weekday versus weekend, and hour; show the number of eligible observations behind each score. This is model evaluation, not a promised level of accuracy.

## How we will build it

1. Use the [2017–2019](https://data.ny.gov/d/t69i-h2me), [2020–2024](https://data.ny.gov/d/wujg-7c2s), and [2025 onward](https://data.ny.gov/d/5wq4-mkjj) hourly Subway releases after their full-period coverage and schema differences have been checked in Levels 3 and 5. Sum eligible `ridership` values across payment and fare categories at the **complex-hour** grain. Transfers are already included in ridership; do not add them again.
2. Join the checked station-complex and local-calendar references. Preserve missing hours as missing, check source revisions, and handle New York daylight-saving transition hours without inventing observations.
3. Split training and evaluation by time so future observations never enter a past forecast. Compare simple historical or same-hour-last-week baselines with the proposed linear-regression and XGBoost models. Track runs, features, dates and results with MLflow if it is available within the project cost constraint.
4. Choose the best defensible method based on held-out dates and coverage. If a complex has insufficient history or the result is not reliable, withhold its forecast; a simple baseline may be the chosen method if it performs best.
5. Produce a checked Gold forecast output with the selected complex, forecast hour, predicted entry count, historical baseline, data-through date, source/release names, model version, generation time, and evaluation summary. Export a small versioned file for the dashboard.

## Timing and display rules

The [MTA hourly data overview](https://data.ny.gov/api/views/wujg-7c2s/files/4c240b27-4ad8-4677-b102-fc93a0069d9d?download=true&filename=MTA_SubwayHourlyRidership_Overview.pdf) says the data is released weekly and may be revised. We will generate the coming-week forecast only after checking the latest published observations. The website must show **when the source was last updated**, **when the forecast was made**, and **which future hours it covers**. A stale source or failed quality gate blocks a new forecast; the previous valid publication remains available with its date.

**Complete when:** A time-ordered evaluation and baseline comparison are recorded, eligible complexes have reproducible forecasts, invalid or stale outputs are blocked, and the published forecast is clearly different from observed history.
