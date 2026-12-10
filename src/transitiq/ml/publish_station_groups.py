"""Add checked station names to the reviewed usage groups and save Gold JSON."""

import argparse
import csv
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path

import pyarrow.parquet as pq

from src.transitiq.processing.verify_network_references_athena import REFERENCE_VERSION
from src.transitiq.s3_store import put_immutable, read_bytes, s3_client


def sha256(body):
    return hashlib.sha256(body).hexdigest()


def json_body(value):
    return (json.dumps(value, indent=2, sort_keys=True) + "\n").encode("utf-8")


def build_groups(assignments, diagnostics, reference_rows):
    """Require every assigned ID to match one published Subway complex."""
    if (diagnostics.get("status") != "exploratory_not_published"
            or diagnostics.get("chosen_groups_for_review") != 2
            or diagnostics.get("included_complexes") != len(assignments)):
        raise ValueError("Group review and assignments do not match")
    reference = {row["complex_id"]: row for row in reference_rows
                 if row["service_id"] == "subway"}
    if len(reference) != sum(row["service_id"] == "subway" for row in reference_rows):
        raise ValueError("Reference has duplicate Subway complex IDs")
    labels = {"1": "Morning-entry pattern", "2": "Evening-entry pattern"}
    centers = diagnostics["centroids_weekday_weekend"]
    if len(centers) != 2 or any(len(center) != 48 for center in centers):
        raise ValueError("Expected two 48-hour weekday/weekend group profiles")
    morning = [sum(center[7:10]) for center in centers]
    evening = [sum(center[16:20]) for center in centers]
    if not (morning[0] > morning[1] and evening[1] > evening[0]):
        raise ValueError("Saved profiles no longer support the reviewed group names")
    result, seen = [], set()
    for row in assignments:
        station = row["station_complex_id"]
        if station in seen or station not in reference or row["group_id"] not in labels:
            raise ValueError(f"Missing, repeated, or invalid Subway complex: {station}")
        seen.add(station)
        if int(row["complete_days"]) > int(row["expected_days"]):
            raise ValueError(f"Invalid complete-day count: {station}")
        ref = reference[station]
        result.append({"station_complex_id": station,
                       "station_name": ref["display_name"] or ref["stop_name"],
                       "borough": ref["borough"],
                       "daytime_routes": ref["daytime_routes"],
                       "group": labels[row["group_id"]],
                       "complete_day_pct": float(row["complete_day_pct"])})
    if set(diagnostics["excluded_ids"]) & seen:
        raise ValueError("An excluded station was assigned a group")
    return sorted(result, key=lambda row: (row["station_name"], row["station_complex_id"]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bucket", default=os.getenv("TRANSITIQ_S3_BUCKET"))
    parser.add_argument("--profile", default=os.getenv("AWS_PROFILE", "transitiq"))
    parser.add_argument("--region", default=os.getenv("AWS_REGION", "us-east-1"))
    parser.add_argument("--publish", action="store_true")
    args = parser.parse_args()
    if not args.bucket:
        parser.error("Pass --bucket")

    stem = "station_groups_2026-01_to_2026-10"
    folder = Path("outputs/ml")
    csv_bytes = (folder / f"{stem}.csv").read_bytes()
    diagnostics_bytes = (folder / f"{stem}_diagnostics.json").read_bytes()
    assignments = list(csv.DictReader(csv_bytes.decode("utf-8").splitlines()))
    diagnostics = json.loads(diagnostics_bytes)

    s3 = s3_client(args.profile, args.region)
    version = REFERENCE_VERSION
    report_key = f"quality/mta/references/network/version={version}/report.json"
    report = json.loads(read_bytes(s3, args.bucket, report_key))
    ref_key = f"silver/mta/references/subway-complexes/version={version}/records.parquet"
    ref_bytes = read_bytes(s3, args.bucket, ref_key)
    if (report.get("status") != "passed" or report.get("run_id") != version
            or sha256(ref_bytes) != report["parquet_sha256"]["subway-complexes"]):
        raise ValueError("Subway reference does not match its checked quality report")
    reference_rows = pq.read_table(BytesIO(ref_bytes)).to_pylist()
    if len(reference_rows) != report["table_rows"]["subway-complexes"]:
        raise ValueError("Subway reference row count changed")

    groups = build_groups(assignments, diagnostics, reference_rows)
    result = {"status": "historical_usage_groups", "period": diagnostics["period"],
              "measure": "share of estimated fare entries by local hour, not unique riders",
              "group_method": "kmeans_on_complete_weekday_and_weekend_day_profiles",
              "group_count": 2, "assigned_station_count": len(groups),
              "unassigned_low_coverage_count": diagnostics["excluded_complexes"],
              "source_sets": diagnostics["source_sets"],
              "reference_version": version,
              "note": "Groups describe past entry timing; they do not predict future entries or explain travel reasons.",
              "stations": groups}
    body = json_body(result)
    local = folder / f"{stem}_named.json"
    local.write_bytes(body)
    counts = {name: sum(row["group"] == name for row in groups)
              for name in ("Morning-entry pattern", "Evening-entry pattern")}
    print(f"PASS: joined {len(groups)} groups to checked Subway complex names; {counts}")
    for name in counts:
        examples = [row["station_name"] for row in groups if row["group"] == name][:3]
        print(f"  {name}: {', '.join(examples)}")
    print(f"Local dashboard JSON: {local.resolve()}")
    if not args.publish:
        print("Preview only: no S3 write. Add --publish to save a versioned Gold result.")
        return

    suffix = sha256(body)[:12]
    root = f"gold/ml/station-usage-groups/period=2026-01_to_2026-10/version={suffix}"
    manifest = {"status": "passed", "period": diagnostics["period"],
                "assigned_station_count": len(groups), "group_counts": counts,
                "reference_version": version, "reference_sha256": sha256(ref_bytes),
                "assignments_sha256": sha256(csv_bytes),
                "diagnostics_sha256": sha256(diagnostics_bytes),
                "group_file": "groups.json", "group_sha256": sha256(body)}
    put_immutable(s3, args.bucket, root + "/groups.json", body, "application/json")
    put_immutable(s3, args.bucket, root + "/manifest.json",
                  json_body(manifest), "application/json")
    if read_bytes(s3, args.bucket, root + "/groups.json") != body:
        raise ValueError("Saved Gold groups differ from the checked local result")
    print(f"PASS: versioned Gold station groups: s3://{args.bucket}/{root}/manifest.json")


if __name__ == "__main__":
    main()
