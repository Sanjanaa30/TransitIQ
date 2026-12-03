"""Fetch one current MTA alert snapshot; publish only after all checks pass."""

import argparse
from collections import Counter
from datetime import datetime, timedelta, timezone
import gzip
import hashlib
import json
import os
from urllib.request import Request, urlopen
from uuid import uuid4

from src.transitiq.s3_store import put_immutable, s3_client


# The encoded slash is required by this MTA endpoint. Its JSON representation
# contains the same GTFS-Realtime alerts without a Protocol Buffers dependency.
FEED_URL = "https://api-endpoint.mta.info/Dataservice/mtagtfsfeeds/camsys%2Fall-alerts.json"
MAX_BYTES = 5_000_000
MAX_FEED_AGE = timedelta(minutes=30)


def utc_time(seconds: int) -> str:
    return datetime.fromtimestamp(int(seconds), timezone.utc).isoformat()


def english_text(field: dict) -> str | None:
    """Take published plain English, never the HTML variant."""
    return next((part["text"] for part in field.get("translation", [])
                 if part.get("language") == "en" and part.get("text")), None)


def service_for(selector: dict) -> str | None:
    agency, route = selector.get("agency_id"), selector.get("route_id")
    if agency == "MTASBWY" and route == "SI":
        return "sir"
    if agency == "MTASBWY" and route:
        return "subway"
    return {"LI": "lirr", "MNR": "mnr"}.get(agency)


def read_feed() -> tuple[bytes, dict, datetime]:
    request = Request(FEED_URL, headers={"User-Agent": "TransitIQ/1.0", "Accept": "application/json"})
    with urlopen(request, timeout=30) as response:
        body = response.read(MAX_BYTES + 1)
        if response.status != 200 or "json" not in response.headers.get("Content-Type", ""):
            raise ValueError("MTA did not return a JSON alert feed")
    captured_at = datetime.now(timezone.utc)
    if not body or len(body) > MAX_BYTES:
        raise ValueError("MTA alert response is empty or exceeds the size limit")
    return body, json.loads(body), captured_at


def build_snapshot(feed: dict, captured_at: datetime) -> tuple[dict, dict]:
    """Keep one notice per feed entity and record every unsupported mapping."""
    header, entities = feed.get("header", {}), feed.get("entity")
    if (header.get("incrementality") != "FULL_DATASET"
            or header.get("gtfs_realtime_version") != "2.0"
            or not isinstance(entities, list) or not entities):
        raise ValueError("Missing full GTFS-Realtime alert feed")
    feed_time = datetime.fromtimestamp(int(header["timestamp"]), timezone.utc)
    age = captured_at - feed_time
    if age < -timedelta(minutes=5) or age > MAX_FEED_AGE:
        raise ValueError(f"MTA alert feed timestamp is outside the freshness limit: {age}")

    notices, seen_ids, unmapped = [], set(), Counter()
    excluded = Counter()
    for entity in entities:
        notice_id, alert = entity.get("id"), entity.get("alert")
        if not notice_id or notice_id in seen_ids or not isinstance(alert, dict):
            raise ValueError("Missing, repeated, or non-alert feed entity")
        seen_ids.add(notice_id)
        title = english_text(alert.get("header_text", {}))
        if not title:
            raise ValueError(f"Alert lacks a plain-English headline: {notice_id}")
        selectors = alert.get("informed_entity", [])
        if not selectors:
            raise ValueError(f"Alert lacks affected entities: {notice_id}")
        services = sorted({service_for(item) for item in selectors} - {None})
        for item in selectors:
            if service_for(item) is None:
                unmapped[item.get("agency_id", "missing_agency")] += 1
        if not services:
            excluded["unsupported_service"] += 1
            continue  # Keep unsupported notices in Bronze, not in the rail view.
        raw_periods = alert.get("active_period", [])
        active = any(int(p.get("start", 0)) <= captured_at.timestamp()
                     and (not p.get("end") or captured_at.timestamp() < int(p["end"]))
                     for p in raw_periods)
        upcoming = any(int(p["start"]) > captured_at.timestamp()
                       for p in raw_periods if p.get("start"))
        if not active and not upcoming:
            excluded["expired_or_unknown_period"] += 1
            continue
        periods = [{key: utc_time(period[key]) for key in ("start", "end") if key in period}
                   for period in raw_periods]
        source_info = alert.get("transit_realtime.mercury_alert", {})
        notices.append({
            "id": notice_id, "service_ids": services,
            "affected": [{"agency_id": item.get("agency_id"),
                          "route_id": item.get("route_id"), "stop_id": item.get("stop_id")}
                         for item in selectors if service_for(item)],
            "headline": title,
            "description": english_text(alert.get("description_text", {})),
            "alert_type": source_info.get("alert_type"),
            "timing_at_capture": "active" if active else "upcoming",
            "active_periods": periods,
            "source_updated_at_utc": (utc_time(source_info["updated_at"])
                                      if source_info.get("updated_at") else None),
        })

    if not notices:
        raise ValueError("No supported rail notices in the feed; review the service mapping")
    snapshot = {
        "source_url": FEED_URL,
        "captured_at_utc": captured_at.isoformat(),
        "feed_timestamp_utc": feed_time.isoformat(),
        "stale_after_utc": (captured_at + timedelta(minutes=90)).isoformat(),
        "notices": notices,
    }
    quality = {
        "status": "passed", "source_entities": len(entities),
        "supported_notices": len(notices),
        "notices_by_service": dict(Counter(service for row in notices for service in row["service_ids"])),
        "notices_by_timing": dict(Counter(row["timing_at_capture"] for row in notices)),
        "excluded_entities": dict(excluded),
        "unmapped_selectors_by_agency": dict(unmapped),
        "feed_age_seconds_at_capture": int(age.total_seconds()),
        "note": "One entity is one notice, not one disruption. A missing notice is not proof of normal service. Recompute freshness when serving this snapshot.",
    }
    return snapshot, quality


def json_bytes(value: dict) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bucket", default=os.getenv("TRANSITIQ_S3_BUCKET"))
    parser.add_argument("--profile", default=os.getenv("AWS_PROFILE", "transitiq"))
    parser.add_argument("--region", default=os.getenv("AWS_REGION", "us-east-1"))
    parser.add_argument("--publish", action="store_true")
    args = parser.parse_args()
    if args.publish and not args.bucket:
        parser.error("Pass --bucket before --publish")

    body, feed, captured_at = read_feed()
    snapshot, quality = build_snapshot(feed, captured_at)
    print(f"PASS: {quality['source_entities']} feed notices; {quality['supported_notices']} supported rail notices")
    print(f"Services: {quality['notices_by_service']}; feed age: {quality['feed_age_seconds_at_capture']} seconds")
    print(f"Timing at capture: {quality['notices_by_timing']}; excluded: {quality['excluded_entities']}")
    if not args.publish:
        print("Preview only: nothing saved. Add --publish after reviewing these counts.")
        return

    client = s3_client(args.profile, args.region)
    client.head_bucket(Bucket=args.bucket)
    run_id = captured_at.strftime("%Y%m%dT%H%M%SZ") + "-" + uuid4().hex[:8]
    bronze = f"bronze/mta/current-alerts/run_id={run_id}"
    silver = f"silver/mta/current-alerts/version={run_id}"
    gold = f"gold/alerts/current/version={run_id}"
    files = {
        f"{bronze}/response.json.gz": (gzip.compress(body), "application/gzip"),
        f"{silver}/records.json": (json_bytes(snapshot), "application/json"),
        f"{gold}/alerts.json": (json_bytes(snapshot), "application/json"),
        f"{silver}/quality.json": (json_bytes(quality), "application/json"),
    }
    manifest = {
        "status": "complete", "run_id": run_id, "source_url": FEED_URL,
        "captured_at_utc": snapshot["captured_at_utc"],
        "feed_timestamp_utc": snapshot["feed_timestamp_utc"],
        "files": {key: {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
                  for key, (data, _) in files.items()},
    }
    for key, (data, content_type) in files.items():
        put_immutable(client, args.bucket, key, data, content_type)
    put_immutable(client, args.bucket, f"{gold}/manifest.json", json_bytes(manifest), "application/json")
    print(f"PASS: complete alert snapshot at s3://{args.bucket}/{gold}/manifest.json")
    print("No schedule or website publication pointer was changed.")


if __name__ == "__main__":
    main()
