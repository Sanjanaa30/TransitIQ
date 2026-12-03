# LIRR occupancy: AWS load status

## What the two sources mean

| Source | One row | Supported history to consider |
| --- | --- | --- |
| [Trip occupancy](https://data.ny.gov/d/73th-g5ad) | One supported LIRR train trip and its highest onboard load | July 2022–September 2026 |
| [Stop occupancy](https://data.ny.gov/d/hb2b-cimm) | Onboard load after one stop of a supported LIRR trip | January 2024–September 2026 |

These are onboard loads, not the number of people who boarded at each stop. The stop source covers supported loadweigh trains, not every LIRR trip. Keep missing loads; never turn them into zero. A flagged estimate is separate from a reported load.

## Completed AWS months

| Source month | Bronze rows | Bronze compressed pages | Silver Parquet | Quality and Gold | Athena |
| --- | ---: | ---: | ---: | --- | --- |
| Trip, July 2022 | 9,667; 607 missing maxima | 413,382 bytes | 225,841 bytes | Passed; 43 trips above 80% | 9,667 rows matched |
| Trip, August 2022 | 15,134; 719 missing maxima | 650,471 bytes | 344,710 bytes | Passed; 54 trips above 80% | 15,134 rows matched |
| Trip, September 2022 | 14,762; 839 missing maxima | 633,693 bytes | 334,768 bytes | Passed; 153 trips above 80% | 14,762 rows matched |
| Trip, October 2022 | 14,845; 852 missing maxima | 635,506 bytes | 340,209 bytes | Passed; 169 trips above 80% | 14,845 rows matched |
| Trip, November 2022 | 14,143; 893 missing maxima | 606,232 bytes | 326,900 bytes | Passed; 209 trips above 80% | 14,143 rows matched |
| Trip, December 2022 | 14,854; 620 missing maxima | 641,982 bytes | 337,952 bytes | Passed; 123 trips above 80% | 14,854 rows matched |
| Trip, March 2023 | 21,959; 1,256 missing maxima | 884,107 bytes | 475,402 bytes | Passed; 390 trips above 80% | 21,959 rows matched |
| Trip, April 2023 | 20,674; 1,337 missing maxima | 831,302 bytes | 449,208 bytes | Passed; 234 trips above 80% | 20,674 rows matched |
| Trip, May–December 2023 | Counts not supplied | Sizes not supplied | Sizes not supplied | User reported resumed run completed | User reported all passed |
| Trip, January–December 2024 | Counts not supplied | Sizes not supplied | Sizes not supplied | User reported all 12 months completed | User reported all passed |
| Trip, January–December 2025 | Counts not supplied | Sizes not supplied | Sizes not supplied | User reported all 12 months completed | User reported all passed |
| Trip, January–September 2026 | Counts not supplied | Sizes not supplied | Sizes not supplied | User reported all 9 months completed | User reported all passed |
| Stop, January 2024 | 244,928 across 21,617 trips | 3,349,247 bytes | 1,349,841 bytes | Passed; 127,790 reported, 75,177 flagged estimates, 41,961 unavailable | 244,928 rows matched |
| Stop, February 2024 | 228,939 across 19,965 trips | 3,219,444 bytes | 1,302,119 bytes | Passed; 126,486 reported, 65,078 flagged estimates, 37,375 unavailable | 228,939 rows matched |
| Stop, March–December 2024 | 2,406,402 | 33,873,960 bytes | 13,714,543 bytes | All 10 months passed; 1,366,256 reported, 624,063 flagged estimates, 416,083 unavailable | All 10 monthly counts matched |
| Stop, January–December 2025 | Counts not supplied | Sizes not supplied | Sizes not supplied | User reported all 12 months passed | User reported all passed |
| Stop, January–September 2026 | Counts not supplied | Sizes not supplied | Sizes not supplied | User reported all 9 months passed | User reported all passed |

**2024 stop total:** 2,880,269 rows. Bronze compressed pages occupy 40,442,651 bytes and Silver Parquet occupies 16,366,503 bytes across the 12 monthly files. The load states are 1,620,532 reported, 764,318 flagged estimates, and 495,419 unavailable; they sum to the source row count.

The 2023 trip runner reached May, so January–April passed its Bronze, Silver, Gold, and Athena steps. January and February counts were not supplied. May initially stopped on a source HTTP 500 before Bronze upload; a bounded retry was added and the user reported the resumed May–December run completed. The 2023 row counts remain to be recorded.

Each Bronze month has compressed JSON pages and a completion manifest in S3. Silver stores one typed Parquet row per source trip or trip stop, with essential analysis fields. Stop Bronze saves selected essential fields rather than per-car details. Gold saves a small month summary, and Athena reads the approved Silver version through a month partition. The tables are `transitiq_dev.lirr_trip_occupancy` and `transitiq_dev.lirr_stop_occupancy`.

## Backfill status and later updates

Run from `E:\TransitIQ` after `aws login --profile transitiq`. The runner skips an already completed Bronze month, checks its Silver and Gold files, and reconciles its Athena partition. It stops at the first failed month so the command can be rerun.

The planned trip history (July 2022–September 2026) and stop history (January 2024–September 2026) have been reported complete. Future source revisions need an explicit new version and a deliberate Athena partition change; the current runner stops if it sees two complete Bronze runs for one month. No schedule is on.

**December 3 S3 audit:** all **51 trip months** and **33 stop months** have matching Bronze source counts, Silver Parquet hashes, passed quality reports, and Gold metric hashes. This verifies the earlier completion reports through September 2026. Run the read-only check again with:

```powershell
& .\.venv\Scripts\python.exe -m src.transitiq.operations.audit_occupancy --bucket transitiq-data-3847-2026-830460571487-us-east-1-an --profile transitiq --region us-east-1
```
