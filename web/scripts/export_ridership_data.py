"""Create the public Ridership page file from two approved, checked Gold versions.

This is read-only in AWS. It verifies the immutable Gold files and writes one
small local JSON file for the website. Run from the repository root.
"""

import argparse
from collections import Counter, defaultdict
from decimal import Decimal
import hashlib
import json
from pathlib import Path

from src.transitiq.s3_store import read_bytes, s3_client, split_s3_uri


SOURCE_TO_SERVICE = {"subway": "Subway", "sir": "SIR", "lirr": "LIRR", "mnr": "MNR"}
SERVICES = set(SOURCE_TO_SERVICE.values())
OUTPUT = Path("web/public/data/ridership.json")


def checked_decimal(value: str | None) -> float | None:
    if value is None:
        return None
    number = Decimal(value)
    if not number.is_finite() or number < 0:
        raise ValueError("Negative or nonfinite published estimate")
    return float(number)


def checked_file(s3, bucket: str, prefix: str, name: str, sha256: str) -> dict:
    body = read_bytes(s3, bucket, f"{prefix}/{name}")
    if hashlib.sha256(body).hexdigest() != sha256:
        raise ValueError(f"Gold file hash differs from manifest: {name}")
    return json.loads(body)


def load_monthly(s3, bucket: str, run_id: str) -> tuple[dict, list[dict]]:
    prefix = f"gold/monthly-ridership/version={run_id}"
    manifest = json.loads(read_bytes(s3, bucket, f"{prefix}/manifest.json"))
    if manifest.get("status") != "passed" or manifest.get("bronze_run_id") != run_id:
        raise ValueError("Monthly Gold version is not approved")
    if manifest.get("metrics_file") != "metrics.json":
        raise ValueError("Unexpected monthly Gold file")
    metrics = checked_file(s3, bucket, prefix, "metrics.json", manifest["metrics_sha256"])
    source = metrics["coverage"]
    rows = []
    seen = set()
    totals = defaultdict(Decimal)
    for row in metrics["monthly"]:
        source_service, month = row["service_id"], row["month"]
        service = SOURCE_TO_SERVICE.get(source_service)
        if service is None or (service, month) in seen:
            raise ValueError(f"Unexpected or duplicate monthly row: {source_service} {month}")
        seen.add((service, month))
        value = Decimal(row["ridership_estimate"])
        checked_decimal(str(value))
        totals[source_service] += value
        rows.append({"month": month, "service": service, "estimate": float(value)})
    months = sorted({row["month"] for row in rows})
    if (len(rows) != manifest["monthly_rows"] or len(months) != source["month_count"]
            or months[0] != source["start_month"] or months[-1] != source["end_month"]
            or any({service for service, month in seen if month == item} != SERVICES for item in months)):
        raise ValueError("Monthly rows do not cover every service and approved month")
    quality_bucket, quality_key = split_s3_uri(manifest["quality_path"])
    quality = json.loads(read_bytes(s3, quality_bucket, quality_key))
    if (quality.get("status") != "passed" or quality.get("row_count") != len(rows)
            or any(totals[service] != Decimal(quality["estimate_total_per_service"][service]) for service in SOURCE_TO_SERVICE)):
        raise ValueError("Monthly Gold and quality totals disagree")
    rows.sort(key=lambda row: (row["month"], row["service"]))
    return {
        "coverageStart": months[0], "coverageEnd": months[-1],
        "revisionUtc": metrics["source_rows_updated_at_utc"],
        "url": metrics["source_url"], "runId": run_id,
    }, rows


def load_daily(s3, bucket: str, run_id: str) -> tuple[dict, list[dict]]:
    prefix = f"gold/daily-ridership/version={run_id}"
    manifest = json.loads(read_bytes(s3, bucket, f"{prefix}/manifest.json"))
    if manifest.get("status") != "passed" or manifest.get("bronze_run_id") != run_id:
        raise ValueError("Daily Gold version is not approved")
    files = manifest["files"]
    if "summary.json" not in files:
        raise ValueError("Daily Gold summary is absent")
    summary = checked_file(s3, bucket, prefix, "summary.json", files["summary.json"])
    rows = []
    seen = set()
    for name in sorted(files):
        if name == "summary.json":
            continue
        if not name.startswith("daily_") or not name.endswith(".json"):
            raise ValueError(f"Unexpected daily Gold file: {name}")
        document = checked_file(s3, bucket, prefix, name, files[name])
        if str(document["year"]) != name.removeprefix("daily_").removesuffix(".json"):
            raise ValueError(f"Daily year mismatch: {name}")
        for row in document["rows"]:
            source_service, day = row["service_id"], row["date"]
            service = SOURCE_TO_SERVICE.get(source_service)
            if service is None or (service, day) in seen or not day.startswith(str(document["year"])):
                raise ValueError(f"Unexpected or duplicate daily row: {source_service} {day}")
            seen.add((service, day))
            value = checked_decimal(row["ridership_estimate"])
            if row["value_state"] != ("missing" if value is None else "published_estimate"):
                raise ValueError(f"Daily missing state disagrees: {service} {day}")
            rows.append({"date": day, "service": service, "estimate": value})
    dates = sorted({row["date"] for row in rows})
    if (len(rows) != manifest["daily_rows"] or dates[0] != summary["coverage"]["first_date"]
            or dates[-1] != summary["coverage"]["last_date"]
            or any({service for service, day in seen if day == item} != SERVICES for item in dates)):
        raise ValueError("Daily rows do not cover every service and approved date")
    quality_bucket, quality_key = split_s3_uri(manifest["quality_path"])
    quality = json.loads(read_bytes(s3, quality_bucket, quality_key))
    missing = Counter(row["service"].lower() for row in rows if row["estimate"] is None)
    if (quality.get("status") != "passed" or quality.get("row_count") != len(rows)
            or any(missing[service] != quality["by_service"][service]["missing_days"] for service in SOURCE_TO_SERVICE)):
        raise ValueError("Daily Gold and quality missing counts disagree")
    rows.sort(key=lambda row: (row["date"], row["service"]))
    return {
        "coverageStart": dates[0], "coverageEnd": dates[-1],
        "revisionUtc": summary["source_rows_updated_at_utc"],
        "url": summary["source_url"], "runId": run_id,
    }, rows


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bucket", required=True)
    parser.add_argument("--monthly-run-id", required=True)
    parser.add_argument("--daily-run-id", required=True)
    parser.add_argument("--profile", default="transitiq")
    parser.add_argument("--region", default="us-east-1")
    args = parser.parse_args()
    s3 = s3_client(args.profile, args.region)
    monthly_source, monthly = load_monthly(s3, args.bucket, args.monthly_run_id)
    daily_source, daily = load_daily(s3, args.bucket, args.daily_run_id)
    output = {"status": "approved", "monthlySource": monthly_source,
              "dailySource": daily_source, "monthly": monthly, "daily": daily}
    body = json.dumps(output, separators=(",", ":"), ensure_ascii=False) + "\n"
    OUTPUT.write_text(body, encoding="utf-8")
    print(f"PASS: {len(monthly)} monthly and {len(daily)} daily rows -> {OUTPUT}")


if __name__ == "__main__":
    main()
