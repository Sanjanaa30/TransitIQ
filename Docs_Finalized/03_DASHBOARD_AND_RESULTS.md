# 3. What the website shows

The frontend uses **React, TypeScript, and Vite**. It is deployed at [transit-iq-chi.vercel.app](https://transit-iq-chi.vercel.app/). The historical charts use reviewed JSON in [web/public/data](../web/public/data). Opening a page does not rerun the data pipeline.

## Home

The starting page has four service cards, a rotating train-alert notice, and a searchable map of Subway/SIR station complexes. A monthly card is a saved estimate with a reporting month. The map is a station reference, not a journey planner; nearby distances are straight-line estimates.

## Ridership

- **Monthly trend:** select a month and see the saved estimate for that service.
- **Before COVID vs. later period:** compare the same calendar months in 2019 and the selected later year. The Subway total already includes SIR in the publisher's grouping.
- **Daily calendar:** inspect valid dates, missing dates, busiest observed day, and weekday/weekend averages. A day without a value is not counted as zero.
- **Subway station usage:** search a complex, see its observed hourly entry pattern, and compare measured complexes over the same month. One complex may serve many routes, but the source does not split entries among routes.
- **LIRR occupancy:** inspect supported trip maxima and stop loads. An estimate flag or unavailable measurement is shown as such.
- **Forecast demonstration:** a dated CatBoost preview shows possible future hours for eligible complexes. It was prepared from older source data and is not a current live forecast.

## Service alerts

The browser requests the MTA's all-alerts feed and Subway GTFS Realtime arrivals when the feature is used. The alert view filters notices by agency, date, and where the feed provides explicit route or stop identifiers, by route or station. A route-wide alert must not be presented as proof that every listed station is individually affected. The page shows the feed check time and an unavailable or stale state when the feed cannot be trusted. Subway arrival times are predictions that may change. The manual S3 alert snapshot is an audit record, not the website's live source.

## Service overview

This page compares **like with like** within each published performance source. Subway line terminal on-time performance, SIR 7-Day on-time performance, LIRR branch/system results, and Metro-North territory results have distinct definitions. The experimental SIR forecast uses its own history and is explained separately in the [ML guide](04_MACHINE_LEARNING.md). A single networkwide on-time percentage across all four agencies would be misleading.

## Fares

The fare activity charts describe **estimated entries by payment or fare category**. They are not dollar revenue. A separate fixed example displays the published LIRR adult one-way Penn Station–Babylon zone-table prices: **$18.25 peak** and **$13.50 off-peak**, from a fare table marked effective January 4, 2026. Which price applies to a real trip depends on the scheduled train and fare rules; the site does not choose one solely from the clock. Other railroad pairs remain an internal draft.

## How to read any displayed number

Ask five questions: **What is the unit? Which source? Which reporting period? When was that source checked? What is missing or estimated?** For example, “4.5 million estimated entries at a complex in October 2026” is a monthly sum of fare-entry estimates. It is neither 4.5 million distinct people nor the number of riders on each line serving that complex.
