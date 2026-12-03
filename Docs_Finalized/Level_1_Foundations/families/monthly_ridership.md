# Monthly ridership

**Official source:** [MTA Monthly Ridership / Traffic (`xfre-bxip`)](https://data.ny.gov/d/xfre-bxip).

## What one row means

One row gives the publisher's **ridership estimate for one service label and one reporting month**. A value such as Subway `134,509,588` for January 2019 is an estimated ridership measure, **not 134,509,588 file records**. Some source values contain decimals. Keep enough decimal precision through cleaning and calculations.

## What was observed

| Checkpoint | Finding | Meaning |
| --- | --- | --- |
| Earlier starter check | 368 rows through August 2026 for four selected labels | Superseded by the later extract below |
| November 11, 2026 full-range check | **372 rows = 93 months × 4 labels**, January 2019–September 2026 | 2019–2025 have 12 months each; 2026 has January–September only |
| November 24, 2026 AWS run | **372 rows** for the same selected range; publisher revision `2026-11-16T22:12:48+00:00` | The retry saved Bronze, Silver, quality, and Gold; Athena reconciled all four service counts and totals |
| Earlier complete-output example | 372 month values and **32 service-year summaries = 4 services × 8 years** | The 32 are aggregated results, not the number of source rows |

The four source labels are Subway, SIR, LIRR, and MNR. The publisher's Subway grouping includes SIR, so **do not add Subway and SIR** to create a network total. Show them as separately published series with that caveat.

## Questions and calculations

- **How did a service change by month?** Plot its estimate at each reporting month.
- **How does January–September 2026 compare with 2019?** Sum January–September 2019 and January–September 2026 for the same service label, then compute `(new − old) / old × 100` if the baseline is valid.
- **What is this year's published total so far?** Sum only available months and label 2026 as partial. A January–September sum must not be compared directly with a full-year sum.

## Quality and AWS work

The AWS run checked unique `(service, month)`, nonnegative decimals, all requested months, the source revision, and service totals. It saved versioned Parquet and Gold files; Athena verified the table against the quality report. The completed version is `20261125T015840Z-6f7c5713` (UTC run ID). Future source checks may revise the dates or values; a refresh process and operational ledger remain to be built.
