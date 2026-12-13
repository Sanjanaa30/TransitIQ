# TransitIQ

TransitIQ is an independent New York transit analytics and data engineering portfolio project. It turns selected public MTA records into checked dashboards for Subway, Staten Island Railway (SIR), Long Island Rail Road (LIRR), and Metro-North. It is **not an official MTA service**.

**Live website:** [transit-iq-chi.vercel.app](https://transit-iq-chi.vercel.app/)

## What you can explore

| Page | Current feature | Important boundary |
| --- | --- | --- |
| Home | Four service cards with the latest exported monthly estimates, an alert status and rotating notice board, plus a searchable Subway/SIR station map. | Monthly estimates are dated snapshots. Map distances are straight-line estimates. |
| Ridership | Monthly trends, a matched-month comparison with 2019, a daily calendar, Subway complex-hour use and rankings, LIRR trip/stop occupancy, historical ML review, and a clearly dated CatBoost demonstration. | Fare entries are estimates, not unique riders. The CatBoost demonstration is not a current forecast. |
| Service alerts | Current train notices with agency, date, and station filters; Subway arrival predictions for a selected station; a saved historical incident example. | A failed or old live feed must be shown as unavailable or stale. Arrival times can change. |
| Service overview | Source-specific on-time history and deeper reliability comparisons for the supported services; an experimental SIR on-time forecast and model review. | Subway, SIR, LIRR, and Metro-North measures have different definitions and cannot be pooled into one rate. |
| Fares | Subway/SIR estimated fare-entry mix and categories, plus a reviewed Penn Station–Babylon LIRR adult one-way fare-table example. | Fare entries are not revenue. The fixed railroad example is not a ticket quote for every train or traveler. |

The visible pages are in [web/src](web/src). The site reads checked JSON files from [web/public/data](web/public/data). The exports are committed, so a deployment initially shows the **saved dates in those files**; deploying does not refresh them.

## How the data reaches the website

```text
Public MTA sources
  → bounded collection and S3 Bronze manifests
  → Python validation and compact S3 Silver Parquet
  → quality checks, Athena/Glue where appropriate, versioned S3 Gold
  → reviewed JSON exports in web/public/data
  → Vite website build
```

Visitors read prepared website files for historical charts; opening a chart does not run Athena. The live alert and Subway arrival views are different: the current frontend requests MTA feeds from the visitor's browser. Their behavior and freshness states on the deployed domain should be checked separately. A server-hosted refresh path is still a separate operations task. See [data and pipeline](Docs_Finalized/02_DATA_AND_PIPELINE.md).

The four data layers have distinct roles:

| Layer | Meaning |
| --- | --- |
| Bronze | What the source returned, with a run manifest. |
| Silver | Checked, typed records, usually compact Parquet. |
| Gold | Approved, versioned results for a specific question. |
| Website export | Small, public JSON derived from approved results and bundled into the site. |

## What is complete and what remains

| Area | Verified project state |
| --- | --- |
| Monthly and daily ridership | Monthly Gold has 372 service-month rows for January 2019–September 2026. Daily Gold has 9,868 mode-day rows through December 1, 2026, preserving 32 missing SIR values. The exported site files have their own saved source dates. |
| Hourly entries | Selected history is loaded and checked. The 2022–2024 gap was a deliberate scope choice. The website's complex-hour and fare views use the checked months represented by their exports. |
| Reliability | Six source-specific reliability outputs were audited in AWS. The Service overview page uses a reviewed website export; its SIR forecast is explicitly experimental. |
| LIRR occupancy | Trip and stop history was audited; a bounded joined view is exported for the website. Missing and estimated load states stay distinct. |
| Railroad fares | One fixed Penn Station–Babylon LIRR fare-table example is approved. Broader multi-pair railroad pricing remains an internal draft. |
| Station references | Subway/SIR station reference data powers names, routes, search, and map pins. A station complex can serve multiple lines; complex entries cannot be split by line from this source. |
| Subway forecast ML | Historical CatBoost testing had 12.78% weighted absolute percentage error versus 13.54% for a simple baseline across 3,046,012 matched test hours. A 330-complex CatBoost preview is a dated local demonstration, not a live published forecast. |
| Station grouping ML | Two historical usage-pattern groups for 316 eligible Subway complexes were checked and saved. Grouping describes hourly shape, not station size or future ridership. |
| AI assistant | A local, bounded monthly-ridership Bedrock experiment reads the approved website export. It is not part of the current website. |
| Deployment and schedules | The website is deployed on Vercel. Regular alert/arrival and forecast publication schedules are not enabled. |

These are the latest **recorded checks**, not a claim that source files or live feeds are current today. Exact versions, coverage, limitations, and refresh procedures live in [Docs_Finalized](Docs_Finalized/README.md).

## Repository map

| Path | Purpose |
| --- | --- |
| [web](web/README.md) | React, TypeScript, Vite frontend and public data exports. |
| [web/scripts](web/scripts) | Checked exporters from AWS/local reviewed outputs to website JSON. |
| [src/transitiq/ingestion](src/transitiq/ingestion) | Bounded source collection and Bronze writes. |
| [src/transitiq/processing](src/transitiq/processing) | Cleaning, quality checks, Silver, Gold, and Athena verification. |
| [src/transitiq/ml](src/transitiq/ml) | Forecast and grouping experiments, evaluation, and publication tools. |
| [src/transitiq/operations](src/transitiq/operations) | Audits, revision checks, controlled refresh, and promotions. |
| [sql](sql) | Athena SQL assets. |
| [tests](tests) | Focused pipeline and transformation checks. |
| [Docs_Finalized](Docs_Finalized/README.md) | Reviewed source, pipeline, operations, and ML notes. |
| [docs](docs) | Earlier project research and proposal material; some design-only statements predate the implementation. |

## Run the website locally

Use Node.js and npm. From the repository root in PowerShell:

```powershell
cd .\web
npm.cmd ci
npm.cmd run dev
```

Open the local URL printed by Vite. To make the production build:

```powershell
npm.cmd run build
```

The build output is `web/dist`. The site needs no AWS credentials to **display its already exported historical files**. AWS credentials are needed only when you intentionally refresh data with the scripts in [web/README.md](web/README.md).

For Python pipeline work, create a virtual environment and install the dependencies required by the task:

```powershell
python -m venv .venv
& .\.venv\Scripts\python.exe -m pip install -r requirements-aws.txt
& .\.venv\Scripts\python.exe -m pip install -r requirements-ml.txt
```

The AWS scripts use the named `transitiq` profile and `us-east-1`. Keep credentials in your local AWS configuration; do not put them in Git or a Vite environment variable.

## Website deployment

The static React/Vite website is hosted at [transit-iq-chi.vercel.app](https://transit-iq-chi.vercel.app/). The Vercel project uses **Root Directory `web`**, **Build Command `npm run build`**, and **Output Directory `dist`**. [web/vercel.json](web/vercel.json) rewrites the four page URLs to the app entry point. A deployment serves the committed historical JSON exports; it does not refresh them.

## Interpretation and operating rules

- Monthly and daily ridership are published **estimates**; Subway totals include SIR in the publisher's grouping, so do not add the separate SIR value to Subway.
- Hourly fare entries are estimated validations at a measured complex, not unique people, line-level riders, or fare revenue.
- Missing observations remain missing. A partial year, old source, unavailable live feed, and zero are different states.
- On-time performance, customer-journey measures, and LIRR occupancy have different units and definitions. Compare only like-for-like values.
- Forecasts and model reviews carry their test period, source-through date, and experimental status. Historical error does not guarantee an individual future hour.
- TransitIQ is independent. MTA names and marks identify the public source and service, not endorsement.

## Documentation

Start with the [interview guide](Docs_Finalized/README.md). It leads from the project questions through the data pipeline, dashboard, models, and practice answers. Use the [website guide](web/README.md) for frontend details and the [deployment guide](Docs_Finalized/DEPLOYMENT_VERCEL.md) for Vercel steps.
