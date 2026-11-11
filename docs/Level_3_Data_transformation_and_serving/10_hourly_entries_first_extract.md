# Hourly Subway/SIR entries: first bounded extract

## Why this source comes next

Monthly ridership answers service-month questions. Daily ridership answers service-date questions. The hourly source adds **local hour, station complex, payment method and fare category**. It will support the Rider Explorer and fare-entry parts of Fare Intelligence, and later the Subway station-complex forecast.

The first release to process is [MTA Subway Hourly Ridership: Beginning 2025](https://data.ny.gov/d/5wq4-mkjj), dataset ID `5wq4-mkjj`. The 2017–2019 and 2020–2024 releases belong to the same family and will be checked with the same model after this first extract. These data describe measured fare entries, not unique people or live station occupancy. SIR coverage is limited to measured fare-control locations; no SIR-wide station ranking follows from it.

## First run

The pilot selects **April 1, 2025**, and three already inspected complexes: Subway `612` and SIR `501` and `502`. The [hourly ingestion script](../../sample_tests/hourly_entries/local/hourly_entries_2025.py) first asks the source how many filtered rows exist. It stops above 2,000 rows, fetches pages of at most 250, and verifies the final number, source revision timestamp, key uniqueness, nonnegative numeric measures and the three mode/complex combinations. It writes the original selected response fields and a manifest locally under `data/pilots/hourly_entries/bronze/run_id=.../`.

Run from PowerShell in `E:\TransitIQ`:

```powershell
& 'E:\TransitIQ\.venv\Scripts\python.exe' 'E:\TransitIQ\sample_tests\hourly_entries\local\hourly_entries_2025.py'
```

The user ran this extract on November 11, 2026. It returned **616 source rows** in pages of 250, 250 and 116. Local inspection counted 252 rows for Subway complex `612`, 233 for SIR `501`, and 131 for SIR `502`. The source reported a row-update time of `2026-11-04T15:52:25+00:00`. The number of **source rows is not the number of riders**: a row is an hour × mode × complex × payment method × fare category. The `ridership` value is the estimate carried by that row. Keep `transfers` separate until the publisher's definition and intended metric are checked.

The [hourly Bronze uploader](../../sample_tests/hourly_entries/local/upload_hourly_bronze.py) verified all three saved page checksums, row grain and complex coverage, then uploaded the three response files and 1,542-byte manifest to ADLS. The [hourly Silver notebook](../../sample_tests/hourly_entries/databricks/10_build_hourly_silver_sample.py) preserved the local hour text and created a 616-row Delta sample table at `silver/tables/mta_hourly_entries_2025_sample`. The user confirmed the saved row counts: 252 for Subway `612`, 233 for SIR `501`, and 131 for SIR `502`. The independent [hourly Silver quality notebook](../../sample_tests/hourly_entries/databricks/10_validate_hourly_silver_sample.py) passed for Delta version 0 and wrote a 1,893-byte report. It confirmed 24 observed local hours for Subway `612` and SIR `501`, and 21 for SIR `502`. The [hourly Gold notebook](../../sample_tests/hourly_entries/databricks/11_build_hourly_gold_sample.py) then created three checked complex summaries. Their estimated entries were 47,968 for Subway `612`, 7,709 for SIR `501`, and 547 for SIR `502`; transfer subsets were 506, 2,134 and 70 respectively. OMNY plus MetroCard estimates reconcile to each complex's entry estimate. These are **selected-complex sample results**, not system totals or a complete ranking.

The monthly and daily samples have already demonstrated the checked JSON export pattern. We will not create another one-day pilot package merely to repeat it. Next, generalize hourly ingestion, Silver rules and quality checks across the three release IDs, then use bounded partitions for the actual history. Source-specific quality reports remain required for each production partition. Full-period ingestion and incremental refresh belong to Level 5.
