"""Export checked Subway/SIR fare-entry summaries and the limited LIRR fare example.

Run from the repository root. AWS reads only; the website export is local.
"""

import argparse
from decimal import Decimal
import hashlib
import json
from pathlib import Path

import boto3

from src.transitiq.processing.railroad_fare_quotes import FARE_RUN, STATION_RUN
from src.transitiq.s3_store import read_bytes
from web.scripts.export_ridership_hourly import checked_month, months_between


OUTPUT = Path("web/public/data/fares.json")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bucket", required=True)
    parser.add_argument("--profile", default="transitiq")
    parser.add_argument("--region", default="us-east-1")
    parser.add_argument("--start-month", default="2025-01")
    parser.add_argument("--end-month", default="2026-10")
    args = parser.parse_args()
    session = boto3.Session(profile_name=args.profile, region_name=args.region)
    s3, glue = session.client("s3"), session.client("glue")
    months = []
    for month in months_between(args.start_month, args.end_month):
        metrics, manifest, _ = checked_month(s3, glue, args.bucket, month)
        for service in ("subway", "sir"):
            total = next((Decimal(row["entry_estimate"]) for row in metrics["service_totals"]
                          if row["service_id"] == service), None)
            payment = [row for row in metrics["payment_mix"] if row["service_id"] == service]
            categories = [row for row in metrics["fare_categories"] if row["service_id"] == service]
            if total is None or not payment or not categories:
                raise ValueError(f"Missing fare groups for {service} {month}")
            if (sum((Decimal(row["entry_estimate"]) for row in payment), Decimal(0)) != total
                    or sum((Decimal(row["entry_estimate"]) for row in categories), Decimal(0)) != total):
                raise ValueError(f"Fare summaries do not reconcile for {service} {month}")
            months.append({
                "month": month, "service": service, "entryEstimate": float(total),
                "payment": [{"name": row["payment_method"], "entries": float(Decimal(row["entry_estimate"]))}
                            for row in payment],
                "categories": [{"name": row["fare_class_category"], "entries": float(Decimal(row["entry_estimate"]))}
                               for row in categories],
                "sourceId": metrics["source_id"], "sourceRevisionUtc": metrics["source_rows_updated_at_utc"],
                "bronzeSetId": manifest["bronze_set_id"],
            })
        print(f"Checked fare groups: {month}")

    prefix = (f"gold/fares/lirr-table-example/fare_version={FARE_RUN}-r2/"
              f"station_version={STATION_RUN}")
    manifest = json.loads(read_bytes(s3, args.bucket, f"{prefix}/manifest.json"))
    body = read_bytes(s3, args.bucket, f"{prefix}/example.json")
    if (manifest.get("status") != "passed" or manifest.get("scope") != "one_lirr_adult_one_way_example"
            or hashlib.sha256(body).hexdigest() != manifest.get("data_sha256")):
        raise ValueError("LIRR example is not approved or its hash differs")
    example = json.loads(body)
    if (example.get("status") != "passed" or example.get("origin", {}).get("station_code") != "NYK"
            or example.get("destination", {}).get("station_code") != "BTA"
            or example.get("prices_usd") != {"peak": "18.25", "off_peak": "13.50"}
            or example.get("effective_date_printed_in_pdf") != "2026-01-04"
            or example.get("source_url") != "https://www.mta.info/document/194866"
            or manifest.get("fare_bronze_run_id") != FARE_RUN
            or manifest.get("station_reference_run_id") != STATION_RUN):
        raise ValueError("LIRR example differs from the reviewed pair and products")
    result = {"status": "approved", "measure": "estimated fare entries", "startMonth": args.start_month,
              "endMonth": args.end_month, "monthly": months, "lirrExample": example}
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(result, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"PASS: {len(months)} service-month summaries and checked LIRR example -> {OUTPUT}")


if __name__ == "__main__":
    main()
