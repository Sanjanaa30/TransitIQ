# Phase 11: first SQL table

**Historical prototype note:** This page records the earlier managed 20-row sample table. The current revised Phase 11 uses a separate [external Gold Delta summary](11_gold_delta_sample.md) in ADLS. The Silver external location was read-only during the original SQL test and was later changed to a writable location for the Silver Delta table.

## What we built

The initial Azure SQL Database free-offer deployment could not be completed under this Azure for Students subscription: the allowed regions either denied server creation or did not support the free-limit database. We therefore used the existing Azure Databricks workspace for the **first SQL example**. This is a project architecture change for the prototype; it does not claim that Azure SQL Database was deployed.

| Layer | First example |
| --- | --- |
| ADLS Silver | `transitiq/silver/mta/monthly-ridership/run_id=20261101T162309Z-410100b3/records.jsonl` |
| Databricks external location | `loc_transitiq_silver`, read-only, with file events disabled |
| SQL warehouse | `wh-transitiq-dev`, Serverless 2X-Small, 5-minute auto-stop, one cluster |
| Managed Delta table | `dbw_transitiq_dev_3847.transitiq_dev.monthly_ridership_sample` |

The Databricks access connector `ac-transitiq-adls-dev` uses a system-assigned managed identity. It has Storage Blob Data Contributor on the `transitiq` container and Storage Blob Delegator on the storage account. The latter was required for a user delegation key when SQL read the ADLS file. The Silver external location itself remains read-only.

The SQL warehouse uses Azure student credit when running. Stop it after queries; the 5-minute auto-stop is a fallback, not a spending cap.

## Why we created a table

The first successful SQL query used `read_files(...)` to read Silver JSONL directly. That proved SQL access but did not leave a named table. We then created a managed Delta table from the same 20 rows. A named table is easier to query repeatedly and can later be joined to other curated families. The managed table is stored in Databricks-managed storage; the source Silver file remains in our ADLS account.

The table is explicitly named `monthly_ridership_sample` because it holds only January-May 2019. It is not the complete 2019-2026 history. Future loads need a separate, repeatable merge/backfill design; the `CREATE TABLE IF NOT EXISTS` used for this small one-time sample does not implement ongoing updates.

## What we verified

| Service | Rows | Distinct months | Sum of monthly estimates |
| --- | ---: | ---: | ---: |
| LIRR | 5 | 5 | 36,925,140.89 |
| MNR | 5 | 5 | 34,492,643.67 |
| SIR | 5 | 5 | 1,865,835.00 |
| Subway | 5 | 5 | 700,385,694.00 |

All totals match the validated Silver file. These are **published monthly ridership estimates**. The Subway source grouping includes SIR, so a combined Subway-plus-SIR number would double count SIR.

## What remains for the full serving layer

This first table demonstrates SQL access and a checked load. The remaining source families still need their own ingestion, cleaning, quality, table, and metric rules. The full supported history will be loaded in manageable batches in Phase 19. Table update behavior, cross-family joins, permissions, query cost, and publication from an automated SQL job must be checked before calling the full serving layer complete.
