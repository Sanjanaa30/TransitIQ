# Daily ridership on AWS

**Completed November 24, 2026:** Source `sayj-mze2` was loaded from **March 1, 2020 through November 12, 2026**. The checked version is `20261125T021114Z-6e3ae4fa` (UTC run ID). It has **9,792 mode-day rows**, **32 missing SIR estimates**, and **28 mode-year summaries**. Athena reconciled all four modes with the quality report. The source revision for this run was `2026-11-24T23:12:08+00:00`.

**Current approved version, December 3, 2026:** A controlled refresh extended coverage through **December 1, 2026**. Version `20261203T155916Z-40b6782e` has **9,868 rows** and the same 32 missing SIR estimates. All 9,792 overlapping rows matched the earlier version; 76 dates-by-mode were added. Athena now reads this new version and reconciles its counts and totals. The original version above remains in S3 for rollback. The steps below document the initial load; the later refresh and safe Athena switch are recorded in the [Level 5 operations guide](../Level_5_Operations/README.md).

## What the data means

One source row is one mode on one New York travel date. The four modes are Subway, SIR, LIRR, and MNR. A blank published `count` remains **null**, not zero. The published Subway grouping includes SIR, so their totals must not be added together. The 2020 and 2026 ranges are partial calendar years. A mode-year with missing days has an available-day average but no complete-period average or weekend share.

## 1. Collect the full bounded history

Run from `E:\TransitIQ` in PowerShell using the existing `transitiq` AWS profile. The bucket argument is the **full** private S3 bucket name.

```powershell
& .\.venv\Scripts\python.exe -m src.transitiq.ingestion.daily_ridership --start-date 2020-03-01 --end-date 2026-11-12 --bucket '<full bucket name>' --upload
```

The collector requests one calendar year at a time, checks every expected mode-date key, validates nonnegative estimates, and checks that the publisher revision did not change while it collected the seven parts. It saves `response-2020.json` through `response-2026.json` under one Bronze run prefix, then writes `manifest.json` last. A folder without its manifest is incomplete. This is the full checked range, not a new pilot.

## 2. Publish Silver, quality, and Gold

Copy the **Bronze run folder** printed in step 1, omitting `/manifest.json`:

```powershell
& .\.venv\Scripts\python.exe -m src.transitiq.processing.daily_ridership --bronze-run 's3://<bucket>/bronze/mta/daily-ridership/source_id=sayj-mze2/period=2020-03-01_to_2026-11-12/run_id=<run_id>' --publish
```

The processor reads exactly the saved pages, verifies their byte counts and SHA-256 hashes, and checks the rows again. It saves one typed Silver Parquet file, a quality report, a Gold `summary.json`, and `daily_2020.json` through `daily_2026.json`. The Gold manifest is written last and lists each JSON file's hash.

```text
silver/mta/daily-ridership/version=<run_id>/records.parquet
quality/mta/daily-ridership/version=<run_id>/report.json
gold/daily-ridership/version=<run_id>/summary.json
gold/daily-ridership/version=<run_id>/daily_YYYY.json
gold/daily-ridership/version=<run_id>/manifest.json
```

The run ID keeps versions separate. A retry accepts identical objects and refuses to overwrite different bytes.

## 3. Check the SQL view

```powershell
& .\.venv\Scripts\python.exe -m src.transitiq.processing.verify_daily_athena --bucket '<full bucket name>' --run-id '<run_id>'
```

The verifier uses [daily_ridership.sql](../../sql/daily_ridership.sql) to register the exact Silver version as `transitiq_dev.daily_ridership`. It compares SQL row counts, missing counts, and estimate totals to the quality report. Athena query results go under `athena-results/daily-ridership/`. The completed run scanned **136,236 bytes** in this reconciliation query.

This is a checked historical snapshot. Later publisher dates and revisions need a new bounded version and quality approval. No schedule or website switch was activated.
