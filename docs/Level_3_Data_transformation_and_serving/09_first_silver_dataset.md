# Phase 9 — First Silver dataset

**Status (November 7, 2026): The monthly ridership example is complete.** Other source families still need their own ingestion and Silver work before their dashboard features can use them.

## The idea

Bronze keeps the original MTA response. Silver keeps rows that our processing job has checked and named consistently. One Silver row still represents **one service in one month**. Cleaning does not make these publisher estimates into exact passenger counts.

```text
MTA monthly ridership (xfre-bxip)
  → Python Bronze run in ADLS
  → read and verify the Bronze manifest and response
  → Python Silver transformation on E:
  → checked Silver records and manifest in ADLS
```

We used the Python Bronze run `20261101T162309Z-410100b3` because it contains both `response.json` and a manifest with the source URL, row count, retrieval time, publisher update time, file size and SHA-256 checksum. The ADF copy exercise is a separate Bronze run and has no equivalent source manifest yet.

## What changed in a row

| Bronze field | Silver field | Meaning |
| --- | --- | --- |
| `month = "2019-03-01T00:00:00.000"` | `month_start = "2019-03-01"`, `year = 2019`, `month_number = 3` | March 2019 is the reporting **month**; the first day is a label, not one day of riders. No time-zone conversion is needed for this monthly label. |
| `agency = "MNR"` | `service_id = "mnr"`, `service_name = "Metro-North Railroad"`, `source_agency = "MNR"` | The project gets a consistent service ID while preserving the original label. |
| `ridership = "6941075.4"` | `ridership_estimate = "6941075.4"`, `value_state = "published_estimate"` | The published decimal is preserved exactly. It is checked as a decimal, then stored as text in JSON Lines to avoid binary-float rounding. |

The `Subway` source grouping includes SIR. The separate SIR row is kept, but must not be added to the published Subway number. Each Silver row also carries `source_id` and `bronze_run_id` so we can trace it back to Bronze.

## Checks performed

| Check | Result for this run |
| --- | --- |
| Read the two Bronze files back from ADLS | `manifest.json` and `response.json` retrieved with the student Azure identity. |
| Verify source response | File size, SHA-256, page count and total row count matched the Bronze manifest. |
| Parse and map rows | All months used first-of-month labels; all four agency labels mapped to known services; all ridership values were valid nonnegative decimals. |
| Check keys and coverage | 20 unique service-month rows: four services for each month January–May 2019. No duplicate or missing service-month in this bounded run. |
| Save and verify Silver | `records.jsonl` and `manifest.json` saved locally, then uploaded to ADLS. The uploader read back the exact uploaded bytes. |

An invalid date, unknown agency, missing service-month, duplicate key, negative or invalid ridership, or changed Bronze checksum stops the transformation before a new Silver output is written. The earlier local Silver writer had a Windows line-ending mismatch between the saved file and its manifest hash; this was corrected and the saved file hash now matches its manifest.

## Where the result lives

| Location | Path |
| --- | --- |
| ADLS Bronze | `transitiq/bronze/mta/monthly-ridership/source_id=xfre-bxip/ingest_date=2026-11-01/run_id=20261101T162309Z-410100b3/` |
| E: Silver | `E:\TransitIQ\data\pilots\monthly_ridership\silver\run_id=20261101T162309Z-410100b3\` |
| ADLS Silver | `transitiq/silver/mta/monthly-ridership/run_id=20261101T162309Z-410100b3/` |

Silver contains `records.jsonl` (6,007 bytes) and `manifest.json` (496 bytes). The Silver manifest records the official [MTA source](https://data.ny.gov/d/xfre-bxip), publisher row update time **October 26, 2026**, retrieval time **November 1, 2026**, Bronze run ID, row count, and records checksum.

## What this proves and what comes next

This proves that one small source can move from ADLS Bronze through reproducible local cleaning into ADLS Silver. It does **not** claim that all 2019–2026 data or other source families are cleaned. Phase 10 adds a separate quality report and an explicit gate before any Gold or website output is published. Azure SQL and Gold outputs follow in Phases 11 and 12.
