# Subway live-arrival pilot

## One-station scope

The first pilot uses [MTA Subway Realtime](https://www.mta.info/document/134521) for the **1, 2, and 3** lines at **Times Sq-42 St**. The station reference identifies GTFS stop `127` in complex `611`; live predictions use directional IDs `127N` and `127S`. The feed is a changing snapshot of train trips and predicted stop times, not historical fare entries or measured arrivals.

`src/transitiq/ingestion/subway_arrivals.py` fetches the MTA feed's JSON representation, checks its timestamp and trip fields, and selects predictions within the next hour. Silver retains every valid selected-stop prediction; Gold keeps at most five per direction with route, predicted UTC arrival, last-movement state where available, station ID, capture time, and a two-minute stale-after time. The original response is kept as compressed Bronze for this manual pilot. The job checks the saved station reference before any S3 write and writes a complete manifest last.

**December 3, 2026 saved pilot:** version `20261203T141404Z-0243f909` had 59 usable predictions within the next hour; 10 were selected for the display. Nine displayed trips had recent movement and one was marked `check_train`. The feed was 16 seconds old at capture. The saved station reference matched stop `127`, and S3 read-back confirmed all four data files' counts and SHA-256 hashes against the complete manifest. These predictions are already past by the time this note is read.

The saved manifest is at `s3://transitiq-data-3847-2026-830460571487-us-east-1-an/gold/subway-arrivals/station_id=127/version=20261203T141404Z-0243f909/manifest.json`.

Run a preview from the project root with `python -m src.transitiq.ingestion.subway_arrivals`. To publish another checked version, use `python -m src.transitiq.ingestion.subway_arrivals --bucket <TransitIQ bucket> --profile transitiq --region us-east-1 --publish`.

## Before public use

The dashboard must recompute freshness from `stale_after_utc`; a failed refresh must show stale or unavailable, never a zero-minute prediction. The pilot marks a train's movement `recent`, `check_train`, or `unknown` from the vehicle timestamp when one exists. The dashboard must display the check/unknown state clearly before public use. The arrival feature must use a short refresh interval or a cached on-demand endpoint; the hourly alert schedule is not suitable for arrivals. No schedule or public website pointer is enabled.

`python -m src.transitiq.operations.check_live --feed arrivals --bucket <bucket>` verifies the latest complete Gold file against its manifest and reports `CURRENT`, `STALE`, or `UNAVAILABLE`. The December 3 manual pilot correctly became `STALE` two minutes after capture.
