# Local data folders

The S3 bucket is the planned home for complete TransitIQ Bronze, Silver, quality, and Gold versions. This `data/` folder holds **small earlier local examples** and any temporary development output. It is not the source of truth for the AWS pipeline.

| Folder | Purpose |
| --- | --- |
| `pilots/monthly_ridership/` | Earlier January–May 2019 monthly exercise |
| `pilots/daily_ridership/` | Earlier October 23–26, 2020 daily exercise |
| `pilots/hourly_entries/` | Earlier April 1, 2025 selected-complex exercise |
| `pilots/storage_smoke_test/` | Earlier storage connectivity example |
| `approved_samples/` | Small reviewed examples that may be shared in Git |

Local generated files under `pilots/`, `raw/`, `silver/`, `quality/`, and `gold/` are ignored by Git. These earlier local examples are not part of the current AWS runs.

For the current AWS implementation, read the [monthly collection runbook](../Docs_Finalized/Level_2_AWS_Ingestion/01_monthly_runbook.md). It writes a versioned source response and manifest to S3, then produces checked Silver Parquet and Gold JSON from that exact run.
