"""Compare saved hourly and LIRR occupancy releases with publisher revisions.

This reads source metadata and approved S3 manifests. It never loads source rows
or changes S3, Athena, or the published outputs.
"""

import argparse
from datetime import date
from decimal import Decimal
import json
import os
import re
from urllib.parse import urlencode

from src.transitiq.ingestion.hourly_aggregates import fetch
from src.transitiq.operations.audit_core import keys_under, read_json
from src.transitiq.operations.refresh_ridership import revision
from src.transitiq.s3_store import s3_client


SOURCES = {
    "hourly-2019": ("hourly", "t69i-h2me"),
    "hourly-2020-2024": ("hourly", "wujg-7c2s"),
    "hourly-2025-onward": ("hourly", "5wq4-mkjj"),
    "lirr-trip": ("occupancy", "73th-g5ad"),
    "lirr-stop": ("occupancy", "hb2b-cimm"),
}


def approved_months(s3, bucket, family, source_id):
    """Return only Bronze manifests with a corresponding Gold approval."""
    if family == "hourly":
        prefix = f"bronze/mta/hourly-entries-aggregates/source_id={source_id}/"
        pattern = re.compile(r"month=(\d{4}-\d{2})/bronze_set_id=([^/]+)/manifest\.json$")
    else:
        prefix = f"bronze/mta/occupancy/lirr-{source_id_to_kind(source_id)}/source_id={source_id}/"
        pattern = re.compile(r"month=(\d{4}-\d{2})/run_id=([^/]+)/manifest\.json$")

    months = []
    for key in keys_under(s3, bucket, prefix, "/manifest.json"):
        match = pattern.search(key)
        if not match:
            continue  # Ignore window manifests and incomplete attempts.
        month, version = match.groups()
        if family == "hourly":
            gold_key = (f"gold/hourly-entries/source_id={source_id}/month={month}/"
                        f"bronze_set_id={version}/manifest.json")
        else:
            kind = source_id_to_kind(source_id)
            gold_key = f"gold/occupancy/lirr-{kind}/month={month}/version={version}/manifest.json"
        try:
            gold = read_json(s3, bucket, gold_key)
        except s3.exceptions.NoSuchKey:
            continue
        saved = read_json(s3, bucket, key)
        if (gold.get("status") != "passed" or saved.get("status") != "passed"
                or saved.get("source_id") != source_id or saved.get("month", saved.get("service_month")) != month):
            raise ValueError(f"Approval mismatch: {key}")
        months.append((month, saved["source_rows_updated_at_utc"], saved))
    if not months or len(months) != len({(month, saved["source_rows_updated_at_utc"])
                                      for month, _, saved in months}):
        raise ValueError(f"Missing or duplicate approved revisions for {source_id}")
    return sorted(months, key=lambda item: (item[0], item[1]))


def source_id_to_kind(source_id):
    return "trip" if source_id == "73th-g5ad" else "stop"


def hourly_total(source_id, month):
    """Ask the publisher for one month's current row count and entry total."""
    first = date.fromisoformat(month + "-01")
    end = date(first.year + (first.month == 12), first.month % 12 + 1, 1)
    where = (f"transit_timestamp >= '{first}T00:00:00' AND "
             f"transit_timestamp < '{end}T00:00:00' AND "
             "transit_mode in ('subway','staten_island_railway')")
    query = urlencode({"$select": "count(*) as source_rows,sum(ridership) as entry_estimate",
                       "$where": where})
    body, _ = fetch(f"https://data.ny.gov/resource/{source_id}.json?{query}")
    rows = json.loads(body)
    if len(rows) != 1:
        raise ValueError(f"Unexpected publisher total for {month}")
    return int(rows[0]["source_rows"]), Decimal(rows[0]["entry_estimate"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bucket", default=os.getenv("TRANSITIQ_S3_BUCKET"))
    parser.add_argument("--profile", default=os.getenv("AWS_PROFILE", "transitiq"))
    parser.add_argument("--region", default=os.getenv("AWS_REGION", "us-east-1"))
    args = parser.parse_args()
    if not args.bucket:
        parser.error("Provide --bucket or TRANSITIQ_S3_BUCKET")

    s3 = s3_client(args.profile, args.region)
    changed = []
    for name, (family, source_id) in SOURCES.items():
        months = approved_months(s3, args.bucket, family, source_id)
        current = revision(source_id)
        latest_saved = months[-1][1]
        covered_at_current = {month for month, saved_revision, _ in months
                              if saved_revision == current}
        saved_months = {month for month, _, _ in months}
        status = ("CHANGED" if current != latest_saved else
                  "MIXED" if covered_at_current != saved_months else "SAME")
        if status != "SAME":
            changed.append(name)
        print(f"{status}: {name}; {len(saved_months)} saved months "
              f"({months[0][0]} to {months[-1][0]}); "
              f"{len(covered_at_current)} of {len(saved_months)} months at current revision; "
              f"latest saved revision {latest_saved}; publisher {current}")
        if status == "CHANGED" and family == "hourly":
            month, _, saved = months[-1]
            old_total = int(saved["source_rows"]), Decimal(saved["entry_estimate"])
            new_total = hourly_total(source_id, month)
            print(f"  {month} aggregate totals: saved {old_total}; publisher {new_total}; "
                  f"{'SAME' if old_total == new_total else 'DIFFERENT'}")
            if old_total == new_total:
                print("  Equal totals do not prove every station or fare group is unchanged.")
    print(f"Releases needing revision review: {', '.join(changed) if changed else 'none'}")
    print("Read-only check; no S3 version or Athena table changed.")


if __name__ == "__main__":
    main()
