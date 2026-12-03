# Level 1: scope and evidence

## The project in one sentence

TransitIQ will explain public MTA rail data for **NYC Subway, Staten Island Railway (SIR), Long Island Rail Road (LIRR), and Metro-North Railroad** through a dashboard, a later station-entry forecast, and a later source-cited assistant.

## Visitor questions

| Page | Main questions | Source families |
| --- | --- | --- |
| Home | Which service can I explore? How recent is each published result? | Monthly, current alerts, output metadata |
| Operations & Disruptions | What notices are current? How reliable was this service in its published measure? | Current alerts; service-specific punctuality and journey metrics |
| Rider & Ridership Explorer | How has demand changed? Which days and measured station hours were busiest? Which LIRR trains were crowded? | Monthly, daily, hourly, LIRR occupancy |
| General Service Overview | What are the supported facts for one service? Where are its verified stations? | Reused checked metrics and references |
| Fare Intelligence | How do fare-entry payment categories compare? What does a supported railroad trip cost now? | Hourly fare entries, current fare tables, station zones |
| Ask TransitIQ AI Assistant | What do approved sources and checked results say? | Approved documents and published metrics, later phase |

The numerical target is **2019 through the latest supported published 2026 data**. Coverage differs by source; a result must state its actual date range. The 2019 comparison is valid only when the same measure, service definition, and months are available. Current notices are a separate snapshot, not a 2019–2026 incident history.

## Rules shared by every family

1. Define the **grain**: what one row means. For example, one monthly row is one service in one month, whereas an hourly source row can also include a fare category.
2. Define the **measure and unit**: estimated entries, onboard occupancy, train punctuality, and source-row counts are different things.
3. State the eligible numerator and denominator before showing a rate. Compare the same dates, geography, service definition, and day type.
4. Mark a blank as **missing**, never zero. State valid-day or valid-hour coverage.
5. Check source updates, revisions, duplicates, categories, and reference joins before a new result replaces an approved result.
6. Suppress unsupported claims. For example, the checked SIR hourly source does not represent every SIR station, and different services' punctuality measures do not form one comparable score.

## Source families

Read the [family index](../README.md#source-family-guide) for individual source links, observations, limits, and the planned output of each family. The family pages distinguish dated checks from work still needed on AWS.

## Delivery order

Build the data foundation, load selected historical families and operational checks, evaluate the forecast, then build the dashboard, AI assistant, and deployment. Regular alert and forecast refreshes can be enabled after the site is ready. Historical families can refresh when the publisher changes them; they do not all need hourly jobs.
