# Local data folders

This folder holds **small pilot runs on this laptop**. The full historical data will live in Azure Data Lake Storage (ADLS). Rearranging these local folders does not move or change anything in Azure.

| Folder | What belongs here |
| --- | --- |
| `pilots/monthly_ridership/` | The January–May 2019 monthly ridership experiment. |
| `pilots/daily_ridership/` | The October 23–26, 2020 daily ridership experiment. |
| `pilots/hourly_entries/` | The April 1, 2025 station-complex experiment. |
| `pilots/storage_smoke_test/` | The small text file used to test storage access. |
| `approved_samples/` | Only small, reviewed public examples we choose to share in Git. |

## Read one pilot

For example, `pilots/monthly_ridership/` follows the data through the exercise:

1. `bronze/run_id=.../` contains the original MTA response and `manifest.json`.
2. `silver/run_id=.../` contains the early local cleaned records.
3. `quality/run_id=.../` contains the early local check and decision.
4. `inputs/` contains the CSV exported from the SQL experiment.
5. `gold/run_id=.../` contains the early local JSON result.

The daily and hourly pilots currently have local Bronze files. Their later Silver and Gold pilot results were created in Databricks and ADLS.

`run_id` identifies one collection run. The manifest records its source,
retrieval time, row count, and response checksums. Local `pilots/` files are ignored by Git, including the sample input CSV and generated JSON. See [`sample_tests/`](../sample_tests/README.md) for the code that produced them.
