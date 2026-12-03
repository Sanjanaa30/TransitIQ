# Hourly entries: first AWS window

**Status:** The April 1–3, 2019 AWS Bronze window passed. Its run ID is `20261125T022557Z-ddda95b4`. It saved 30,227 complex-hour rows, 2,968 fare-group rows, and one independent total row. Each summary represents the same 175,649 detailed source records and 17,188,874 estimated entries. Use the [official 2017–2019 release](https://data.ny.gov/d/t69i-h2me). Silver and Gold are still pending.

## Run one checked window

From `E:\TransitIQ` in PowerShell:

```powershell
& .\.venv\Scripts\python.exe -m src.transitiq.ingestion.hourly_aggregates --start-date 2019-04-01 --end-exclusive 2019-04-04 --bucket transitiq-data-3847-2026-830460571487-us-east-1-an --profile transitiq --region us-east-1 --upload
```

`--end-exclusive 2019-04-04` means the request includes April 1, 2, and 3. The source computes a complex-hour response and a fare-group response. The collector also requests an independent total. All three must agree on the number of detailed source rows represented and estimated entries. The collector checks group keys, dates, estimates, response limits, and publisher revision before uploading anything.

The S3 Bronze folder contains `complex_hour.json`, `fare.json`, `source_total.json`, and a `manifest.json` written last. The manifest records the exact request URLs, source revision, row counts, entry totals, byte counts, and hashes. **It is the completion marker.** This approach saves source-side summary responses; it does not copy every detailed fare-entry record.

The command passed and its manifest was saved at:

```text
s3://transitiq-data-3847-2026-830460571487-us-east-1-an/bronze/mta/hourly-entries-aggregates/source_id=t69i-h2me/start_date=2019-04-01/end_exclusive=2019-04-04/run_id=20261125T022557Z-ddda95b4/manifest.json
```

## Finish April 2019 in Bronze

Run this once from `E:\TransitIQ`:

```powershell
& .\.venv\Scripts\python.exe -m src.transitiq.ingestion.backfill_hourly_month --month 2019-04 --bucket transitiq-data-3847-2026-830460571487-us-east-1-an --profile transitiq --region us-east-1 --upload
```

The month runner reads and rechecks the saved April 1–3 response, then collects the remaining nine three-day windows. It requires the same publisher revision across the month, checks each window's two summaries against its independent total, and writes a month manifest only after all ten windows pass. If interrupted, rerunning reuses completed windows with matching revision. If the source revision changes, it stops instead of combining different source snapshots. The final `Month manifest:` path is the input for the coming Silver step. Scheduling remains off.

## Build checked Silver and Gold for one month

April–December 2019 Bronze months were reported complete, and their S3 object sizes were checked. The AWS processor reads an approved month manifest, rechecks every saved window, rolls repeated fare-group keys up to the month, and writes two typed Silver Parquet files plus a quality report and Gold JSON. It keeps local hours as local labels without inventing a UTC offset. The Gold file contains service totals, complex totals, hour-of-day profiles, payment mix, and fare categories. The two summary views describe the same entries and must each match the same month total.

The read-only April check passed: **298,831 complex-hour rows** and **2,972 monthly fare groups** each represented **1,692,386 source rows** and **145,201,322 estimated entries**. The two Parquet data files together were **811,395 bytes** in this check. Nothing was published by that read-only check.

To publish April, run:

```powershell
& .\.venv\Scripts\python.exe -m src.transitiq.processing.hourly_month --month 2019-04 --bucket transitiq-data-3847-2026-830460571487-us-east-1-an --profile transitiq --region us-east-1 --publish
```

Check the final `PASS: complete Silver and Gold month` line before processing May–December. Each month keeps its own Bronze set ID and output paths; a different publisher revision cannot silently overwrite an approved month.
