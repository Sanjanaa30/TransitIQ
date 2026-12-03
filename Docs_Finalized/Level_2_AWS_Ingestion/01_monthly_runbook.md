# First AWS family: monthly ridership

**Status (November 24, 2026):** The first full AWS run passed: **372 monthly rows**, **32 year summaries**, publisher revision `2026-11-16T22:12:48+00:00`, and Athena reconciliation across four services. The version is `20261125T015840Z-6f7c5713` (UTC run ID). The commands below are for a future checked rerun; they run from `E:\TransitIQ` in PowerShell. The example range ends at **September 2026**. Update the end month only after confirming a newer complete source month.

## 1. Prepare the local environment

```powershell
& .\.venv\Scripts\python.exe -m pip install -r requirements-aws.txt
$env:AWS_PROFILE = 'transitiq'
$env:AWS_REGION = 'us-east-1'
$env:TRANSITIQ_S3_BUCKET = '<copy the full private bucket name from S3>'
aws sts get-caller-identity --profile transitiq
```

The bucket name is the **full** name shown in S3, including its account-regional suffix. Do not paste AWS keys into code or into a committed file. The `.env.example` lists setting names; the scripts read shell environment variables directly.

The `boto3[crt]` dependency is required for Python to use the credentials created by `aws login`. The AWS CLI can work even when that Python dependency is missing.

## 2. Collect the full checked monthly range

```powershell
& .\.venv\Scripts\python.exe -m src.transitiq.ingestion.monthly_ridership --start-month 2019-01 --end-month 2026-09 --upload
```

The collector asks the public source for the four selected services. It requires exactly one nonnegative estimate for every requested service-month, checks the source revision before and after collection, and stops if the response is missing, duplicated, too large, or changing. It saves one `response-page-0001.json` object and then `manifest.json` under a unique Bronze run folder. **The manifest is the completion marker.** Copy the printed S3 manifest path for the next step.

This is the full requested range, not another small source pilot. The earlier extract had **372 rows**; the new run must report the checked count it actually found for the selected range.

## 3. Build one checked Silver and Gold version

Use the Bronze run folder printed in step 2, without `/manifest.json`:

```powershell
& .\.venv\Scripts\python.exe -m src.transitiq.processing.monthly_ridership --bronze-run 's3://<bucket>/bronze/mta/monthly-ridership/source_id=xfre-bxip/period=2019-01_to_2026-09/run_id=<run_id>' --publish
```

The processor checks the saved bytes against the manifest, parses dates and decimal estimates, writes typed Silver Parquet, reconciles the annual summaries, writes a quality report, and saves Gold JSON. It writes the **Gold manifest last**. Every output uses the Bronze run ID as its version. A retry accepts identical existing objects and stops if they differ.

Outputs appear at these prefixes:

```text
silver/mta/monthly-ridership/version=<run_id>/records.parquet
quality/mta/monthly-ridership/version=<run_id>/report.json
gold/monthly-ridership/version=<run_id>/metrics.json
gold/monthly-ridership/version=<run_id>/manifest.json
```

The code does not switch a website to this version. The last approved version can therefore remain available if a future run fails.

## 4. Query the checked version

Run the small verifier using the exact run ID printed in steps 2–3:

```powershell
& .\.venv\Scripts\python.exe -m src.transitiq.processing.verify_monthly_athena --bucket '<full bucket name>' --run-id '<run_id>' --profile transitiq --region us-east-1
```

It uses [monthly_ridership.sql](../../sql/monthly_ridership.sql) to create the database and table, places Athena query results under `athena-results/monthly-ridership/` in the same bucket, and compares the four service counts and totals with the saved quality report. The table points to **one version prefix**, so a later rerun cannot silently double the rows. If a table already points at another version, the verifier stops rather than switching it without review.

The monthly family passed all four steps above. The [daily family](02_daily_runbook.md) has also passed. Other families and Level 5 operational controls remain to be built.

The immutable S3 write uses the SDK's conditional `IfNoneMatch` option; see the [official S3 PutObject reference](https://docs.aws.amazon.com/boto3/latest/reference/services/s3/client/put_object.html). The table syntax follows the [Athena CREATE TABLE reference](https://docs.aws.amazon.com/athena/latest/ug/create-table.html).
