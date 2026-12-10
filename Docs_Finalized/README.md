# TransitIQ: reviewed project guide

**As of December 5, 2026.** This guide records what TransitIQ is trying to answer, what source checks established, and what remains on AWS. Monthly and daily ridership are approved in Athena; selected hourly, reliability, occupancy, and reference histories are also loaded. A fixed LIRR fare-table example is approved, while broader railroad fare quotes remain an internal draft. Live feeds are manual snapshots. See [Level 5](Level_5_Operations/README.md) for exact coverage. A source can change after the date it was checked.

## Read in this order

| Level | Guide | What it answers | Status |
| --- | --- | --- | --- |
| 1 | [Scope and source families](Level_1_Foundations/README.md) | What are we building, and what does each source actually measure? | Scope agreed; many source checks recorded |
| 2 | [AWS ingestion](Level_2_AWS_Ingestion/README.md) | How will source responses reach S3 safely? | Monthly, daily, selected hourly, reliability, occupancy, fares, and references loaded |
| 3 | [Cleaning, quality, SQL, and outputs](Level_3_Processing_and_SQL/README.md) | How will raw data become trustworthy answers? | Approved outputs exist for selected families and one fixed LIRR fare example; broader fare quotes remain internal |
| 4 | [Dashboard questions and visuals](Level_4_Dashboard/README.md) | What will visitors see on each page? | Design planned; website pending |
| 5 | [Backfill and operations](Level_5_Operations/README.md) | How will we load history, refresh data, and recover? | Selected history loaded; controlled ridership refresh works; live scheduling pending |
| 7 | [Simple ML summary](Level_7_Forecasting/SIMPLE_SUMMARY.md) · [Detailed notes](Level_7_Forecasting/README.md) | What usage can we predict, and which stations have similar patterns? | CatBoost chosen for the next forecast; 330-station local preview and named usage groups for 316 stations in S3 Gold; dashboard release pending |

## Source family guide

| Family | Detailed findings | Primary use |
| --- | --- | --- |
| Monthly ridership | [Monthly](Level_1_Foundations/families/monthly_ridership.md) | Service-month trends and matched-period comparisons |
| Daily ridership | [Daily](Level_1_Foundations/families/daily_ridership.md) | Daily patterns, valid-day averages, coverage |
| Hourly fare entries | [Hourly](Level_1_Foundations/families/hourly_entries.md) | Station-complex hours, fare mix, later forecast |
| Current alerts | [Alerts](Level_1_Foundations/families/current_alerts.md) | Current and upcoming service notices |
| Reliability and journeys | [Reliability](Level_1_Foundations/families/reliability.md) | Source-specific punctuality and rider experience |
| Occupancy, fares, references | [Other families](Level_1_Foundations/families/occupancy_fares_references.md) | LIRR onboard load, railroad prices, maps and joins |

## How to read a result

- **Source observation:** Someone inspected the public source or a bounded extract on the stated date. Check each family's Level 5 entry to see which periods were actually saved in S3.
- **Confirmed AWS setup:** The service or control exists in this account, as reported by the user.
- **Planned:** A design or task that has not been implemented on AWS.
- **Conditional:** Display only after its source, definition, coverage, and quality check pass.

Every published number must carry its unit, source, covered dates, update or retrieval time, and any missing-data warning. One source row is not necessarily one rider. Missing values stay missing. Summaries of the same observations are never added together.

## Target flow

```text
Official public source
  -> bounded collection -> S3 Bronze (response and manifest)
  -> Python cleaning and quality checks -> S3 Silver (Parquet)
  -> Athena SQL and approved calculations -> versioned S3 Gold
  -> dashboard files and, later, cited AI answers
```

The hourly forecast is a later model built from checked hourly history. Current alerts use a separate snapshot. Schedules remain off until the dashboard and costs have been checked.
