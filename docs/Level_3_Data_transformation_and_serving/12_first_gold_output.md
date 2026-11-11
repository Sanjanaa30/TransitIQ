# Phase 12: first Gold JSON sample

**Verified:** The user ran the upload command successfully. `metrics.json` (3,324 bytes) and `manifest.json` (300 bytes) were uploaded to the versioned ADLS destination below. The script read each file back and compared its bytes. This verifies the first small Gold run, not website publication or a scheduled pipeline.

## What this step does

The first Gold output is a **small dashboard sample**, not a full historical publication. It covers January through May 2019 for Subway, SIR, LIRR and Metro-North. Each value is the MTA's published **monthly ridership estimate**.

The flow is:

```text
ADLS Silver (20 checked records)
  -> Databricks managed Delta table (20 records)
  -> SQL Editor query and CSV export (20 records)
  -> local validation against Silver
  -> data/pilots/monthly_ridership/gold/run_id=20261101T162309Z-410100b3/monthly_ridership_sample.json
```

The SQL export is a manual step in this first example. A later operational pipeline must automate the query/export before this can be scheduled. The JSON is first written locally under `data/pilots/monthly_ridership/gold/`, then uploaded as a checked copy in ADLS. It is not yet published to a website.

## Inputs and output

| Item | Location or value | Why it is needed |
| --- | --- | --- |
| Source | [MTA Monthly Ridership / Traffic](https://data.ny.gov/d/xfre-bxip), ID `xfre-bxip` | Names the publisher's measurement. |
| Silver run | `data/pilots/monthly_ridership/silver/run_id=20261101T162309Z-410100b3/` | Supplies the validated rows and the source refresh and retrieval timestamps. |
| Databricks table | `dbw_transitiq_dev_3847.transitiq_dev.monthly_ridership_sample` | Supplies the SQL result that is exported. |
| SQL export | `data/pilots/monthly_ridership/inputs/monthly_ridership_gold_input.csv` | Holds the 20 rows downloaded from SQL Editor. It is ignored by Git because it is generated. |
| Gold file | `data/pilots/monthly_ridership/gold/run_id=20261101T162309Z-410100b3/monthly_ridership_sample.json` | Holds the checked output for a future dashboard prototype. It is ignored by Git. |

The source rows were last updated at `2026-10-26T21:12:47+00:00` in the captured source metadata. The Bronze/Silver run retrieved them at `2026-11-01T16:23:09.862804+00:00`. Those are different from the **data coverage**, which is January-May 2019 in this sample.

## Rebuild locally

From `E:\TransitIQ` in PowerShell:

```powershell
& 'E:\TransitIQ\.venv\Scripts\python.exe' 'E:\TransitIQ\sample_tests\monthly_ridership\local\monthly_gold.py'
```

The script checks the CSV column names, the four service labels, five months per service, unique service-month keys, nonnegative decimal values, source and run IDs, and every value against Silver. If a check fails, it does not replace the existing Gold file. On success it writes the complete JSON through a temporary file and then replaces the previous local copy.

## Reading the result

The JSON contains `monthly_values` for a chart and `service_totals` for a January-May summary. Decimal estimates are encoded as strings so their cents are preserved exactly. It also contains the MTA source link, source refresh date, extraction date, units and caveats. In particular, the published Subway grouping includes SIR, so a website must not add the separate SIR total to Subway.

This sample does not support a year-over-year percentage, a recovery-versus-2019 percentage or a 2026 annual total. Those require complete and comparable periods in later loads.

## Upload this Gold version to ADLS

First review the destination without writing:

```powershell
& 'E:\TransitIQ\.venv\Scripts\python.exe' 'E:\TransitIQ\sample_tests\monthly_ridership\local\upload_gold.py'
```

Then upload with your student Azure sign-in:

```powershell
& 'E:\TransitIQ\.venv\Scripts\python.exe' 'E:\TransitIQ\sample_tests\monthly_ridership\local\upload_gold.py' --upload
```

The destination is `transitiq/gold/ridership/monthly/run_id=20261101T162309Z-410100b3/`. The upload writes `metrics.json`, reads it back, then writes `manifest.json` last as the completion marker. A rerun checks existing bytes and does not make a duplicate. The manifest includes the output checksum and row count. This is a complete **versioned ADLS output**, while final website publication comes later.
