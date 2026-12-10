# Deploy TransitIQ to Vercel

**Prepared December 10, 2026.** This guide deploys the existing React/Vite website and its committed, dated JSON exports. It does not refresh AWS data or create an alert scheduler.

## What will go online

The app in [web](../web/README.md) has Home, Ridership, Service alerts, Service overview, and Fares pages. Its historical charts read the files in `web/public/data`. Those files are copied into the public website build, so visitors can download them. The current alerts and Subway arrivals features request the MTA feeds from the browser when a visitor opens the site; verify these features on the final URL, including stale and unavailable states. The AI assistant is not part of this first release.

## Before connecting Vercel

1. Review `web/public/data` and confirm that every included file may be public. In particular, `ridership-catboost-preview.json` is an **old experimental preview**, not a current forecast.
2. Check the latest dates shown by the exports. Deployment does **not** fetch new Gold versions or update a source date.
3. Run the production build from the repository root:

   ```powershell
   cd .\web
   npm.cmd ci
   npm.cmd run build
   ```

4. Commit and push the reviewed code and website data to the GitHub repository you want Vercel to use. Do not commit `.env`, AWS credentials, `.venv`, `node_modules`, or `web/dist`; the root `.gitignore` excludes these.

## Create the Vercel project

1. Sign in to Vercel and choose **Add New â†’ Project**.
2. Import the TransitIQ GitHub repository.
3. Select the free **Hobby** plan for this personal, non-commercial portfolio site.
4. Set **Root Directory** to `web`.
5. Confirm **Framework Preset** is **Vite**, **Build Command** is `npm run build`, and **Output Directory** is `dist`.
6. Leave environment variables empty for this first static deployment. Do not put AWS credentials in a `VITE_` variable; Vite embeds those values in browser code.
7. Review the deployment preview and then deploy to production when ready.

Vercel uses [web/vercel.json](../web/vercel.json) for direct links to `/ridership`, `/service-alerts`, `/service-overview`, and `/fares`. The app uses root-relative `/data/` URLs, so `web` must be the project root. [Vercel's Vite documentation](https://vercel.com/docs/frameworks/frontend/vite) explains the build and SPA routing behavior.

## Check the deployed URL

Open these URLs directly in a fresh browser tab; do not rely only on clicking links from Home:

| URL | Expected result |
| --- | --- |
| `/` | Home loads the four dated service cards and station map. |
| `/ridership` | Monthly, daily, hourly, and bounded occupancy panels load from approved exports. |
| `/service-alerts` | Page loads even if the current MTA feed is unavailable; dates and unavailable state are clear. |
| `/service-overview` | Historical reliability and the dated experimental SIR forecast load. |
| `/fares` | Fare activity and the bounded Penn Stationâ€“Babylon table example load. |
| `/data/home.json` | Public JSON returns the reviewed, dated export. |

Also check:

- Browser console and Network tab for missing assets, failed `/data/` requests, and failed MTA feed requests.
- Mobile width, keyboard navigation, chart hover/tap behavior, map pin selection, and source links.
- Current alerts: feed time and stale/unavailable messaging. A successful local feed call does not guarantee the deployed browser can call it.
- Subway arrivals: predictions and the time they were checked; do not present stale values as live.
- Page labels identifying TransitIQ as independent and not an official MTA service.

If a direct page link returns a 404, verify that the deployed commit contains `web/vercel.json` and that Vercel's Root Directory is `web`. If a data file returns a 404, verify it is in `web/public/data` in the deployed commit. If an MTA feed fails, leave its unavailable state visible and investigate browser access or a server-hosted refresh before describing it as live.

## Costs and later backend work

Vercel Hobby is free for personal, non-commercial use within its published limits. Its usage is separate from the AWS account's remaining credits. [Vercel Hobby terms and limits](https://vercel.com/docs/plans/hobby) can change; verify them when you create the account.

Existing AWS S3 and Athena usage have their own AWS charges and credit rules. A later AI feature needs a server-side API, access controls, cost limits, and a reviewed evidence set. Keep its credentials out of browser code.

Historical JSON refresh is a deliberate exporter run followed by a new website deployment. The current browser feed behavior is separate from the planned scheduled server snapshot. Document and test that path before claiming continuous hosted refresh.

