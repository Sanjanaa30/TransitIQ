# TransitIQ pilot code

These files record the small Level 2 and Level 3 exercises. They use fixed sample dates and source IDs. They are **not** the full-history or scheduled Level 5 jobs.
Their local input and output files are explained in [`data/README.md`](../data/README.md).

## Where to start

| Folder | What it tested | Result |
| --- | --- | --- |
| `monthly_ridership/` | January–May 2019, four services | 20 source rows through Bronze, Silver, quality, Gold and JSON |
| `daily_ridership/` | October 23–26, 2020, four services | 16 rows; two SIR counts are missing, not zero |
| `hourly_entries/` | April 1, 2025, three selected Subway/SIR complexes | 616 fare-category rows through checked Gold |
| `shared_local/` | Safe upload of checked files to ADLS | Stops if an existing remote file differs |

Within each family, `local/` contains laptop-run pilot code. `databricks/` contains code copied into Databricks notebooks. A local file is not a second required processing job for a future pipeline.

## Run order of each pilot

| Order | Monthly ridership | Daily ridership | Hourly entries |
| --- | --- | --- | --- |
| 1. Fetch local Bronze | `local/monthly_ridership.py` | `local/daily_ridership.py` | `local/hourly_entries_2025.py` |
| 2. Check and upload Bronze | `local/upload_bronze.py` | `local/upload_daily_bronze.py` | `local/upload_hourly_bronze.py` |
| 3. Build Silver in Databricks | Built interactively; `databricks/09_read_monthly_bronze.py` shows the source read | `databricks/10_build_daily_silver_sample.py` | `databricks/10_build_hourly_silver_sample.py` |
| 4. Check Silver | `databricks/10_validate_monthly_silver.py` | `databricks/10_validate_daily_silver_sample.py` | `databricks/10_validate_hourly_silver_sample.py` |
| 5. Build Gold | `databricks/11_build_monthly_gold_sample.py` | `databricks/11_build_daily_gold_sample.py` | `databricks/11_build_hourly_gold_sample.py` |
| 6. Export JSON | `databricks/12_export_monthly_gold_sample.py` | `databricks/12_export_daily_gold_sample.py` | No export in this pilot |

The monthly pilot also includes older **local** experiments:
`read_bronze_adls.py` → `monthly_silver.py` → `monthly_quality.py` →
`upload_silver.py` → `monthly_gold.py` → `upload_gold.py`. The local test `test_monthly_quality.py` checks that bad data is rejected. These files are kept for learning; the future full-data pipeline will use Databricks for Silver, quality, and Gold. The monthly Databricks Silver table was built interactively, so there is no saved monthly Silver-build notebook here.

## Safety rules

- Source row counts are records, not rider totals.
- Preserve publisher decimal values; missing values never become zero.
- Never add SIR to the published Subway grouping, which already includes SIR.
- Inspect `manifest.json` and quality results before treating a run as valid.
- Do not run an uploader with `--upload` unless you intend to write to ADLS.

The complete histories and reusable jobs will be built separately in Level 5.
