"""Export checked hourly station summaries for the public Ridership page.

Run from the repository root. AWS is read only; only the selected latest
month's Silver hours are downloaded. Earlier months use checked Gold totals.
"""

import argparse
from collections import defaultdict
from datetime import date
from decimal import Decimal
import hashlib
from io import BytesIO
import json
from pathlib import Path

import boto3
import pyarrow.parquet as pq

from src.transitiq.ingestion.backfill_hourly_month import month_windows
from src.transitiq.ingestion.hourly_aggregates import source_id_for
from src.transitiq.s3_store import read_bytes


OUTPUT = Path("web/public/data/ridership-hourly.json")
STATIONS = Path("web/public/data/stations.json")


def months_between(first: str, last: str):
    year, month = map(int, first.split("-"))
    end_year, end_month = map(int, last.split("-"))
    while (year, month) <= (end_year, end_month):
        yield f"{year:04d}-{month:02d}"
        month += 1
        if month == 13:
            year, month = year + 1, 1


def active_set(s3, glue, bucket: str, month: str, source_id: str) -> str:
    root = (f"gold/hourly-entries/source_id={source_id}/month={month}/"
            "bronze_set_id=")
    listed = s3.list_objects_v2(Bucket=bucket, Prefix=root, Delimiter="/")
    sets = [item["Prefix"].rstrip("/").rsplit("bronze_set_id=", 1)[-1]
            for item in listed.get("CommonPrefixes", [])]
    if listed.get("IsTruncated") or not sets:
        raise ValueError(f"No approved hourly Gold set for {month}")
    try:
        partition = glue.get_partition(DatabaseName="transitiq_dev",
                                       TableName="hourly_complex_hour",
                                       PartitionValues=[month])["Partition"]
    except glue.exceptions.EntityNotFoundException:
        if len(sets) == 1:
            return sets[0]
        raise ValueError(f"Multiple sets and no active Glue partition for {month}")
    location = partition["StorageDescriptor"]["Location"]
    chosen = location.split("bronze_set_id=", 1)[-1].strip("/") if "bronze_set_id=" in location else ""
    if chosen not in sets:
        raise ValueError(f"Athena does not point to an approved Gold set for {month}")
    return chosen


def checked_month(s3, glue, bucket: str, month: str):
    source_id = source_id_for(*month_windows(month)[0])
    set_id = active_set(s3, glue, bucket, month, source_id)
    base = f"source_id={source_id}/month={month}/bronze_set_id={set_id}"
    gold = f"gold/hourly-entries/{base}"
    manifest = json.loads(read_bytes(s3, bucket, gold + "/manifest.json"))
    quality = json.loads(read_bytes(s3, bucket, f"quality/mta/hourly-entries/{base}/report.json"))
    body = read_bytes(s3, bucket, gold + "/metrics.json")
    if (manifest.get("status") != "passed" or quality.get("status") != "passed"
            or manifest.get("source_id") != source_id or manifest.get("month") != month
            or manifest.get("bronze_set_id") != set_id
            or quality.get("bronze_set_id") != set_id
            or hashlib.sha256(body).hexdigest() != manifest.get("metrics_sha256")):
        raise ValueError(f"Gold and quality do not approve {month}")
    metrics = json.loads(body)
    if (metrics.get("month") != month or metrics.get("bronze_set_id") != set_id
            or sum(Decimal(row["entry_estimate"]) for row in metrics["service_totals"])
            != sum(Decimal(row["entry_estimate"]) for row in metrics["complex_totals"])
            or sum(Decimal(row["entry_estimate"]) for row in metrics["service_totals"])
            != sum(Decimal(row["entry_estimate"]) for row in metrics["hour_of_day_profile"])):
        raise ValueError(f"Hourly Gold totals do not reconcile for {month}")
    return metrics, manifest, quality


def latest_hourly_breakdown(s3, bucket, manifest, quality):
    from urllib.parse import urlparse

    path = urlparse(manifest["complex_hour_path"])
    if path.scheme != "s3" or path.netloc != bucket:
        raise ValueError("Silver hourly path is outside the selected bucket")
    body = read_bytes(s3, bucket, path.path.lstrip("/"))
    if hashlib.sha256(body).hexdigest() != quality["complex_hour_sha256"]:
        raise ValueError("Latest hourly Silver differs from quality report")
    table = pq.read_table(BytesIO(body), columns=["service_id", "station_complex_id",
                                                  "local_date", "hour_of_day",
                                                  "entry_estimate"])
    if table.num_rows != quality["complex_hour_rows"]:
        raise ValueError("Latest hourly Silver row count differs")
    groups = defaultdict(lambda: defaultdict(lambda: [Decimal(0), 0]))
    day_profiles = defaultdict(lambda: {
        "weekday": defaultdict(lambda: [Decimal(0), 0]),
        "weekend": defaultdict(lambda: [Decimal(0), 0]),
    })
    for row in table.to_pylist():
        key = (row["service_id"], row["station_complex_id"])
        hour = row["hour_of_day"]
        day_type = "weekday" if row["local_date"].weekday() < 5 else "weekend"
        hour_group = day_profiles[key][day_type][hour]
        hour_group[0] += row["entry_estimate"]
        hour_group[1] += 1
        if day_type == "weekend":
            continue
        period = "morning" if 7 <= hour <= 9 else "evening" if 16 <= hour <= 19 else "other"
        group = groups[key][period]
        group[0] += row["entry_estimate"]
        group[1] += 1
    peaks = {key: {period: {"entries": float(value[0]), "hours": value[1]}
                   for period, value in periods.items()}
             for key, periods in groups.items()}
    return peaks, day_profiles


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bucket", required=True)
    parser.add_argument("--start-month", default="2025-01")
    parser.add_argument("--end-month", default="2026-10")
    parser.add_argument("--profile", default="transitiq")
    parser.add_argument("--region", default="us-east-1")
    args = parser.parse_args()
    session = boto3.Session(profile_name=args.profile, region_name=args.region)
    s3, glue = session.client("s3"), session.client("glue")
    names = {str(row["id"]): row["name"]
             for row in json.loads(STATIONS.read_text(encoding="utf-8"))["stations"]}
    months = list(months_between(args.start_month, args.end_month))
    if not months or months[0] > months[-1]:
        parser.error("Choose an ordered month range")
    station_months = defaultdict(list)
    latest = {}
    source_sets = {}
    for month in months:
        metrics, manifest, quality = checked_month(s3, glue, args.bucket, month)
        source_sets[month] = {"sourceId": metrics["source_id"],
                              "setId": metrics["bronze_set_id"],
                              "revisionUtc": metrics["source_rows_updated_at_utc"]}
        for row in metrics["complex_totals"]:
            key = (row["service_id"], row["station_complex_id"])
            station_months[key].append({"month": month,
                                        "entries": float(Decimal(row["entry_estimate"])),
                                        "observedHours": row["observed_hours"]})
        if month == months[-1]:
            profiles = defaultdict(list)
            for row in metrics["hour_of_day_profile"]:
                key = (row["service_id"], row["station_complex_id"])
                profiles[key].append({"hour": row["hour_of_day"],
                                      "entries": float(Decimal(row["entry_estimate"])),
                                      "observedHours": row["observed_hours"]})
            peaks, day_profiles = latest_hourly_breakdown(s3, args.bucket, manifest, quality)
            latest = {}
            for key in station_months:
                hourly = day_profiles[key]
                gold_hours = {row["hour"] for row in profiles[key]}
                split_hours = set(hourly["weekday"]) | set(hourly["weekend"])
                if gold_hours != split_hours:
                    raise ValueError(f"Day-type hour coverage differs from Gold for {key}")
                for row in profiles[key]:
                    hour = row["hour"]
                    split = [hourly[day_type][hour] for day_type in ("weekday", "weekend")]
                    if (sum((value[0] for value in split), Decimal(0)) != Decimal(str(row["entries"]))
                            or sum(value[1] for value in split) != row["observedHours"]):
                        raise ValueError(f"Day-type hours do not reconcile for {key}, hour {hour}")
                latest[key] = {
                    "profile": profiles[key],
                    "weekdayProfile": [{"hour": hour, "entries": float(value[0]),
                                        "observedHours": value[1]}
                                       for hour, value in sorted(hourly["weekday"].items())],
                    "weekendProfile": [{"hour": hour, "entries": float(value[0]),
                                        "observedHours": value[1]}
                                       for hour, value in sorted(hourly["weekend"].items())],
                    "weekdayPeriods": peaks.get(key, {}),
                }
        print(f"Checked {month}: {len(metrics['complex_totals'])} measured complexes")
    stations = [{"id": station, "service": service, "name": names.get(station, f"Complex {station}"),
                 "months": values, "latest": latest[key]}
                for key, values in sorted(station_months.items())
                for service, station in [key]]
    output = {"status": "approved", "measure": "estimated fare entries",
              "coverage": {"startMonth": months[0], "endMonth": months[-1]},
              "sourceSets": source_sets, "stations": stations}
    OUTPUT.write_text(json.dumps(output, ensure_ascii=False, separators=(",", ":")) + "\n",
                      encoding="utf-8")
    print(f"PASS: {len(stations)} measured complexes -> {OUTPUT}")


if __name__ == "__main__":
    main()
