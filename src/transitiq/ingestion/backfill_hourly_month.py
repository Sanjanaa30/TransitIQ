"""Finish one hourly month from checked 1–3 day source summaries.

Previously approved windows are reused. An incomplete window has no manifest
and is never counted. The completed month gets one manifest written last.
"""

import argparse
from datetime import date, datetime, timedelta
from decimal import Decimal
import hashlib
import json
import os
from urllib.parse import urlencode

from botocore.exceptions import ClientError

from src.transitiq.ingestion.hourly_aggregates import (
    MODES, SUMMARIES, check_summary, collect, fetch, publish, revision, source_id_for,
)
from src.transitiq.s3_store import put_immutable, read_bytes, s3_client


def month_windows(month: str) -> list[tuple[date, date]]:
    """Cover the month exactly once with windows of at most three days."""
    first = date.fromisoformat(month + "-01")
    if first.year < 2019 or first >= date.today():
        raise ValueError("Choose a past month from 2019 onward")
    end = date(first.year + (first.month == 12), first.month % 12 + 1, 1)
    windows = []
    day = first
    while day < end:
        next_day = min(day + timedelta(days=3), end)
        windows.append((day, next_day))
        day = next_day
    return windows


def window_root(source_id: str, first: date, end: date) -> str:
    return (f"bronze/mta/hourly-entries-aggregates/source_id={source_id}/"
            f"start_date={first}/end_exclusive={end}")


def latest_source_day(source_id: str, first: date, end: date) -> date | None:
    """Check the last published hour in this month before copying windows."""
    query = urlencode({
        "$select": "max(transit_timestamp) as latest",
        "$where": (f"transit_timestamp >= '{first}T00:00:00' "
                   f"AND transit_timestamp < '{end}T00:00:00' "
                   "AND transit_mode in ('subway','staten_island_railway')"),
    })
    body, _ = fetch(f"https://data.ny.gov/resource/{source_id}.json?{query}")
    rows = json.loads(body)
    if not isinstance(rows, list) or len(rows) != 1:
        raise ValueError("Could not determine the latest source hour")
    latest = rows[0].get("latest")
    return datetime.fromisoformat(latest).date() if latest else None


def saved_window(client, bucket: str, source_id: str, first: date,
                 end: date, expected_revision: str) -> dict | None:
    """Find at most one completed run and recheck its saved bytes and totals."""
    prefix = window_root(source_id, first, end) + "/run_id="
    listed = client.list_objects_v2(Bucket=bucket, Prefix=prefix, Delimiter="/")
    if listed.get("IsTruncated"):
        raise ValueError(f"Too many saved attempts for {first}; inspect S3")
    approved = []
    for item in listed.get("CommonPrefixes", []):
        run_prefix = item["Prefix"].rstrip("/")
        key = run_prefix + "/manifest.json"
        try:
            body = read_bytes(client, bucket, key)
        except ClientError as error:
            if error.response.get("Error", {}).get("Code") in {"NoSuchKey", "404"}:
                continue  # An interrupted upload has no completion manifest.
            raise
        manifest = json.loads(body)
        if (manifest.get("status") != "passed" or manifest.get("source_id") != source_id
                or manifest.get("start_date") != first.isoformat()
                or manifest.get("end_exclusive") != end.isoformat()
                or manifest.get("run_id") != run_prefix.rsplit("run_id=", 1)[-1]
                or manifest.get("modes") != sorted(MODES)):
            raise ValueError(f"Saved window has mismatched scope or publisher revision: {key}")
        if manifest.get("source_rows_updated_at_utc") != expected_revision:
            continue  # Preserve an older revision; collect this window again.
        summaries = manifest.get("summaries", [])
        if len(summaries) != 2 or {s.get("file") for s in summaries} != {
                "complex_hour.json", "fare.json"}:
            raise ValueError(f"Saved window has incomplete summaries: {key}")
        expected = (int(manifest["source_rows"]), Decimal(manifest["entry_estimate"]))
        for summary in summaries:
            name = summary["file"].removesuffix(".json")
            saved = read_bytes(client, bucket, run_prefix + "/" + summary["file"])
            if len(saved) != summary.get("bytes") or hashlib.sha256(saved).hexdigest() != summary.get("sha256"):
                raise ValueError(f"Saved summary differs from its manifest: {summary['file']}")
            groups, rows, entries = check_summary(json.loads(saved), name, first, end)
            if (groups != summary.get("groups") or (rows, entries) != expected
                    or rows != summary.get("source_rows")
                    or entries != Decimal(summary.get("entry_estimate", "-1"))):
                raise ValueError(f"Saved summary does not reconcile: {summary['file']}")
            if name == "fare":
                negative_count = sum(Decimal(row["transfer_subset_estimate"]) < 0
                                     for row in json.loads(saved))
                if negative_count != summary.get("negative_transfer_groups", 0):
                    raise ValueError(f"Negative transfer count differs from manifest: {key}")
        total_info = manifest.get("independent_total", {})
        total_body = read_bytes(client, bucket, run_prefix + "/source_total.json")
        if (total_info.get("file") != "source_total.json"
                or len(total_body) != total_info.get("bytes")
                or hashlib.sha256(total_body).hexdigest() != total_info.get("sha256")):
            raise ValueError(f"Saved independent total differs from its manifest: {key}")
        total = json.loads(total_body)
        if (not isinstance(total, list) or len(total) != 1
                or (int(total[0]["source_rows"]), Decimal(total[0]["entry_estimate"])) != expected):
            raise ValueError(f"Saved independent total does not reconcile: {key}")
        approved.append({"start_date": first.isoformat(), "end_exclusive": end.isoformat(),
                         "manifest_path": f"s3://{bucket}/{key}",
                         "manifest_sha256": hashlib.sha256(body).hexdigest(),
                         "source_rows": expected[0], "entry_estimate": str(expected[1])})
    if len(approved) > 1:
        raise ValueError(f"More than one completed run for {first}; choose one deliberately")
    return approved[0] if approved else None


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--month", required=True, help="One calendar month, YYYY-MM")
    parser.add_argument("--bucket", default=os.getenv("TRANSITIQ_S3_BUCKET"))
    parser.add_argument("--profile", default=os.getenv("AWS_PROFILE", "transitiq"))
    parser.add_argument("--region", default=os.getenv("AWS_REGION", "us-east-1"))
    parser.add_argument("--upload", action="store_true", help="Save missing windows and month manifest")
    args = parser.parse_args()
    if not args.bucket:
        parser.error("Set TRANSITIQ_S3_BUCKET or pass --bucket")
    windows = month_windows(args.month)
    source_id = source_id_for(*windows[0])
    current_revision = revision(source_id)
    if args.upload:
        last_day = windows[-1][1] - timedelta(days=1)
        latest = latest_source_day(source_id, windows[0][0], windows[-1][1])
        if latest is None or latest < last_day:
            raise SystemExit(f"MTA source currently ends on {latest or 'no date'} "
                             f"within {args.month}; wait for {last_day} before "
                             "loading the complete month")
    client = s3_client(args.profile, args.region)
    completed = []
    for first, end in windows:
        item = saved_window(client, args.bucket, source_id, first, end, current_revision)
        if item:
            print(f"Already approved: {first} to {end}; {item['source_rows']:,} source rows")
        elif args.upload:
            files, manifest = collect(first, end)
            if manifest["source_rows_updated_at_utc"] != current_revision:
                raise ValueError("Publisher revision changed during the month; stop")
            print(f"Saved: {publish(client, args.bucket, first, end, files, manifest)}")
            item = saved_window(client, args.bucket, source_id, first, end, current_revision)
        else:
            print(f"To collect: {first} to {end}")
        if item:
            completed.append(item)
    if not args.upload:
        print(f"Preview only: {len(completed)} of {len(windows)} windows already approved")
        return
    if len(completed) != len(windows) or revision(source_id) != current_revision:
        raise ValueError("Month is incomplete or the publisher revision changed")
    source_rows = sum(item["source_rows"] for item in completed)
    entries = sum((Decimal(item["entry_estimate"]) for item in completed), Decimal(0))
    set_hash = hashlib.sha256(json.dumps(completed, sort_keys=True).encode()).hexdigest()[:16]
    month_manifest = {
        "status": "passed", "source_id": source_id, "month": args.month,
        "source_rows_updated_at_utc": current_revision,
        "window_count": len(completed), "source_rows": source_rows,
        "entry_estimate": str(entries), "windows": completed,
    }
    key = (f"bronze/mta/hourly-entries-aggregates/source_id={source_id}/"
           f"month={args.month}/bronze_set_id={set_hash}/manifest.json")
    put_immutable(client, args.bucket, key,
                  (json.dumps(month_manifest, indent=2, sort_keys=True) + "\n").encode(),
                  "application/json")
    print(f"PASS: {args.month}; {len(completed)} windows; {source_rows:,} source rows; "
          f"{entries:,} estimated entries")
    print(f"Month manifest: s3://{args.bucket}/{key}")


if __name__ == "__main__":
    main()
