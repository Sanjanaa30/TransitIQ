# 1. The project and its questions

## Why I built it

I built TransitIQ to learn the work behind a public data product: finding suitable sources, dealing with different definitions and missing values, building an AWS data pipeline, testing models honestly, and making the results understandable in a website. It is an independent portfolio project, not an official MTA app.

The users are people who want to explore **what happened** in the transit network and, for a few carefully labeled cases, **what a model suggests might happen**. It is an analytics tool, not a route planner or a replacement for the MTA's official travel information.

## What questions can someone answer?

| Page | Questions | Data behind it |
| --- | --- | --- |
| Home | Which service should I explore? What is its latest saved monthly ridership estimate? Are train alerts available? Where are Subway and SIR station complexes? | Monthly export, station reference, browser-requested alerts. |
| Ridership | How did monthly ridership change? How does the same set of months compare with 2019? Which valid days were busiest? At what hours were entries recorded at a Subway complex? Which supported LIRR trips were most occupied? | Monthly, daily, hourly, and occupancy outputs. |
| Service alerts | Which current train notices match an agency, route, date, or station? What Subway arrivals are predicted for a selected station? | Live MTA alert and GTFS Realtime feeds requested by the browser. |
| Service overview | How has each service's published on-time measure changed? How do its lines, branches, territories, or time groups compare where the definitions allow it? What does an experimental SIR forecast show? | Separate reliability outputs and SIR model results. |
| Fares | What is the estimated mix of Subway/SIR fare entries? What published adult one-way prices apply to one reviewed LIRR zone pair? | Hourly fare summaries and a reviewed fare table. |

The website has these five pages in React. Historical figures come from reviewed JSON exports. Live feed views are a different path: the browser asks MTA for current data when the site is opened.

## Three examples you can tell in an interview

1. **Fair comparison:** If 2026 has only January through September in the saved monthly export, compare it with January through September 2019. Comparing nine months with all twelve months would understate 2026.
2. **Correct grain:** A Subway station complex can serve several lines. The hourly source counts entries at the complex, so I can show its listed routes, but I cannot say how many entries belonged to each line.
3. **Honest prediction:** A model can estimate next week's hourly entries for an eligible complex. The page must also show when its source data ended and how the model performed on past unseen periods. A predicted busy hour is a likelihood, not a promise.

## What is outside the current scope?

The site does not calculate journeys from origin to destination, measure unique riders, calculate line-specific entries from complex totals, or give a universal on-time score across agencies. The AI question-answer feature was discussed but is not built. These boundaries come from source definitions and implemented features, not from a lack of chart types.
