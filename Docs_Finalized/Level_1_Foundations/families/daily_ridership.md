# Daily ridership

**Official source:** [MTA Daily Ridership and Traffic (`sayj-mze2`)](https://data.ny.gov/d/sayj-mze2).

## What one row means

One row is one **mode and travel date**, with a published daily ridership estimate when present. The selected modes are Subway, SIR, LIRR, and MNR. The checked release begins in March 2020, so it cannot supply a 2019 daily baseline.

## What was observed

| Checkpoint | Finding | Meaning |
| --- | --- | --- |
| Four-day pilot, October 23–26, 2020 | 16 mode-day rows; two SIR counts missing | An average for SIR uses two valid days and must not imply four-day coverage |
| November 15, 2026 bounded full-range check | **9,792 rows**, March 2020–November 12, 2026; **32 blank SIR counts** among the four selected modes | Missing counts remain null; the other selected modes had no blanks in this extract |
| Earlier complete-output example | **28 mode-year summaries = 4 modes × 7 years** | 2020 and 2026 are partial calendar years |

An older October snapshot found a different blank-count pattern. The later bounded extract is the relevant checkpoint here; neither is guaranteed to describe future publisher revisions.

## Questions and calculations

- **Which day was busiest?** Find the highest valid daily estimate within a clearly stated service and date range.
- **What was an average observed day?** Sum valid estimates and divide by the **number of valid days**. Report valid and expected days beside the average.
- **How do weekdays and weekends differ?** Use New York local calendar dates, separate the groups, and show their coverage. Older SIR weekend blanks can bias a naïve comparison.

For the four-day pilot, SIR's two valid values summed to `7,109`; its average of available days was `3,554.5`. A complete-period average was withheld because two days were missing. This is an example of the coverage rule, not a current published dashboard result.

## Quality and AWS work

Check unique `(mode, date)`, nonnegative numeric values where present, expected date coverage, missing counts by mode and year, and reconciliation of sums. Keep a null value and a coverage state for missing rows. The bounded AWS run through **November 12, 2026** passed Bronze, Silver, quality, Gold, and Athena reconciliation. See the [daily AWS runbook](../../Level_2_AWS_Ingestion/02_daily_runbook.md). Later dates need a new checked version.
