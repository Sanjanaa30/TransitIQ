# Daily ridership: first bounded extract

## Why this source comes next

The monthly sample proved the full Bronze-to-JSON path. The daily source adds a new rule: a published row can have a blank `count`. A blank is missing information, not zero riders. This source will later support daily trends, busiest observed days and averages for Tabs 2 and 3.

Source: [MTA Daily Ridership and Traffic: Beginning 2020](https://data.ny.gov/d/sayj-mze2), ID `sayj-mze2`.

## First run

The first fixed window is **October 23–26, 2020**. It is four travel dates across Subway, SIR, LIRR and MNR, so the expected structure is **16 mode-date rows**. Prior source checks found blank SIR counts on October 24 and 25. We will verify that behavior again in the extracted snapshot instead of assuming the source has not been revised.

The [daily ingestion script](../../sample_tests/daily_ridership/local/daily_ridership.py) fetches only this bounded window. It checks dates, service labels, unique mode-date keys and nonnegative present counts, and writes the original response bytes plus a manifest under `E:\TransitIQ\data\pilots\daily_ridership\bronze\run_id=...`. The manifest records the publisher's row-update time, retrieval time, requested dates, row count, missing-count row count and SHA-256 for each response page.

Run in PowerShell from `E:\TransitIQ`:

```powershell
& 'E:\TransitIQ\.venv\Scripts\python.exe' 'E:\TransitIQ\sample_tests\daily_ridership\local\daily_ridership.py' --start-date 2020-10-23 --end-date 2020-10-26
```

The user ran this extract on November 11, 2026. It reported **16 rows** and **2 missing counts**, with source update time `2026-11-10T23:07:37+00:00`. The original response confirms that the two missing `count` fields belong to **SIR on October 24 and 25, 2020**. The response was 1,030 bytes, with SHA-256 `48a9280391425e634175b2dd07d719a86ea137dfa03de42338b0cfba0bf8804a`.

The [daily Bronze uploader](../../sample_tests/daily_ridership/local/upload_daily_bronze.py) checked the exact run folder and uploaded both `response.json` (1,030 bytes) and `manifest.json` (871 bytes) to ADLS. The [daily Silver notebook](../../sample_tests/daily_ridership/databricks/10_build_daily_silver_sample.py) then created or verified the Delta sample table at `silver/tables/mta_daily_ridership_sample`. The user confirmed **16 rows: 14 published estimates and two missing SIR values**. The independent [daily Silver quality notebook](../../sample_tests/daily_ridership/databricks/10_validate_daily_silver_sample.py) passed for Delta version 0 and wrote a 1,790-byte report at `silver/quality/mta_daily_ridership_sample/run_id=20261111T173442Z-8ba59e7c/report.json`. The [daily Gold notebook](../../sample_tests/daily_ridership/databricks/11_build_daily_gold_sample.py) created a four-row external Delta table at `gold/tables/daily_ridership_sample_summary`. SIR has `valid_days = 2`, `missing_days = 2`, and a null `complete_period_average`. The [daily JSON export notebook](../../sample_tests/daily_ridership/databricks/12_export_daily_gold_sample.py) completed the package at `gold/exports/daily_ridership_sample/run_id=20261111T173442Z-8ba59e7c`: `metrics.json` is 3,098 bytes, `manifest.json` is 444 bytes, four service rows, SHA-256 `5ddfcb603130da5545d01e5e02074502f88263be194ba76ebfc5c4e47536c9ba`. This is still a four-day sample; full supported history comes in Level 5.

## Later daily metrics

Silver will store one typed row per `mode + travel date` and retain a missing-value state. An average will divide the sum of valid daily estimates by the number of days with a valid value for that mode. Gold will show both valid days and expected days. It will not infer a 2019 daily baseline from this source, which begins in 2020.
