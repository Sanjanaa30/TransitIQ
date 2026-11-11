# Revised Phase 12 — Gold JSON sample contract

**Status (2026-11-11): First direct-from-Gold Databricks export confirmed.** This is a bounded backend output for January–May 2019, not a public website release. The earlier [first Gold output](12_first_gold_output.md) used a manual CSV export; the [new notebook](../../sample_tests/monthly_ridership/databricks/12_export_monthly_gold_sample.py) reads the checked Gold Delta table directly.

## What the output answers

For each of Subway, SIR, LIRR and Metro-North: **What is the sum of published monthly ridership estimates from January through May 2019?** It carries five observed months and `full_year = false`. The published Subway grouping includes SIR, so the four values must not be summed into a network total.

## Files and fields

| File | Planned ADLS location | Purpose |
| --- | --- | --- |
| `metrics.json` | `gold/exports/monthly_ridership_sample/run_id=20261101T162309Z-410100b3/` | Four service totals, period, unit, value state, source URL and dates, Gold/Silver lineage, quality-report path. Decimal estimates remain JSON strings to preserve exact published precision. |
| `manifest.json` | Same folder | Written last with `status = complete`, row count, Gold Delta version, SHA-256 of `metrics.json`, and publication time. Only a complete manifest marks the package usable. |

The notebook requires the passed Silver quality report, confirms the current Silver version, pins the Gold version, compares all four Gold totals with the report, writes `metrics.json`, reads it back, then writes the manifest. A repeat run accepts only identical metrics. A changed version or mismatched output blocks completion. The website will later copy only a checked complete package to its static data files; visitor page loads will not query Databricks.

The user confirmed the Databricks output: `metrics.json` was 2,082 bytes, `manifest.json` was 448 bytes, and the final status was `Created complete Gold JSON export`. The export folder is `gold/exports/monthly_ridership_sample/run_id=20261101T162309Z-410100b3/`. It contains four rows, `full_year = false`, and SHA-256 `6a32a5c5be276b54d8fa6722056609de6eec474afb423b2c220a8836d8b88e32` for `metrics.json`.

This sample contract demonstrates the publication pattern. It does not finish the four-tab output suite or load all historical data. Those remain work in Level 3 and Level 5.
