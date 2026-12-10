# 2. Data and pipeline

## The flow in one sentence

Python collects bounded public MTA data; AWS S3 keeps the source and checked versions; Glue and Athena help verify structured results; reviewed JSON exports feed the React website.

## Step by step

| Step | What happens | Why it matters |
| --- | --- | --- |
| 1. Collect | Python requests a defined date range or a current feed and records the retrieval time. | A repeatable slice is easier to check than an unbounded download. |
| 2. Bronze | Save the source response and a manifest in versioned S3 paths. | We can trace a result back to the exact input. |
| 3. Silver | Validate fields, dates, duplicate keys, row counts, and units; write compact Parquet where suitable. | Bad or missing values are handled before analysis. |
| 4. Gold | Create question-specific results and a manifest; use Athena/Glue checks where appropriate before promoting a version. | The dashboard reads an approved result, not an unchecked intermediate file. |
| 5. Website | Export small public JSON files to the React/Vite app. | Visitors do not need AWS credentials or run an Athena query for each chart. |

Important distinction: **source month** says when transit activity occurred, **retrieval or revision time** says when the publisher's file was checked, and **build time** says when the website was compiled. These dates can differ.

## Main data families and their meaning

| Family | Recorded coverage or state | Unit and caution |
| --- | --- | --- |
| Monthly ridership | January 2019–September 2026; 372 service-month rows across four labels. | Published ride estimates, not unique people. The publisher's Subway grouping includes SIR, so their totals must not be added. |
| Daily ridership | March 2020–December 1, 2026; 9,868 mode-day rows in the checked output. | Daily estimates. The 32 missing SIR values remain missing, not zero. No 2019 daily baseline exists in this source. |
| Hourly fare entries | 55 approved months: April 2019–December 2021 and January 2025–October 2026. | Estimated entries by station complex and hour, or by fare group. The 2022–2024 gap is an intentional scope choice. The two summaries describe the same entries and are never added together. |
| Service performance | Separate Subway, SIR, LIRR, Metro-North, journey, and service-reliability results; core on-time histories end in September 2026 in saved Gold. | Each source defines a different measure. A Subway terminal on-time rate is not the same as customer-journey performance. |
| LIRR occupancy | 51 trip months from July 2022–September 2026; 33 stop months from January 2024–September 2026. | Trip maximum occupancy and onboard load at stops. A stop load is not a boarding count. Reported, estimated, and unavailable states remain distinct. |
| Station references | 445 Subway/SIR complexes in the reference export, including 21 SIR complexes. | Names, routes, station identifiers, and map coordinates support search and joins. Routes at a complex do not divide its entry total. |
| Fares | One public LIRR Penn Station–Babylon adult one-way table example; broader pair results stay internal. | Published zone-table prices, not a quote for every train or traveler. |

The source identifiers and scripts live in [src/transitiq](../src/transitiq) and the [root README](../README.md). The key monthly source is MTA dataset xfre-bxip, daily is sayj-mze2, recent hourly entries is 5wq4-mkjj, LIRR trip occupancy is 73th-g5ad, and LIRR stop occupancy is hb2b-cimm. Earlier hourly years use other MTA datasets because the publisher changed the source family.

## A quality-check example

For hourly entries, I ask the source for two grouped views: complex by hour and fare category. I verify that both produce the same total eligible entries before saving the month. If an upstream source revision changes a number, I keep the older version, recheck the new version, and promote only the one that passes. This protects the dashboard from silent source changes.

## Refresh and recovery

The historical exports are dated snapshots. A manual refresh checks new source data, writes a new version, validates it, and then updates the website export. Previous S3 versions remain available for comparison or rollback. Automated server refresh and a production scheduler are not enabled. The live alert and arrival panels do not read these historical JSON files; the browser requests the MTA feeds when a visitor uses the site.
