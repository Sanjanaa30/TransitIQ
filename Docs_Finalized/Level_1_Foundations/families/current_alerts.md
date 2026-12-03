# Current service alerts

**Source:** [MTA developer feeds, including GTFS-Realtime Service Alerts](https://www.mta.info/developers). Review the [MTA feed terms](https://www.mta.info/developers/terms-and-conditions) when implementing and before launch.

## Visitor question

“What current or upcoming notice affects my selected service?” The first alert feature is a **recent snapshot**. Each notice should show its published message, verified affected service or route, capture time, and whether that snapshot is fresh, stale, or unavailable. The dashboard should read our checked snapshot so a visitor does not need direct feed access.

The dashboard also needs a **from/to station alert explorer**: choose origin and destination, see supported route options and their ordered stops, then click any stop to see notices whose published stop selector matches that station. Keep route-wide or agency-wide advisories visible in a separate section; a route selector alone does not prove that a particular stop is affected. A connected station complex may have several platform stop IDs, so match all applicable IDs. For multi-agency journeys, show the agency on each leg and include only verified transfers.

## What is and is not established

The first [manual AWS feed snapshot](../../Level_5_Operations/current_alerts.md) now exists. Its service mapping and saved files passed a bounded check. Public snapshot hosting and hourly refresh have **not** been built. A saved current snapshot cannot recreate a history of old alerts. An alert update is not necessarily a distinct disruption, and a first and last update timestamp are not a verified incident duration. Earlier archived-source research found repeated records and changed wording, so historical incident counts remain outside the first dashboard.

## Processing contract

1. Fetch the feed's GTFS-Realtime JSON representation in a bounded backend job.
2. Preserve the original fetch time and source revision or feed timestamp where available.
3. Map route and service identifiers to Subway, SIR, LIRR, and Metro-North only after checking the actual feed values. Keep unmapped notices out of a falsely specific service view.
4. Publish one complete checked snapshot. If the fetch or mapping fails, show a stale or unavailable state and retain the last valid snapshot with its real capture time.
5. Keep the schedule off during development. The agreed first operational schedule is **hourly after the dashboard is ready**, subject to successful access, freshness, and cost checks.
6. Build route options from current MTA GTFS schedules and checked station/complex references; use ordered stop sequences and verified transfers. Join alert `agency_id`, `route_id`, and `stop_id` selectors to those options. Distinguish an explicit stop match from a broader route or agency notice, and do not infer a station from headline text alone.
