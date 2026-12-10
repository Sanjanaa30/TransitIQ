"""Check each observed local hour for one Subway complex before forecasting.

Only approved Silver month files are read. No Athena query or S3 write runs.
"""

import argparse
from calendar import monthrange
from collections import Counter
from datetime import date, datetime, timedelta
from decimal import Decimal
import hashlib
from io import BytesIO
import os

import boto3
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from src.transitiq.ml.inspect_hourly_coverage import approved_month, months_between
from src.transitiq.s3_store import read_bytes, split_s3_uri


def second_sunday_in_march(year: int) -> date:
    """New York's spring clock change occurs on this date in our data years."""
    first = date(year, 3, 1)
    return first + timedelta(days=(6 - first.weekday()) % 7 + 7)


def checked_station_rows(s3, glue, bucket: str, month: str, station: str):
    """Return this complex's exact rows after Silver, quality, and Gold checks."""
    metrics, set_id, quality, location = approved_month(s3, glue, bucket, month)
    silver_bucket, silver_key = split_s3_uri(location + "records.parquet")
    if silver_bucket != bucket:
        raise ValueError(f"Silver file is outside the selected bucket: {month}")
    body = read_bytes(s3, bucket, silver_key)
    if hashlib.sha256(body).hexdigest() != quality["complex_hour_sha256"]:
        raise ValueError(f"Silver file does not match approved quality report: {month}")

    columns = ["service_id", "station_complex_id", "local_hour",
               "local_date", "hour_of_day", "entry_estimate"]
    table = pq.read_table(BytesIO(body), columns=columns)
    if table.num_rows != quality["complex_hour_rows"]:
        raise ValueError(f"Silver row count differs from quality report: {month}")
    selected = table.filter(pc.and_(
        pc.equal(table["service_id"], pa.scalar("subway")),
        pc.equal(table["station_complex_id"], pa.scalar(station)),
    )).to_pylist()
    gold = [row for row in metrics["complex_totals"]
            if row["service_id"] == "subway" and row["station_complex_id"] == station]
    total = sum((row["entry_estimate"] for row in selected), Decimal(0))
    if (len(gold) != 1 or len(selected) != int(gold[0]["observed_hours"])
            or total != Decimal(gold[0]["entry_estimate"])):
        raise ValueError(f"Station rows do not match checked Gold summary: {month}")
    return selected, set_id


def inspect_month(s3, glue, bucket: str, month: str, station: str):
    selected, set_id = checked_station_rows(s3, glue, bucket, month, station)
    total = sum((row["entry_estimate"] for row in selected), Decimal(0))

    day_hours = Counter()
    labels = set()
    for row in selected:
        stamp = datetime.fromisoformat(row["local_hour"])
        if (stamp.date() != row["local_date"] or stamp.hour != row["hour_of_day"]
                or stamp.minute != 0 or stamp.second != 0
                or row["entry_estimate"] is None or row["entry_estimate"] < 0
                or row["local_hour"] in labels):
            raise ValueError(f"Invalid or repeated station-hour row in {month}: {row}")
        labels.add(row["local_hour"])
        day_hours[row["local_date"]] += 1

    year, number = map(int, month.split("-"))
    issues = []
    for day_number in range(1, monthrange(year, number)[1] + 1):
        day = date(year, number, day_number)
        observed = day_hours[day]
        if observed != 24:
            note = "spring clock change" if day == second_sunday_in_march(year) else "coverage gap"
            issues.append((day, observed, note))
    print(f"{month}: {len(selected):,} station-hours; {total:,.0f} estimated entries; "
          f"active set {set_id}")
    for day, observed, note in issues:
        print(f"  {day}: {observed} observed local-hour labels ({note})")
    return len(selected), len(issues)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--station", required=True, help="Subway station-complex ID")
    parser.add_argument("--start-month", required=True)
    parser.add_argument("--end-month", required=True)
    parser.add_argument("--bucket", default=os.getenv("TRANSITIQ_S3_BUCKET"))
    parser.add_argument("--profile", default=os.getenv("AWS_PROFILE", "transitiq"))
    parser.add_argument("--region", default=os.getenv("AWS_REGION", "us-east-1"))
    args = parser.parse_args()
    if not args.bucket or not args.station.isdecimal():
        parser.error("Provide the bucket and a numeric station-complex ID")
    months = list(months_between(args.start_month, args.end_month))
    if date.fromisoformat(months[-1] + "-01") >= date.today().replace(day=1):
        parser.error("Inspect only completed past months")

    session = boto3.Session(profile_name=args.profile, region_name=args.region)
    s3, glue = session.client("s3"), session.client("glue")
    hours = deviations = 0
    for month in months:
        count, issue_count = inspect_month(s3, glue, args.bucket, month, args.station)
        hours += count
        deviations += issue_count
    print(f"PASS: complex {args.station}; {hours:,} observed local-hour rows "
          f"across {len(months)} approved months; {deviations} days differ from 24 labels")
    print("Spring clock changes may explain 23-hour days. A repeated autumn "
          "1 a.m. cannot be distinguished by a local timestamp alone.")


if __name__ == "__main__":
    main()
