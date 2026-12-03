# Level 2: AWS ingestion and storage

## Purpose

Bring selected public source data into a reproducible S3 layout without losing the exact source response or its context. The [monthly](01_monthly_runbook.md) and [daily](02_daily_runbook.md) collectors and Bronze runs have been verified on AWS. Selected hourly, reliability, occupancy, fare, reference, and live-feed snapshots were added later; their exact coverage is in the [Level 5 status](../Level_5_Operations/README.md).

## What is already set up

| Item | Confirmed status as reported November 23, 2026 |
| --- | --- |
| AWS account and region | Free-plan account; US East (N. Virginia), `us-east-1` selected |
| S3 | Private general-purpose bucket created; public access blocked, ACLs disabled, SSE-S3 default encryption, Object Lock and versioning disabled |
| Account access | MFA enabled; local AWS CLI profile `transitiq` returned the expected account and IAM user from `aws sts get-caller-identity` |
| Cost visibility | Account-wide monthly budget with $10 and $20 alerts on a $25 target; `Project=TransitIQ` tag added to the bucket but not yet active in Billing at the last check |

The budget sends alerts; it is **not a hard stop**. Credit and free-plan balances are account-wide and can be affected by other projects. Keep credentials out of code and documentation.

## Service roles

| Component | Job | Planned use |
| --- | --- | --- |
| Public MTA APIs and documents | Supply source records | Read in bounded requests |
| S3 | Store responses, clean data, reports, and exports | Bronze, Silver, Gold, operational metadata |
| Python jobs | Fetch, parse, clean, validate, summarize | Run locally for development; short cloud jobs after packaging |
| Lambda | Small scheduled work such as current-alert snapshots | Later, after costs and runtime are checked |
| ECS Fargate | Bounded backfills or processing too large for a small function | Only where measured need justifies it |
| EventBridge and Step Functions | Start and coordinate repeatable jobs | Add when a manual process works; schedules initially off |

Athena and Glue Data Catalog serve SQL over the cleaned files in Level 3. Glue ETL jobs are not assumed necessary.

## Planned S3 layout

The prefixes below show the established pattern; exact family paths and files are in their runbooks:

```text
s3://<transitiq-bucket>/
  bronze/<family>/source_id=<id>/period=<partition>/run_id=<id>/
    response-page-0001.json
    manifest.json
  silver/<family>/version=<id>/records.parquet
  quality/<family>/version=<id>/report.json
  gold/<product>/version=<id>/...json
  operations/runs/<family>/...json
```

Use `period` according to the family's grain: an approved range for monthly data, a bounded date range for daily data, and a small date window for hourly summaries. Larger families may add year/month folders inside a version. Collection date and **service date** are separate fields. A run ID identifies one attempt; it is not the published reporting date.

## What a successful ingestion records

1. Request a bounded window and paginate until the expected response is complete. An HTTP success with an empty `[]` is **not** enough evidence of a complete load.
2. Keep each response as received in Bronze. For large hourly history, store approved source-side **summary responses** rather than a default full detailed-row archive; describe the aggregation query and scope in the manifest.
3. Write a manifest with source ID and URL, retrieval UTC time, requested filters and window, response status, page numbers, row counts, byte counts, SHA-256 hashes, and source revision time when available.
4. Check that pages do not overlap or leave gaps, and reconcile row and entry totals with the publisher's bounded count or sum where feasible.
5. Mark the partition approved only after every required page and check passes. A failed or partial attempt remains identifiable and cannot silently feed Silver.

## Family ingestion order

| Order | Family | Initial partition | Reason |
| --- | --- | --- | --- |
| 1 | Monthly ridership | Complete supported service-month range | Small, clear grain and established checks |
| 2 | Daily ridership | Bounded year or smaller windows | Missing-value and date-coverage behavior already known |
| 3 | Hourly fare entries | Small date windows, then approved months | Large source; source-side complex-hour and fare aggregates control storage |
| 4 | Reliability, occupancy, fares, references | Family-specific windows or source snapshots | Each needs its own keys and definitions |
| Later | Current alerts | One snapshot per run | Turn on hourly only after the dashboard is ready |

The [Level 1 family pages](../Level_1_Foundations/README.md) define each source's scope and limits. [Level 5](../Level_5_Operations/README.md) defines the backfill ledger, revisions, scheduling, and recovery.
