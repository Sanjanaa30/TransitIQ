# Current MTA alerts on AWS

## First manual snapshot: December 2, 2026

`src/transitiq/ingestion/current_alerts.py` fetched the MTA's GTFS-Realtime **JSON representation** from the [all-alerts feed](https://api-endpoint.mta.info/Dataservice/mtagtfsfeeds/camsys%2Fall-alerts.json). The URL must contain `%2F`; a plain slash returned HTTP 403 in our check. The job needs no extra Python package or MTA key.

Version `20261202T195914Z-c645e359` contains **371 source notices** and **207 notices mapped to the four supported rail services**: 189 Subway, 4 SIR, 8 LIRR, and 6 Metro-North. A notice can affect more than one route; these are notice counts, not route counts or disruption counts. The exact numbers will change with the live feed.

The job saved the original response in compressed S3 Bronze, a checked notice list in Silver, and a small Gold JSON snapshot. A quality file records the source count, mapped counts, unmapped selector agencies, and feed age. The Gold manifest was written last. A read-back confirmed all four data files' sizes and SHA-256 hashes against that manifest.

| Output | Key under the TransitIQ S3 bucket |
| --- | --- |
| Original response | `bronze/mta/current-alerts/run_id=20261202T195914Z-c645e359/response.json.gz` |
| Checked notices | `silver/mta/current-alerts/version=20261202T195914Z-c645e359/records.json` |
| Quality decision | `silver/mta/current-alerts/version=20261202T195914Z-c645e359/quality.json` |
| Dashboard-ready snapshot | `gold/alerts/current/version=20261202T195914Z-c645e359/alerts.json` |
| Complete manifest | `gold/alerts/current/version=20261202T195914Z-c645e359/manifest.json` |

The saved capture time is `2026-12-02T19:59:14.459926+00:00`. This is a **past snapshot**, not current service status when viewed later. The result includes `stale_after_utc`, 90 minutes after capture; the future dashboard must compare that time to the current clock and visibly say **stale** or **unavailable**. A failed fetch must never become “no alerts.” No live website pointer or schedule was created.

## Mapping and limits

The inspected feed uses `MTASBWY` for Subway and SIR. Route `SI` maps to SIR; other nonempty routes under that agency map to Subway. `LI` maps to LIRR and `MNR` to Metro-North. Bus selectors are retained only in Bronze. Notices with no supported service mapping do not enter the rail Gold result. The Gold result keeps the MTA's plain-English headline, optional description, affected agency and route IDs, active periods, alert type, source update time, feed timestamp, and capture time.

The job rejects an empty, malformed, duplicated-ID, or old feed before publishing a new version. A snapshot of notices cannot establish historical disruption counts, and one entity does not necessarily equal one incident. Before launch, check route and station mappings against current MTA definitions, verify public hosting, and test the site's stale-state behavior. Hourly scheduling remains off until the dashboard is ready and its cost is checked.

The December 3 saved version `20261203T141428Z-75e30bc1` adds `timing_at_capture` (`active` or `upcoming`) and excludes expired or unknown-period rail notices. It contained 351 source notices and 217 supported rail notices: 20 active and 197 upcoming at capture. S3 read-back confirmed all four data files' counts and SHA-256 hashes. Its capture time was `2026-12-03T14:14:28.869612+00:00`; the result is a past snapshot, never a live status when viewed later.

For station filtering, this version already preserves each affected selector's `agency_id`, `route_id`, and `stop_id`. In this saved snapshot, 188 of the 217 supported notices had at least one explicit stop selector; 29 did not. All 1,665 Subway stop selectors matched an exact GTFS stop ID in the saved Subway station reference. This verifies that a stop-level join is possible for this snapshot. The planned frontend filter asks for agency, date, and one searchable station; the station picker distinguishes same-name stations by location and lines. That frontend filter is **not built yet**. Route-only or agency-only notices need a broader label, not an invented station match. A from/to route planner is outside this first filter's scope.

These are manual **current-feed snapshots**, not a historical alerts backfill. The Bronze copies preserve exactly what the live feed returned for verification. `python -m src.transitiq.operations.check_live --feed alerts --bucket <bucket>` reads only a complete, hash-verified version and reports whether its 90-minute freshness deadline has passed. The dashboard must use that result and never treat an old Bronze copy as a current alert.

Run a manual preview from the project root with `python -m src.transitiq.ingestion.current_alerts`. To save a new checked version, add `--bucket <TransitIQ bucket> --profile transitiq --region us-east-1 --publish`.
