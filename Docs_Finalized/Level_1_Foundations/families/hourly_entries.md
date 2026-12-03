# Hourly Subway and SIR fare entries

**Official releases:** [2017–2019 (`t69i-h2me`)](https://data.ny.gov/d/t69i-h2me), [2020–2024 (`wujg-7c2s`)](https://data.ny.gov/d/wujg-7c2s), and [2025 onward (`5wq4-mkjj`)](https://data.ny.gov/d/5wq4-mkjj). These are successive releases of one topic, not three counts to add together.

## What the source measures

A detailed row describes **estimated fare entries** for a transit mode, measured station complex, local payment hour, payment method, and fare category. It is not a unique-person count, fare revenue, onboard load, or live station occupancy. A source-row count is just a count of records. Transfer entries are already within the publisher's entry measure; do not add a transfer subset to the total again.

The checked SIR samples contained **St George (complex 501)** and **Tompkinsville (502)** fare-control locations. Treat their charts as measured-location charts, not all-SIR station demand. Subway complex `612` was included in a small April 2025 pilot.

## Why use summaries

The detailed releases are very large. Our approved questions need two smaller, independently derived views:

| View | One row | Question |
| --- | --- | --- |
| Complex-hour | One mode, complex, local date and hour | When was this measured complex busiest? What can the later forecast learn? |
| Fare group | One mode, complex, period, payment method and fare category | How did OMNY and MetroCard entries or fare categories compare? |

The two views summarize **the same underlying entries**. They each must reconcile to the same eligible total, and **their totals must never be added together**. Source-side aggregation reduces stored data; bounded original response pages and manifests still need a defined retention policy. We will not default to archiving every detailed row of the historical releases.

## Measured examples

| Period and release | Detailed source rows | Complex-hour groups | Fare groups | Estimated entries | Notes |
| --- | ---: | ---: | ---: | ---: | --- |
| April 1, 2025; `5wq4-mkjj` | 88,667 | 9,890 | 4,566 day-level groups | 4,302,154 | All selected Subway and SIR measured complexes for that day; each summary independently matched this total |
| April 2019; `t69i-h2me` | 1,692,386 | 298,831 | 2,972 **monthly** groups in the saved summary | 145,201,322 | Full month checked; fare rows were rolled up across the month |
| January 2020; `wujg-7c2s` | 1,911,293 | 312,158 | Not reported here | 138,869,816 | Bounded source summaries passed a full-month check |

The April 1, 2025 raw pilot response was **36,372,748 bytes**. A measured pair of compact data files for that day held **117,858 data bytes**, excluding the wider system's metadata and storage overhead. The April 2019 saved aggregate responses were **48,828,592 bytes (46.57 MiB)**. These measurements illustrate the potential reduction; they are not a forecast of total AWS storage or cost.

## Questions and limits

- Show hourly columns for a selected measured complex; gaps stay gaps. For an entry-analysis peak window, label our weekday 7–10 a.m. and 4–7 p.m. or weekend 10 a.m.–6 p.m. rule as an **analysis definition**, not a publisher fare rule.
- Rank complexes only over a shared date period and measured-location coverage.
- Compare payment and fare categories only after checking labels across all three releases. Entries are not ticket sales or fare revenue.
- A later model may forecast coming-week hourly **Subway complex entries**. It needs complete checked history, time-ordered evaluation, a baseline, and a data freshness label. The source is published with a lag; it is not a live next-hour count.

## Quality and AWS work

Validate local hour interpretation, daylight-saving gaps or repeats, mode and complex IDs, nonnegative estimates, source-row reconciliation, group keys, and matching totals between the two summaries. Partition bounded collection by source release and date window; keep an approved-partition ledger. The AWS backfill and Parquet tables are **pending**. Earlier 2019 and 2020 progress is recorded in [Level 5](../../Level_5_Operations/README.md).
