"""Find Subway complexes with enough approved station-hour history to test a forecast.

This reads active Glue partitions or sole approved S3 versions, then checks Gold.
It does not run Athena queries, download detailed hourly rows, or write to S3.
"""

import argparse
from calendar import monthrange
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
import hashlib
import json
import os
import re

import boto3

from src.transitiq.ingestion.hourly_aggregates import source_id_for
from src.transitiq.s3_store import read_bytes, split_s3_uri


PARTITION = re.compile(
    r"silver/mta/hourly-entries/complex-hour/source_id=([^/]+)/"
    r"month=(\d{4}-\d{2})/bronze_set_id=([^/]+)/"
)


def months_between(first: str, last: str):
    """Yield complete calendar months in order."""
    day = date.fromisoformat(first + "-01")
    end = date.fromisoformat(last + "-01")
    if day > end:
        raise ValueError("Start month must not be after end month")
    while day <= end:
        yield day.strftime("%Y-%m")
        day = date(day.year + (day.month == 12), day.month % 12 + 1, 1)


def approved_month(s3, glue, bucket: str, month: str):
    """Use the SQL version, or the sole saved version if SQL is not registered."""
    first = date.fromisoformat(month + "-01")
    expected_source = source_id_for(first, first + timedelta(days=1))
    try:
        partition = glue.get_partition(
            DatabaseName="transitiq_dev", TableName="hourly_complex_hour",
            PartitionValues=[month],
        )["Partition"]
        location = partition["StorageDescriptor"]["Location"].rstrip("/") + "/"
    except glue.exceptions.EntityNotFoundException:
        root = (f"gold/hourly-entries/source_id={expected_source}/"
                f"month={month}/bronze_set_id=")
        listed = s3.list_objects_v2(Bucket=bucket, Prefix=root, Delimiter="/")
        sets = listed.get("CommonPrefixes", [])
        if listed.get("IsTruncated") or len(sets) != 1:
            raise ValueError(f"{month}: no Glue partition and expected exactly one "
                             f"saved Gold version, found {len(sets)}")
        set_id = sets[0]["Prefix"].rstrip("/").rsplit("bronze_set_id=", 1)[-1]
        location = (f"s3://{bucket}/silver/mta/hourly-entries/complex-hour/"
                    f"source_id={expected_source}/month={month}/"
                    f"bronze_set_id={set_id}/")
        print(f"{month}: no Glue partition; checking sole saved S3 version {set_id}")
    location_bucket, prefix = split_s3_uri(location + "records.parquet")
    match = PARTITION.fullmatch(prefix.removesuffix("records.parquet"))
    if location_bucket != bucket or match is None or match.group(2) != month:
        raise ValueError(f"Unexpected active Silver partition for {month}: {location}")
    source_id, _, set_id = match.groups()
    if source_id != expected_source:
        raise ValueError(f"Unexpected MTA source release for {month}")

    scope = f"source_id={source_id}/month={month}/bronze_set_id={set_id}"
    gold_root = f"gold/hourly-entries/{scope}"
    manifest = json.loads(read_bytes(s3, bucket, gold_root + "/manifest.json"))
    quality_key = f"quality/mta/hourly-entries/{scope}/report.json"
    quality = json.loads(read_bytes(s3, bucket, quality_key))
    metrics_body = read_bytes(s3, bucket, gold_root + "/metrics.json")
    if (manifest.get("status") != "passed" or quality.get("status") != "passed"
            or manifest.get("month") != month or quality.get("month") != month
            or manifest.get("bronze_set_id") != set_id
            or quality.get("bronze_set_id") != set_id
            or manifest.get("complex_hour_path") != location + "records.parquet"
            or manifest.get("quality_path") != f"s3://{bucket}/{quality_key}"
            or hashlib.sha256(metrics_body).hexdigest() != manifest.get("metrics_sha256")):
        raise ValueError(f"Active partition, quality report, and Gold version differ: {month}")
    metrics = json.loads(metrics_body)
    if (metrics.get("source_id") != source_id or metrics.get("month") != month
            or metrics.get("bronze_set_id") != set_id):
        raise ValueError(f"Gold summary describes another source or month: {month}")
    return metrics, set_id, quality, location


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start-month", required=True, help="First training month, YYYY-MM")
    parser.add_argument("--end-month", required=True, help="Last training month, YYYY-MM")
    parser.add_argument("--bucket", default=os.getenv("TRANSITIQ_S3_BUCKET"))
    parser.add_argument("--profile", default=os.getenv("AWS_PROFILE", "transitiq"))
    parser.add_argument("--region", default=os.getenv("AWS_REGION", "us-east-1"))
    args = parser.parse_args()
    if not args.bucket:
        parser.error("Provide --bucket or TRANSITIQ_S3_BUCKET")
    months = list(months_between(args.start_month, args.end_month))
    if date.fromisoformat(months[-1] + "-01") >= date.today().replace(day=1):
        parser.error("Use completed past months for the coverage check")

    session = boto3.Session(profile_name=args.profile, region_name=args.region)
    s3, glue = session.client("s3"), session.client("glue")
    station_months = defaultdict(dict)
    for month in months:
        metrics, set_id, _, _ = approved_month(s3, glue, args.bucket, month)
        stations = [row for row in metrics["complex_totals"]
                    if row["service_id"] == "subway"]
        for row in stations:
            station = row["station_complex_id"]
            if month in station_months[station]:
                raise ValueError(f"Repeated Subway complex in {month}: {station}")
            station_months[station][month] = (
                int(row["observed_hours"]), Decimal(row["entry_estimate"]),
            )
        print(f"{month}: {len(stations)} Subway complexes; active set {set_id}")

    complete = []
    for station, observations in station_months.items():
        if len(observations) != len(months):
            continue
        ratios = []
        total_entries = Decimal(0)
        for month in months:
            hours, entries = observations[month]
            year, number = map(int, month.split("-"))
            nominal_hours = monthrange(year, number)[1] * 24
            ratios.append(hours / nominal_hours)
            total_entries += entries
        complete.append((min(ratios), sum(ratios) / len(ratios), total_entries, station))
    complete.sort(reverse=True)
    print(f"\n{len(complete)} Subway complexes appear in every selected month.")
    print("Top candidates by observed-hour coverage (nominal 24 hours/day):")
    for lowest, average, entries, station in complete[:10]:
        print(f"  complex {station}: lowest month {lowest:.1%}; "
              f"average {average:.1%}; period entries {entries:,.0f}")
    if complete:
        print(f"Suggested first complex ID: {complete[0][3]}")
    print("This is a monthly coverage screen. Check daily gaps and local-time hours "
          "before training; entries are estimates, not unique riders.")


if __name__ == "__main__":
    main()
