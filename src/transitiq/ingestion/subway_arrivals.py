"""Build one manual Times Sq–42 St Subway arrival snapshot."""

import argparse
from collections import Counter
from datetime import datetime, timedelta, timezone
import gzip
import hashlib
from io import BytesIO
import json
import os
from urllib.request import Request, urlopen
from uuid import uuid4

from src.transitiq.s3_store import put_immutable, read_bytes, s3_client


# This 1/2/3 feed includes stop 127, the Broadway–7 Av station at complex 611.
FEED_URL = "https://api-endpoint.mta.info/Dataservice/mtagtfsfeeds/nyct%2Fgtfs.json"
REFERENCE_VERSION = "20261202T192729Z-43911a62"
STOP_ID = "127"
STOP_NAME = "Times Sq-42 St"
COMPLEX_ID = "611"
MAX_BYTES = 5_000_000


def iso(seconds: int) -> str:
    return datetime.fromtimestamp(int(seconds), timezone.utc).isoformat()


def fetch_feed() -> tuple[bytes, dict, datetime]:
    request = Request(FEED_URL, headers={"User-Agent": "TransitIQ/1.0", "Accept": "application/json"})
    with urlopen(request, timeout=30) as response:
        body = response.read(MAX_BYTES + 1)
        if response.status != 200 or "json" not in response.headers.get("Content-Type", ""):
            raise ValueError("MTA did not return the Subway feed as JSON")
    captured_at = datetime.now(timezone.utc)
    if not body or len(body) > MAX_BYTES:
        raise ValueError("Subway feed is empty or exceeds the size limit")
    return body, json.loads(body), captured_at


def build_snapshot(feed: dict, captured_at: datetime) -> tuple[dict, dict, list[dict]]:
    """Select future stop predictions while preserving the entire feed in Bronze."""
    header, entities = feed.get("header", {}), feed.get("entity")
    if (header.get("gtfs_realtime_version") != "1.0"
            or header.get("incrementality") not in (0, "FULL_DATASET")
            or not isinstance(entities, list) or not entities):
        raise ValueError("Missing full Subway trip-update feed")
    feed_time = datetime.fromtimestamp(int(header["timestamp"]), timezone.utc)
    age = captured_at - feed_time
    if age < -timedelta(minutes=2) or age > timedelta(minutes=5):
        raise ValueError(f"Subway feed is too old or ahead of the clock: {age}")

    last_movement = {}
    for entity in entities:
        vehicle = entity.get("vehicle") or {}
        trip = vehicle.get("trip") or {}
        if vehicle.get("timestamp") and trip.get("trip_id"):
            key = (trip.get("start_date"), trip.get("trip_id"), trip.get("route_id"))
            last_movement[key] = max(int(vehicle["timestamp"]), last_movement.get(key, 0))

    predictions, seen = [], set()
    matched_stops = 0
    for entity in entities:
        update = entity.get("trip_update")
        if not update:
            continue
        trip = update.get("trip") or {}
        route, trip_id, service_date = (trip.get("route_id"), trip.get("trip_id"),
                                        trip.get("start_date"))
        for stop in update.get("stop_time_update") or []:
            stop_id = stop.get("stop_id")
            if stop_id not in {STOP_ID + "N", STOP_ID + "S"}:
                continue
            matched_stops += 1
            arrival = (stop.get("arrival") or stop.get("departure") or {}).get("time")
            if route not in {"1", "2", "3"} or not trip_id or not service_date or arrival is None:
                raise ValueError("Selected stop prediction lacks trip or arrival fields")
            key = (service_date, trip_id, stop_id)
            if key in seen:
                raise ValueError(f"Repeated trip prediction at selected stop: {key}")
            seen.add(key)
            seconds_away = int(arrival) - int(captured_at.timestamp())
            if 0 <= seconds_away <= 3600:
                moved_at = last_movement.get((service_date, trip_id, route))
                movement_age = int(captured_at.timestamp()) - moved_at if moved_at else None
                predictions.append({
                    "route_id": route, "stop_id": stop_id,
                    "direction": "northbound" if stop_id.endswith("N") else "southbound",
                    "trip_id": trip_id, "service_date": service_date,
                    "predicted_arrival_utc": iso(arrival),
                    "last_movement_utc": iso(moved_at) if moved_at else None,
                    "movement_state": ("unknown" if movement_age is None else
                                       "recent" if -30 <= movement_age <= 90 else "check_train"),
                })

    if not matched_stops or not predictions:
        raise ValueError("No usable predictions for Times Sq–42 St; do not publish an empty arrival board")
    predictions.sort(key=lambda row: (row["predicted_arrival_utc"], row["route_id"]))
    # Keep at most five predictions in each direction.
    next_trains = ([row for row in predictions if row["direction"] == "northbound"][:5]
                   + [row for row in predictions if row["direction"] == "southbound"][:5])
    snapshot = {
        "station_name": STOP_NAME, "complex_id": COMPLEX_ID,
        "gtfs_stop_id": STOP_ID, "routes": ["1", "2", "3"],
        "timezone": "America/New_York", "source_url": FEED_URL,
        "captured_at_utc": captured_at.isoformat(),
        "feed_timestamp_utc": feed_time.isoformat(),
        "stale_after_utc": (captured_at + timedelta(minutes=2)).isoformat(),
        "next_trains": next_trains,
    }
    quality = {
        "status": "passed", "source_entities": len(entities),
        "matched_stop_predictions": matched_stops,
        "future_predictions_within_hour": len(predictions),
        "published_board_rows": len(next_trains),
        "by_direction": dict(Counter(row["direction"] for row in predictions)),
        "movement_states": dict(Counter(row["movement_state"] for row in next_trains)),
        "feed_age_seconds_at_capture": int(age.total_seconds()),
        "note": "Times are MTA predictions, not measured arrivals. Unknown movement may mean a train has not started. Check-train marks movement older than 90 seconds or ahead of the capture clock.",
    }
    return snapshot, quality, predictions


def json_bytes(value: dict | list) -> bytes:
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")


def verify_saved_station(client, bucket: str) -> None:
    """Use the versioned reference already checked against MTA station IDs."""
    import pyarrow.parquet as pq

    key = ("silver/mta/references/subway-stations/"
           f"version={REFERENCE_VERSION}/records.parquet")
    rows = pq.read_table(BytesIO(read_bytes(client, bucket, key))).to_pylist()
    matches = [row for row in rows if row["gtfs_stop_id"] == STOP_ID]
    if (len(matches) != 1 or matches[0]["complex_id"] != COMPLEX_ID
            or matches[0]["stop_name"] != STOP_NAME):
        raise ValueError("Pilot stop differs from the saved MTA station reference")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bucket", default=os.getenv("TRANSITIQ_S3_BUCKET"))
    parser.add_argument("--profile", default=os.getenv("AWS_PROFILE", "transitiq"))
    parser.add_argument("--region", default=os.getenv("AWS_REGION", "us-east-1"))
    parser.add_argument("--publish", action="store_true")
    args = parser.parse_args()
    if args.publish and not args.bucket:
        parser.error("Pass --bucket before --publish")

    body, feed, captured_at = fetch_feed()
    snapshot, quality, predictions = build_snapshot(feed, captured_at)
    print(f"PASS: {quality['future_predictions_within_hour']} Times Sq-42 St predictions within one hour")
    print(f"Next trains: {quality['published_board_rows']}; feed age: {quality['feed_age_seconds_at_capture']} seconds")
    print(f"Movement states on board: {quality['movement_states']}")
    for row in snapshot["next_trains"][:3]:
        print(f"  {row['route_id']} {row['direction']}: {row['predicted_arrival_utc']}")
    if not args.publish:
        print("Preview only: nothing saved. Add --publish to save one versioned snapshot.")
        return

    client = s3_client(args.profile, args.region)
    client.head_bucket(Bucket=args.bucket)
    verify_saved_station(client, args.bucket)
    version = captured_at.strftime("%Y%m%dT%H%M%SZ") + "-" + uuid4().hex[:8]
    bronze = f"bronze/mta/subway-arrivals/station_id={STOP_ID}/run_id={version}"
    silver = f"silver/mta/subway-arrivals/station_id={STOP_ID}/version={version}"
    gold = f"gold/subway-arrivals/station_id={STOP_ID}/version={version}"
    files = {
        f"{bronze}/response.json.gz": (gzip.compress(body), "application/gzip"),
        f"{silver}/predictions.json": (json_bytes(predictions), "application/json"),
        f"{silver}/quality.json": (json_bytes(quality), "application/json"),
        f"{gold}/arrivals.json": (json_bytes(snapshot), "application/json"),
    }
    manifest = {
        "status": "complete", "version": version,
        "station_reference_version": REFERENCE_VERSION,
        "captured_at_utc": snapshot["captured_at_utc"],
        "files": {key: {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
                  for key, (data, _) in files.items()},
    }
    for key, (data, content_type) in files.items():
        put_immutable(client, args.bucket, key, data, content_type)
    put_immutable(client, args.bucket, f"{gold}/manifest.json", json_bytes(manifest), "application/json")
    print(f"PASS: complete arrival snapshot at s3://{args.bucket}/{gold}/manifest.json")
    print("No schedule or website publication pointer was changed.")


if __name__ == "__main__":
    main()
