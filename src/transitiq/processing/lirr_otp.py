"""Clean one approved LIRR OTP Bronze run and publish monthly results."""

import argparse
from collections import defaultdict
from datetime import date
from decimal import Decimal
import hashlib
from io import BytesIO
import json
import os

from src.transitiq.ingestion.lirr_otp import SOURCE_ID, checked_rows
from src.transitiq.s3_store import put_immutable, read_bytes, s3_client, split_s3_uri


def json_bytes(value: dict) -> bytes:
    return (json.dumps(value, indent=2, sort_keys=True) + "\n").encode()


def read_bronze(client, bucket: str, prefix: str) -> tuple[list[dict], dict]:
    """Verify the response bytes and source counts against the Bronze manifest."""
    manifest = json.loads(read_bytes(client, bucket, prefix + "/manifest.json"))
    run_id = prefix.rsplit("/", 1)[-1].removeprefix("run_id=")
    expected = (f"bronze/mta/reliability/lirr-otp/source_id={SOURCE_ID}/"
                f"period={manifest['requested_start_month']}_to_"
                f"{manifest['requested_end_month']}/run_id={run_id}")
    if (prefix != expected or manifest.get("status") != "passed"
            or manifest.get("source_id") != SOURCE_ID or manifest.get("run_id") != run_id
            or manifest.get("response_file") != "response.json"):
        raise ValueError("Bronze manifest does not approve this LIRR run")
    body = read_bytes(client, bucket, prefix + "/response.json")
    if (len(body) != manifest.get("response_bytes")
            or hashlib.sha256(body).hexdigest() != manifest.get("response_sha256")):
        raise ValueError("Bronze response differs from its manifest")
    raw = json.loads(body)
    observed = checked_rows(raw, manifest["requested_start_month"],
                            manifest["requested_end_month"])
    if any(manifest.get(key) != value for key, value in observed.items()):
        raise ValueError("Bronze source counts differ from its manifest")
    return raw, manifest


def clean_rows(raw: list[dict], manifest: dict) -> list[dict]:
    """Parse percentages; missing peak values remain null, never zero."""
    rows = []
    for item in raw:
        rows.append({
            "month_start": date.fromisoformat(item["month"][:10]),
            "branch_line": item["branch_line"],
            "published_otp_fraction": Decimal(item["otp"]),
            "am_peak_fraction": (Decimal(item["am_peak"])
                                 if item.get("am_peak") is not None else None),
            "pm_peak_fraction": (Decimal(item["pm_peak"])
                                 if item.get("pm_peak") is not None else None),
            "off_peak_fraction": Decimal(item["off_peak"]),
            "source_id": SOURCE_ID, "bronze_run_id": manifest["run_id"],
            "bronze_sha256": manifest["response_sha256"],
            "source_revision_utc": manifest["source_rows_updated_at_utc"],
            "retrieved_at_utc": manifest["retrieved_at_utc"],
        })
    rows.sort(key=lambda row: (row["month_start"], row["branch_line"]))
    return rows


def silver_parquet(rows: list[dict]) -> bytes:
    import pyarrow as pa
    import pyarrow.parquet as pq

    schema = pa.schema([
        ("month_start", pa.date32()), ("branch_line", pa.string()),
        ("published_otp_fraction", pa.decimal128(38, 18)),
        ("am_peak_fraction", pa.decimal128(38, 18)),
        ("pm_peak_fraction", pa.decimal128(38, 18)),
        ("off_peak_fraction", pa.decimal128(38, 18)),
        ("source_id", pa.string()), ("bronze_run_id", pa.string()),
        ("bronze_sha256", pa.string()), ("source_revision_utc", pa.string()),
        ("retrieved_at_utc", pa.string()),
    ])
    buffer = BytesIO()
    pq.write_table(pa.Table.from_pylist(rows, schema=schema), buffer, compression="snappy")
    return buffer.getvalue()


def gold_metrics(rows: list[dict], manifest: dict) -> dict:
    """Expose the publisher's system row and each branch by month."""
    monthly = []
    branch_months = defaultdict(set)
    for row in rows:
        month = row["month_start"].strftime("%Y-%m")
        branch_months[row["branch_line"]].add(month)
        monthly.append({
            "month": month, "branch_line": row["branch_line"],
            "published_otp_pct": format(row["published_otp_fraction"] * 100, ".1f"),
            "am_peak_pct": (format(row["am_peak_fraction"] * 100, ".1f")
                            if row["am_peak_fraction"] is not None else None),
            "pm_peak_pct": (format(row["pm_peak_fraction"] * 100, ".1f")
                            if row["pm_peak_fraction"] is not None else None),
            "off_peak_pct": format(row["off_peak_fraction"] * 100, ".1f"),
        })
    coverage = [{"branch_line": name, "observed_months": len(months),
                 "first_month": min(months), "last_month": max(months)}
                for name, months in sorted(branch_months.items())]
    system = [row for row in monthly if row["branch_line"] == "System Total"]
    if len(system) != manifest["observed_months"]:
        raise ValueError("Missing a published system result for one or more months")
    return {
        "source_id": SOURCE_ID, "source_url": manifest["source_url"],
        "bronze_run_id": manifest["run_id"],
        "source_rows_updated_at_utc": manifest["source_rows_updated_at_utc"],
        "retrieved_at_utc": manifest["retrieved_at_utc"],
        "coverage": {"first_month": manifest["first_observed_month"],
                     "last_month": manifest["last_observed_month"],
                     "observed_months": manifest["observed_months"]},
        "note": "Use the publisher's System Total for systemwide OTP. Branch and time-period percentages are separate; no trip-count denominator is published, so do not average them into annual or system rates.",
        "monthly_by_branch": monthly, "system_monthly": system,
        "branch_coverage": coverage,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bronze-run", required=True, help="S3 folder ending in run_id=...")
    parser.add_argument("--profile", default=os.getenv("AWS_PROFILE", "transitiq"))
    parser.add_argument("--region", default=os.getenv("AWS_REGION", "us-east-1"))
    parser.add_argument("--publish", action="store_true")
    args = parser.parse_args()
    bucket, prefix = split_s3_uri(args.bronze_run.rstrip("/"))
    if not prefix.rsplit("/", 1)[-1].startswith("run_id="):
        parser.error("--bronze-run must end with run_id=...")
    client = s3_client(args.profile, args.region)
    raw, manifest = read_bronze(client, bucket, prefix)
    rows = clean_rows(raw, manifest)
    parquet = silver_parquet(rows)
    gold = gold_metrics(rows, manifest)
    missing = sum(row["am_peak_fraction"] is None for row in rows) + sum(
        row["pm_peak_fraction"] is None for row in rows)
    if len(gold["monthly_by_branch"]) != len(rows) or missing != manifest["missing_peak_values"]:
        raise ValueError("Gold rows or peak missingness differ from approved Bronze")
    run_id = manifest["run_id"]
    silver_key = f"silver/mta/reliability/lirr-otp/version={run_id}/records.parquet"
    quality_key = f"quality/mta/reliability/lirr-otp/version={run_id}/report.json"
    gold_prefix = f"gold/reliability/lirr-otp/version={run_id}"
    report = {"status": "passed", "source_id": SOURCE_ID, "bronze_run_id": run_id,
              "bronze_sha256": manifest["response_sha256"],
              "silver_sha256": hashlib.sha256(parquet).hexdigest(),
              "row_count": len(rows), "system_months": len(gold["system_monthly"]),
              "missing_peak_values": missing, "coverage": gold["coverage"]}
    metrics_body = json_bytes(gold)
    gold_manifest = {
        "status": "passed", "source_id": SOURCE_ID, "bronze_run_id": run_id,
        "silver_path": f"s3://{bucket}/{silver_key}",
        "quality_path": f"s3://{bucket}/{quality_key}",
        "metrics_file": "metrics.json",
        "metrics_sha256": hashlib.sha256(metrics_body).hexdigest(),
        "monthly_rows": len(gold["monthly_by_branch"]),
        "system_rows": len(gold["system_monthly"]), "coverage": gold["coverage"],
    }
    print(f"PASS: {len(rows):,} cleaned LIRR OTP rows; "
          f"{len(gold['system_monthly'])} published system-month results")
    print(f"Missing AM/PM peak values preserved: {missing}")
    if not args.publish:
        print("Checked only. Add --publish to save Silver, quality, and Gold.")
        return
    put_immutable(client, bucket, silver_key, parquet, "application/octet-stream")
    put_immutable(client, bucket, quality_key, json_bytes(report), "application/json")
    put_immutable(client, bucket, f"{gold_prefix}/metrics.json", metrics_body, "application/json")
    put_immutable(client, bucket, f"{gold_prefix}/manifest.json", json_bytes(gold_manifest),
                  "application/json")
    print(f"PASS: complete version at s3://{bucket}/{gold_prefix}/manifest.json")


if __name__ == "__main__":
    main()
