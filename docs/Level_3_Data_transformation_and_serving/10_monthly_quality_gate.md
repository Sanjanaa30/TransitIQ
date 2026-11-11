# Phase 10 — First data-quality gate

**Status (November 7, 2026): Implemented and tested for the 20-row monthly ridership example.** It is a local gate that future SQL and Gold jobs must check. There is no website publication yet, so the final website recovery behavior remains for the publishing phases.

## Why we check Silver again

Phase 9 cleaned the source. Phase 10 asks a separate question: **Is this exact Silver file safe for the next stage?** A transformation can finish successfully and still leave a missing month, changed value, wrong service label, or a file whose contents no longer match its manifest. This gate reads both Bronze and Silver and writes a decision that later jobs can verify.

```text
ADLS Bronze → local checked copy ─┐
                                  ├→ quality report → approval decision → SQL/Gold later
ADLS Silver → local Silver copy ───┘
```

For this first exercise, the Bronze copy came from ADLS and the Silver files were uploaded to ADLS in Phase 9. The quality check runs locally on E:; cloud execution will be chosen when scheduling is built.

## The checks

| Check | What failure means | Result for the first run |
| --- | --- | --- |
| Bronze integrity | A response file, size, checksum, schema, or row count no longer matches its manifest. | Passed |
| Bronze coverage | A service-month is missing, repeated, or outside the requested January–May 2019 interval. | Passed: four services in each of five months |
| Silver integrity and mapping | The cleaned file changed, a field is absent, a service ID is wrong, or a date/value is invalid. | Passed: 20 unique rows |
| Reconciliation | Bronze and Silver keys, exact decimal values, or per-service totals disagree. | Passed |
| Source dates | The source URL or refresh/retrieval dates disagree or have an impossible order. | Passed |

The report keeps **separate totals for Subway, SIR, LIRR and Metro-North**. It does not add Subway and SIR together because the published Subway grouping includes SIR.

The project also uses a **45-day freshness review threshold** for the publisher's row update date. If the update is older, the report shows a **warning**, while the gate can still pass. This is our review rule, not an MTA publishing promise. A failed integrity, schema, coverage, mapping, value, or reconciliation check **blocks approval**.

## What the output means

The local files are under `E:\TransitIQ\data\pilots\monthly_ridership\quality\run_id=20261101T162309Z-410100b3\`:

| File | Purpose |
| --- | --- |
| `report.json` | Lists each check, pass/fail status, warnings, coverage, per-service totals, source name, source update time, retrieval time, evaluation time, and input hashes. |
| `decision.json` | Records whether this exact Silver run is approved, along with hashes that tie the decision to the report and Silver files. |

The gate does not publish a website file. A future SQL or Gold job must call `require_approval()` and reject a Silver file if its bytes or manifest changed after approval. The decision is tied to one run ID. A failed new run does not change an earlier approved run or any previously published output.

## How to run the first check

From PowerShell in `E:\TransitIQ`:

```powershell
& 'E:\TransitIQ\.venv\Scripts\python.exe' 'E:\TransitIQ\sample_tests\monthly_ridership\local\monthly_quality.py' --bronze-run 'E:\TransitIQ\.cache\phase9\bronze\mta\monthly-ridership\source_id=xfre-bxip\ingest_date=2026-11-01\run_id=20261101T162309Z-410100b3' --silver-run 'E:\TransitIQ\data\pilots\monthly_ridership\silver\run_id=20261101T162309Z-410100b3'
```

For this run, all four groups of checks passed with no warnings. The report records 20 service-month rows, source update **October 26, 2026**, and extraction **November 1, 2026**. Its per-service totals cover only **January–May 2019**; they are not full-year or full-history values.

## Failure behavior that was tested

Five local tests passed: a valid run is approved; a changed Silver value blocks a new run while a prior approval remains usable; a file changed after approval is rejected; a duplicate service-month blocks approval; and an old publisher update creates a warning. These tests use tiny synthetic files and make no Azure calls.

## Next boundary

This first gate applies only to the selected monthly ridership source and bounded run. Other source families need their own rules. The confirmed backend uses Databricks SQL and Gold Delta; Azure SQL could not be provisioned under the student subscription's available regions. Gold jobs must require a current quality approval before using Silver rows, and publication jobs must do the same before producing public JSON.

## Revised Databricks gate for the ADLS Silver Delta table

The original gate above applies to the local Silver JSONL proof of concept. The current backend instead uses Databricks and a Silver Delta table in ADLS. The [Databricks quality notebook](../../sample_tests/monthly_ridership/databricks/10_validate_monthly_silver.py) independently checks the Bronze response against its manifest, reads the registered Silver Delta table, checks row validity and unique service-month keys, reconciles all stored rows to Bronze, and records the Delta version. On November 11, 2026, the user confirmed its cloud run: `PASS: wrote quality report for Delta version 0`. It wrote and read back 1,449 bytes at `silver/quality/mta_monthly_ridership/run_id=20261101T162309Z-410100b3/report.json`. Future Gold jobs should require a passed report for the exact Delta version they consume.

