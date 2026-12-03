# Level 3: processing, quality, SQL, and Gold

## Purpose and status

Turn approved Bronze responses into typed, explainable analytical data. Earlier bounded checks demonstrated these rules on monthly, daily, and hourly data. Monthly and daily ridership now pass Silver Parquet, quality, Athena SQL, and Gold JSON for their approved historical ranges. Selected hourly, reliability, occupancy, and reference families also have checked outputs. One fixed LIRR fare-table example is approved; broader railroad fare quotes remain an internal draft. See the [Level 5 status](../Level_5_Operations/README.md) for exact coverage and limits.

```text
Approved Bronze response + manifest
  -> parse and standardize -> Silver Parquet
  -> quality gate -> Athena catalog and SQL
  -> approved metric query -> versioned Gold JSON
```

## Phase 9: clean and standardize

| Family | Silver grain | Core transformation |
| --- | --- | --- |
| Monthly ridership | Service + reporting month | Parse month, map source labels without combining Subway and SIR, preserve decimal estimate and source lineage |
| Daily ridership | Mode + travel date | Parse date and estimate; keep blank published values as null with `missing` state |
| Hourly complex-hour | Mode + complex + New York local date/hour | Summarize eligible fare-entry estimates, keep observed-hour coverage and source-row count |
| Hourly fare group | Mode + complex + selected period + payment method + fare category | Normalize categories by release; retain eligible entry estimate and source lineage |
| Reliability | Source-specific service/line/territory + month + time group | Preserve publisher's measure and fraction; never merge incompatible definitions |
| Occupancy | Trip or trip-stop key | Keep onboard load, capacity, occupancy, and missing/estimated flags distinct |
| Fares and references | Versioned fare rule or reference ID | Keep exact source, effective/access date, station/zone mapping, and unresolved join status |
| Current alerts | One checked snapshot with notice IDs | Decode feed, map only verified services/routes, attach capture and freshness state |

For each Silver record, retain the source ID, source period, retrieval/run identifier, processing timestamp, and value state. Quarantine invalid records with a reason instead of silently dropping them. Keep raw and clean files separate.

## Phase 10: quality gates

| Check | Example | Failure behavior |
| --- | --- | --- |
| Required fields and types | A monthly estimate parses to a nonnegative decimal | Reject invalid partition or quarantine affected row according to documented policy |
| Source grain uniqueness | Exactly one monthly row per `(service, month)` | Block duplicate analytical output |
| Coverage | Daily expected days versus valid days; observed station hours | Publish coverage metadata; block a claim requiring complete data when coverage is insufficient |
| Mapping and joins | Complex ID and fare zone match a dated reference | Hide or quarantine unmapped results |
| Reconciliation | Sum of hourly groups equals eligible source total; input and output row counts explained | Block publication on unexplained mismatch |
| Freshness and revision | Manifest matches the source revision and selected period | Withhold stale or mixed-version output |

A warning can accompany an otherwise valid partial result, such as 2026 year-to-date monthly data. A blocking failure stops a new publication while the previous good version remains available. A quality report records counts, hashes, scope, warnings, failures, and the pass decision.

## Phase 11: Athena SQL over S3

Register typed Parquet tables in the Glue Data Catalog, then query them with Athena. A catalog entry describes the files; it does **not** load every source record into a separate database server. Keep the raw full source available only where needed and justified by cost. The desired end state is SQL that can join **all supported source families** through verified service, date, complex, station, and zone references.

Example question: “For each month, compare Subway's monthly estimate with its valid-day daily average.” This needs a month key and a coverage check; it must not equate monthly ridership with a sum of fare-entry rows. Another question can join a measured complex-hour series to its checked complex name. A query must preserve the underlying measures' separate units and definitions.

Start with manual, reviewed schemas. Partition files by the dates most queries filter on; avoid repeatedly scanning detailed historical JSON. Do not assume Athena cost is zero because the account has credit.

## Phase 12: Gold metrics and JSON contracts

Gold is a small, approved result for a dashboard question, not a copy of every source row. Examples:

| Gold product | Contains | Required label |
| --- | --- | --- |
| Monthly ridership series and year summaries | Service-month values; matched-period or year aggregates | Estimate, covered months, source revision, partial year |
| Daily ridership | Valid daily values and mode-year summaries | Missing-day counts; complete/partial period |
| Hourly demand and fare mix | Complex-hour and payment/category results | Measured locations, observed hours, entry estimate |
| Reliability and occupancy | Source-specific results | Exact publisher measure, territory/trip scope |
| Fare quotes | Supported current prices and rules | Source PDF, effective/access date, zones, exclusions |

Validate each output schema and metric reconciliation. Write all files under a new immutable version prefix, then write a complete manifest last. Switch the active pointer only after the full package passes. The website reads the last approved version; visitors do not launch SQL queries for each chart.

## Completion gate

This level is complete on AWS when at least one family can be reproduced from Bronze through Silver, quality report, Athena query, and validated Gold output, and the same pattern is defined for each supported family. Earlier source observations alone do not meet that gate.
