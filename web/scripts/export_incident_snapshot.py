"""Export a checked, dated MTA alert snapshot with exact station selectors."""

import argparse
import hashlib
from io import BytesIO
import json
from pathlib import Path

import pyarrow.parquet as pq

from src.transitiq.operations.check_live import latest_snapshot
from src.transitiq.processing.verify_network_references_athena import REFERENCE_VERSION
from src.transitiq.s3_store import read_bytes, s3_client


OUTPUT = Path("web/public/data/service-incidents.json")
STATIONS = Path("web/public/data/stations.json")
STOP_MAP = Path("web/public/data/alert-stop-map.json")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bucket", required=True)
    parser.add_argument("--profile", default="transitiq")
    parser.add_argument("--region", default="us-east-1")
    args = parser.parse_args()
    s3 = s3_client(args.profile, args.region)
    manifest_key, snapshot = latest_snapshot(s3, args.bucket, "alerts")
    if snapshot is None:
        raise ValueError("No completed, hash-verified alert snapshot")

    quality_key = f"quality/mta/references/network/version={REFERENCE_VERSION}/report.json"
    reference_key = f"silver/mta/references/subway-stations/version={REFERENCE_VERSION}/records.parquet"
    quality = json.loads(read_bytes(s3, args.bucket, quality_key))
    reference_body = read_bytes(s3, args.bucket, reference_key)
    if (quality.get("status") != "passed"
            or quality.get("run_id") != REFERENCE_VERSION
            or hashlib.sha256(reference_body).hexdigest()
            != quality["parquet_sha256"]["subway-stations"]):
        raise ValueError("Station reference differs from its quality report")
    reference = pq.read_table(BytesIO(reference_body),
                              columns=["gtfs_stop_id", "complex_id", "service_id"]).to_pylist()
    if len(reference) != quality["table_rows"]["subway-stations"]:
        raise ValueError("Station reference row count changed")
    stop_to_complex = {row["gtfs_stop_id"]: row["complex_id"] for row in reference}
    if len(stop_to_complex) != len(reference):
        raise ValueError("Repeated GTFS stop ID in reference")
    station_ids = {str(row["id"]) for row in
                   json.loads(STATIONS.read_text(encoding="utf-8"))["stations"]}

    notices = []
    exact_count = 0
    for notice in snapshot["notices"]:
        affected = notice["affected"]
        stop_ids = {selector["stop_id"] for selector in affected
                    if selector.get("agency_id") == "MTASBWY" and selector.get("stop_id")}
        unknown = stop_ids - stop_to_complex.keys()
        if unknown:
            raise ValueError(f"Unknown Subway/SIR stop selectors: {sorted(unknown)[:5]}")
        complexes = sorted({stop_to_complex[stop_id] for stop_id in stop_ids}, key=int)
        if set(complexes) - station_ids:
            raise ValueError("Alert maps to a complex absent from website station reference")
        exact_count += bool(complexes)
        notices.append({
            "id": notice["id"],
            "headline": notice["headline"],
            "description": notice.get("description"),
            "serviceIds": notice["service_ids"],
            "routeIds": sorted({selector["route_id"] for selector in affected
                                if selector.get("route_id")}),
            "complexIds": complexes,
            "activePeriods": notice["active_periods"],
            "timingAtCapture": notice["timing_at_capture"],
            "alertType": notice.get("alert_type"),
        })
    if len({notice["id"] for notice in notices}) != len(notices):
        raise ValueError("Repeated notice ID")

    stop_map_output = {
        "status": "checked_reference", "version": REFERENCE_VERSION,
        "stops": stop_to_complex,
    }
    STOP_MAP.write_text(json.dumps(stop_map_output, separators=(",", ":")) + "\n",
                        encoding="utf-8")

    output = {
        "status": "checked_historical_snapshot",
        "sourceUrl": snapshot["source_url"],
        "capturedAtUtc": snapshot["captured_at_utc"],
        "staleAfterUtc": snapshot["stale_after_utc"],
        "manifest": f"s3://{args.bucket}/{manifest_key}",
        "referenceVersion": REFERENCE_VERSION,
        "notices": notices,
    }
    OUTPUT.write_text(json.dumps(output, ensure_ascii=False, separators=(",", ":")) + "\n",
                      encoding="utf-8")
    print(f"PASS: {len(notices)} checked notices; {exact_count} with exact Subway/SIR complexes")
    print(f"Captured: {output['capturedAtUtc']}; stale after: {output['staleAfterUtc']}")
    print(f"Website export: {OUTPUT}")
    print(f"Stop map: {STOP_MAP}")


if __name__ == "__main__":
    main()
