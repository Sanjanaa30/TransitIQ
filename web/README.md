# TransitIQ website

The Home page is a React + TypeScript + Vite application. The four monthly cards
read `public/data/home.json`, now connected to the same approved monthly Gold
version as the Ridership page. The alert indicator stays unavailable until a
recent, verified alert snapshot is connected.
The Home page has a nearby station map and searchable list. It reads 445
Subway and Staten Island Railway complexes from the public
[MTA stations and complexes dataset](https://data.ny.gov/d/5f5g-n3cz).
The map starts in Midtown Manhattan. "Use my location" requests browser
permission when clicked; it does not send a visitor's location to TransitIQ.
Map tiles come from OpenStreetMap and show their attribution. Distances in the
list are straight-line estimates. This feature does not include LIRR or
Metro-North stations, directions, or live arrivals.

The separate `/ridership` page has service filters and checked views for
monthly trends, matching 2019 months, daily calendar values, and valid-day
weekday/weekend averages. It reads `public/data/ridership.json`, exported
from the approved monthly and daily Gold versions. If that file is absent or
unapproved, the page shows a pending state rather than sample figures.

TransitIQ is an independent project and is not an official MTA service.
The header uses the [MTA logo](https://commons.wikimedia.org/wiki/File:MTA_NYC_logo.svg).
The service cards use MTA wordmarks for
[Subway](https://commons.wikimedia.org/wiki/File:MTA_New_York_City_Subway_logo.svg),
[Staten Island Railway](https://commons.wikimedia.org/wiki/File:SIR_logo.svg),
[Long Island Rail Road](https://commons.wikimedia.org/wiki/File:LIRR_logo.svg), and
[Metro-North Railroad](https://commons.wikimedia.org/wiki/File:Metro-North_logo.svg).
These logos identify the data sources and services. The card copies use one
MTA blue (`#0039A6`) and a common display height for a consistent row.
The transparent hero background uses a web-sized adaptation of the train image
provided in the project conversation.

## Run locally

```powershell
cd E:\TransitIQ\web
npm.cmd install
npm.cmd run dev
```

Open the local URL printed by Vite. `npm.cmd run build` checks TypeScript and
creates the deployable `dist` folder. Vercel's project root will be `web`.

## Connect approved monthly data

From the repository root, with the `transitiq` AWS profile available:

```powershell
& .\.venv\Scripts\python.exe -m web.scripts.export_home_data `
  --bucket transitiq-data-3847-2026-830460571487-us-east-1-an `
  --run-id 20261125T015840Z-6f7c5713
```

The script reads one approved Gold manifest and metrics file, verifies its
SHA-256 hash, and writes only four latest-month estimates plus source metadata
to `public/data/home.json`. Review that file before committing or deploying.
The data is intentionally public once included in the website build.

## Connect approved Ridership page data

From the repository root, after AWS login:

```powershell
& .\.venv\Scripts\python.exe -m web.scripts.export_ridership_data `
  --bucket transitiq-data-3847-2026-830460571487-us-east-1-an `
  --monthly-run-id 20261125T015840Z-6f7c5713 `
  --daily-run-id 20261203T155916Z-40b6782e `
  --profile transitiq --region us-east-1
```

The exporter checks both Gold manifests, hashes, service coverage, and quality
reports before updating `public/data/ridership.json`. Review the local file
before publishing. Both source versions remain unchanged in S3.

## Connect hourly and occupancy views

The Ridership page has checked historical station groups and a labeled
historical forecast evaluation. The hourly and LIRR occupancy exports are
connected. Current predictions are not published on the page.

After `aws login --profile transitiq`, run these from the repository root:

```powershell
& .\.venv\Scripts\python.exe -m web.scripts.export_ridership_hourly `
  --start-month 2025-01 --end-month 2026-10 `
  --bucket transitiq-data-3847-2026-830460571487-us-east-1-an `
  --profile transitiq --region us-east-1

& .\.venv\Scripts\python.exe -m web.scripts.export_ridership_occupancy `
  --start-month 2024-01 --end-month 2026-09 `
  --bucket transitiq-data-3847-2026-830460571487-us-east-1-an `
  --profile transitiq --region us-east-1
```

The first exporter checks each selected hourly Gold month and reads the latest
approved Silver file to compare weekday morning, evening, and other hours.
The second checks 33 LIRR trip and stop months against Gold, quality reports,
and Silver hashes, then publishes monthly totals and measured trip examples
with stop detail.
Both commands read AWS without changing it. Review the generated public JSON
files before deployment. The hourly chart is scoped to the latest selected
month, with a longer observed monthly trend. The occupancy detail is scoped to
one month. No line-specific entries or occupancy outside the measured sources
are inferred. The LIRR selector covers January 2024 through September 2026,
when both trip and stop sources are present. Earlier trip-only history remains
in S3 and is not shown in this joined view.

## Refresh station locations

From the repository root, run:

```powershell
& .\.venv\Scripts\python.exe -m web.scripts.export_stations
```

It checks the public MTA station reference and writes
`web/public/data/stations.json` for the next website build.
