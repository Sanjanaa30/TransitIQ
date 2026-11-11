# Revised Phase 11 — First Gold Delta summary

**Status (2026-11-11): First Databricks Gold run confirmed.** The [Gold notebook](../../sample_tests/monthly_ridership/databricks/11_build_monthly_gold_sample.py) used the approved January–May 2019 Silver Delta version and created the external Gold Delta table. It does not load the complete 2019–2026 history or finish Gold metrics for all source families.

## Why this step exists

Silver holds one cleaned estimate per service and month. Gold answers a specific question using those rows: **What is the sum of the five published monthly ridership estimates for each service from January through May 2019?** Gold keeps four separate results, their covered months, source dates and quality-report link. It labels the period as an incomplete year and does not add the separate SIR estimate to the published Subway grouping.

## Gate and output

| Item | Value |
| --- | --- |
| Required quality report | `silver/quality/mta_monthly_ridership/run_id=20261101T162309Z-410100b3/report.json` |
| Approved input | `dbw_transitiq_dev_3847.transitiq_dev.silver_monthly_ridership`, Delta version 0 in the first run |
| Gold table | `dbw_transitiq_dev_3847.transitiq_dev.gold_monthly_ridership_sample_summary` |
| ADLS path | `gold/tables/monthly_ridership_sample_summary/` |
| Gold row meaning | One service's January–May 2019 total from five published monthly estimates |
| Expected output | Four rows, one each for Subway, SIR, LIRR and MNR |

The notebook read the passed report, confirmed that the current Silver Delta version matched its approval, read that exact version, calculated each five-month total, compared it with the report, and created the Gold Delta table. The user confirmed four output rows, each with five observed months and `full_year = false`: LIRR 36,925,140.89; MNR 34,492,643.67; SIR 1,865,835.00; Subway 700,385,694.00. On a repeat run it checks for identical rows instead of overwriting. A different value or changed Silver version blocks the run.

The next step after a confirmed Gold run is to query the Gold table with Databricks SQL and prepare the first automated output contract. Other required source families need their own Bronze, Silver, quality and Gold work before Level 3 is complete. Full supported history is loaded in Level 5 Phase 19.
