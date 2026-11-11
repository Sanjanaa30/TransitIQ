# Level 3: Databricks transformation and serving

**Plan confirmed 2026-11-07.** We will complete the data backend before the website. The order is **Level 3 → Level 5 → Level 7 → Level 4 → Level 8 → Level 9**.

The earlier 20-row monthly ridership work is a **proof of concept** across the layers. It does not complete the revised phases for all required source families. The existing `09_`, `10_`, `11_`, and `12_` notes record that proof of concept and its local Python/Databricks checks.

| Revised phase | Job | Completion evidence | Current status |
| --- | --- | --- | --- |
| 9: Access and processing structure | Databricks reads ADLS Bronze through a governed external location; code and paths are organized | A checked Bronze read without another permanent raw copy | Initial setup complete for the monthly sample; paths and permissions are recorded in [Phase 9 structure](09_databricks_structure.md). |
| 10: Silver Delta | Clean and validate each required source family; keep source-specific grain and value states | Reproducible Silver Delta tables in defined ADLS paths, with quality reports | Monthly and daily ridership samples are stored as external Silver Delta tables in ADLS. Both quality gates passed for version 0. Other source families remain. |
| 11: Gold Delta and SQL | Build approved shared metrics, dimensions, and views | Queried Gold tables/views with reconciled totals and coverage | Monthly, daily and [hourly](10_hourly_entries_first_extract.md) sample Gold tables were created in ADLS. Daily Gold records two missing SIR days and leaves its complete-period average blank; hourly Gold carries observed-hour coverage. Other families and full-period metrics remain. |
| 12: Website outputs | Export small, documented JSON from Gold and validate complete versions | Reproducible, checked output packages for the planned tabs | Monthly and daily ridership sample packages were created in ADLS with four rows each and complete manifests. Other tab outputs remain. |

## Where queries happen

Databricks SQL is the analytical query layer. We can use SQL to check Bronze/Silver records, and Phase 11 uses it to join validated families and calculate Gold results. Phase 19 loads the supported 2019–2026 history; Phase 20 schedules and monitors the prepared jobs. Level 7 adds the [coming-week hourly Subway entry forecast](../Level_7_Forecasting/README.md) to checked Gold outputs. The later website reads exported JSON rather than running a Databricks query for each visitor.

## Completed pilot evidence

The read-only `loc_transitiq_bronze` external location was created with the existing `cred_transitiq_adls_read` credential. Databricks SQL read the original `response.json` as 1,538 bytes and returned SHA-256 `230197f49c1f4651705c3a612fa0ba6391b7c3f1a19d51a9eab4bf2bd24529fc`, matching its Bronze manifest. A serverless PySpark notebook read 20 records with the expected `month`, `agency`, and `ridership` string columns. The reusable source-format notebook is [09_read_monthly_bronze.py](../../sample_tests/monthly_ridership/databricks/09_read_monthly_bronze.py).

The user created a separate writable credential and configured Silver and Gold external locations with it. Bronze remains read-only. The first Silver Delta path and execution parameters are in [Phase 9 structure](09_databricks_structure.md). The saved monthly table has 20 rows and reconciles to the checked transformation. The [Databricks quality notebook](../../sample_tests/monthly_ridership/databricks/10_validate_monthly_silver.py) wrote and read back a 1,449-byte report, approving Silver Delta version 0 for this bounded sample. The [Gold notebook](../../sample_tests/monthly_ridership/databricks/11_build_monthly_gold_sample.py) created an external Delta table with four approved January-May 2019 totals. The [JSON export notebook](../../sample_tests/monthly_ridership/databricks/12_export_monthly_gold_sample.py) then wrote `metrics.json` and a complete `manifest.json` in ADLS. This closes the first sample path through Bronze, Silver, quality, Gold and output. The [daily ridership sample](10_daily_ridership_first_extract.md) also completed this path, preserving two missing SIR days and publishing a null complete-period average. The [hourly Subway/SIR pilot](10_hourly_entries_first_extract.md) reached checked Gold for three measured complexes.

## Handoff to Level 5

These are bounded pilots, not complete source-family pipelines. Level 5 will turn their checks into reusable jobs, load supported history in manageable partitions, and add the remaining selected families one at a time. Each family needs its own grain, missing-value rules, coverage checks, and Gold calculations before its dashboard answers are available. Keep the original source responses and run metadata in ADLS; use Databricks to clean, check, and query the data.

Start with manual, bounded runs and inspect storage and compute use. The user chose to keep regular alert and forecast automation **off until the dashboard is ready**. Historical and slowly changing sources can be refreshed when their publisher updates; the exact unattended ingestion method, trigger frequency, and forecast refresh rules still need to be tested within the student-credit constraint.
