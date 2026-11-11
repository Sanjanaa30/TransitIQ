# Revised Phase 9: Databricks access and processing structure

**Status (2026-11-07): Initial access setup and Bronze read verified.** This is the revised Phase 9 plan. The older [first Silver dataset note](09_first_silver_dataset.md) records a local Python proof of concept, not completion of the revised Silver Delta work.

## What each service does

| Component | Job in this project |
| --- | --- |
| ADLS `transitiq` filesystem | Stores Bronze originals and the first Silver Delta table; Gold Delta is planned. |
| ADF | Coordinates source collection and, in Level 5, Databricks processing jobs. |
| Databricks | Reads Bronze, cleans rows with PySpark, stores Delta tables, runs SQL, and produces Gold results. |
| Unity Catalog | Stores table definitions and access rules; an external table points to its ADLS path. |

## Access paths

| ADLS directory | Unity Catalog external location | Credential | Rule |
| --- | --- | --- | --- |
| `bronze/` | `loc_transitiq_bronze` | `cred_transitiq_adls_read` | Read-only; source responses are never modified by Databricks. |
| `silver/` | `loc_transitiq_silver` | `cred_transitiq_adls_write` | Read/write for checked Silver Delta outputs. |
| `gold/` | `loc_transitiq_gold` | `cred_transitiq_adls_write` | Read/write for checked Gold Delta and publication outputs. |

The credentials use the existing `ac-transitiq-adls-dev` access connector and managed identity. File events are disabled for these initial bounded jobs. The underlying ADLS role is Storage Blob Data Contributor on the `transitiq` container, plus Storage Blob Delegator at storage-account scope. Unity Catalog read-only restrictions protect the Bronze external location.

## First source and table paths

The first source is MTA Monthly Ridership / Traffic, ID `xfre-bxip`. Its verified Bronze file is:

```text
bronze/mta/monthly-ridership/source_id=xfre-bxip/ingest_date=2026-11-01/run_id=20261101T162309Z-410100b3/response.json
```

The first Silver Delta table uses:

| Item | Confirmed value |
| --- | --- |
| Unity Catalog name | `dbw_transitiq_dev_3847.transitiq_dev.silver_monthly_ridership` |
| Authoritative ADLS path | `silver/tables/mta_monthly_ridership/` |
| Grain and key | One service-month; unique `(service_id, month_start)` within a validated dataset version. |

The Delta directory is separate from the earlier `silver/mta/monthly-ridership/run_id=.../records.jsonl` proof-of-concept file. The registered table has 20 rows and reports `format = delta` at the specified ADLS path. The four stored service totals match the checked transformation; a saved-table gate also passed row count, unique service-month keys, valid required values, and row-by-row reconciliation. Do not register the same Delta files at a second table path or copy the full table into managed storage. The first Gold Delta table is documented in [Phase 11 Gold summary](11_gold_delta_sample.md).

## Run parameters and checks

| Parameter | First run value | Purpose |
| --- | --- | --- |
| `source_id` | `xfre-bxip` | Identify the official source. |
| `ingest_date` | `2026-11-01` | Select the captured Bronze extraction. |
| `run_id` | `20261101T162309Z-410100b3` | Select an immutable Bronze run. |
| `expected_rows` | `20` | Reconcile the bounded January-May 2019 sample. |
| `catalog` / `schema` | `dbw_transitiq_dev_3847` / `transitiq_dev` | Register the first table. |

The [source-format notebook](../../sample_tests/monthly_ridership/databricks/09_read_monthly_bronze.py) is stored in project code. It has no secrets. The first Databricks SQL read returned 1,538 bytes and the Bronze manifest SHA-256 checksum. The first PySpark read returned 20 rows with `month`, `agency`, and `ridership` string fields. Those fields were typed and validated before the Silver Delta write. The [saved quality notebook](../../sample_tests/monthly_ridership/databricks/10_validate_monthly_silver.py) later wrote a report approving the bounded monthly Silver sample. Full-history jobs still need reusable parameters and broader checks.

Use bounded notebook runs and stop SQL warehouses when idle. Azure for Students credit and the existing budget alert must be reviewed during longer runs; an alert is a warning rather than a hard compute limit.
