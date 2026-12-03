# TransitIQ

TransitIQ is a data engineering and analytics portfolio project built around public MTA data for NYC Subway, Staten Island Railway, LIRR, and Metro-North. The goal is to turn source records into checked, clearly explained results for a public dashboard.

## Dashboard

The planned website has a homepage and five tabs:

| Tab | Main purpose |
| --- | --- |
| Operations & Disruptions | Show current service alerts, their capture time, and whether the feed is stale. |
| Rider & Ridership Explorer | Explore historical ridership and station-hour entries, plus evaluated forecasts. |
| General Service Overview | Compare supported services using clearly defined measures. |
| Fare Intelligence | Explore supported fare and payment categories without treating entries as revenue. |
| Ask TransitIQ AI Assistant | Answer questions using approved results and cited sources. |

Charts will show their source, time period, coverage, and freshness. Published estimates will be labeled as estimates.

## Current status

**Confirmed:** The project scope, initial source inventory, dashboard questions, metric definitions, and first source-specific quality rules have been worked through. Small monthly, daily, and hourly source examples have been inspected. Some proposed features still depend on further source checks.

**AWS setup completed:** A private S3 bucket in US East (N. Virginia), MFA, a cost alert, and a working local AWS CLI profile are in place. The `Project` cost-allocation tag is waiting to appear in Billing for activation.

**AWS data work:** Monthly ridership has 372 checked service-month rows for January 2019–September 2026. Daily ridership now has 9,868 checked mode-day rows through December 1, 2026, including 32 missing SIR estimates preserved as missing; Athena reads this approved version. Selected hourly, reliability, LIRR occupancy, and reference histories are also loaded and checked. One fixed Penn Station–Babylon LIRR fare-table example is approved; the broader railroad fare draft remains internal. Manual alerts and Subway arrival snapshots work; their schedules, the hourly forecast, AI assistant, and website remain to be built. See the [Level 5 status](Docs_Finalized/Level_5_Operations/README.md) for exact coverage and limits.

## Planned data flow

`MTA sources → S3 Bronze → Python cleaning and quality checks → S3 Silver (Parquet) → Athena SQL → S3 Gold results → website`

The forecast will use checked station-hour history. A separate job will prepare current alert snapshots. The AI assistant will use approved results and source material. A failed quality check will leave the previous valid published result available.

## Documentation

Read the [level-wise project guide](Docs_Finalized/README.md) for source-family findings, AWS plans, dashboard questions, and operational checkpoints. This README remains the project overview.

## Getting started

See the [monthly](Docs_Finalized/Level_2_AWS_Ingestion/01_monthly_runbook.md) and [daily](Docs_Finalized/Level_2_AWS_Ingestion/02_daily_runbook.md) AWS runbooks for the completed workflows and safe rerun steps.
