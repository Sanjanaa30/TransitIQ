# Databricks notebook source
"""Export one small, checked Gold sample as versioned JSON in ADLS.

This is a Phase 12 data contract, not a website deployment or full-year result.
The manifest is written last so an incomplete export is never approved.
"""

import hashlib
import json
from datetime import datetime, timezone
from decimal import Decimal


# Export only the checked Gold result for this fixed sample run.
dbutils.widgets.text("run_id", "20261101T162309Z-410100b3")
run_id = dbutils.widgets.get("run_id")

root = "abfss://transitiq@transitiqdl20263847.dfs.core.windows.net"
silver_table = "dbw_transitiq_dev_3847.transitiq_dev.silver_monthly_ridership"
gold_table = "dbw_transitiq_dev_3847.transitiq_dev.gold_monthly_ridership_sample_summary"
report_path = (
    f"{root}/silver/quality/mta_monthly_ridership/"
    f"run_id={run_id}/report.json"
)
export_dir = f"{root}/gold/exports/monthly_ridership_sample/run_id={run_id}"
metrics_path = f"{export_dir}/metrics.json"
manifest_path = f"{export_dir}/manifest.json"

report = json.loads(dbutils.fs.head(report_path, 65536))
if (
    report.get("status") != "passed"
    or report.get("source_id") != "xfre-bxip"
    or report.get("bronze_run_id") != run_id
    or report.get("silver_table") != silver_table
    or report.get("row_count") != 20
):
    raise ValueError("The approved Silver quality report is missing or invalid")

silver_version = spark.sql(f"DESCRIBE HISTORY {silver_table}").select("version").first()[0]
if silver_version != report.get("silver_delta_version"):
    raise ValueError("Silver changed after approval; rebuild Gold from a new quality report")

gold_detail = spark.sql(f"DESCRIBE DETAIL {gold_table}").first().asDict()
expected_gold_path = f"{root}/gold/tables/monthly_ridership_sample_summary"
if (
    gold_detail["format"] != "delta"
    or gold_detail["location"].rstrip("/") != expected_gold_path
):
    raise ValueError("Gold is not the intended external Delta table")

gold_version = spark.sql(f"DESCRIBE HISTORY {gold_table}").select("version").first()[0]
gold_rows = spark.read.option("versionAsOf", gold_version).table(gold_table).collect()
if len(gold_rows) != 4:
    raise ValueError("The Gold sample must contain exactly four services")

records = []
for row in gold_rows:
    item = row.asDict()
    agency = item["source_agency"]
    if agency not in report["coverage_by_service"]:
        raise ValueError(f"Gold service {agency} is absent from the quality report")
    if (
        item["observed_months"] != 5
        or item["first_month"].isoformat() != "2019-01-01"
        or item["last_month"].isoformat() != "2019-05-01"
        or item["full_year"] is not False
        or item["bronze_run_id"] != run_id
        or item["source_id"] != "xfre-bxip"
        or item["silver_delta_version"] != silver_version
        or item["quality_report_path"] != report_path
    ):
        raise ValueError(f"Gold coverage or lineage is invalid for {agency}")
    if Decimal(item["period_ridership_estimate"]) != Decimal(
        report["coverage_by_service"][agency]["total_estimate"]
    ):
        raise ValueError(f"Gold total differs from the approved Silver total for {agency}")
    records.append({
        "service_id": item["service_id"],
        "service_name": item["service_name"],
        "source_agency": agency,
        "observed_months": 5,
        "period_ridership_estimate": format(item["period_ridership_estimate"], "f"),
    })

if {item["source_agency"] for item in records} != {"LIRR", "MNR", "SIR", "Subway"}:
    raise ValueError("Gold does not cover exactly the four selected services")
records.sort(key=lambda item: item["service_id"])

# Add units, period, source dates, and caveats to the dashboard-ready JSON.
payload = {
    "schema_version": 1,
    "dataset_id": "monthly_ridership_sample_summary",
    "period": {"first_month": "2019-01", "last_month": "2019-05", "full_year": False},
    "measure": {
        "name": "Sum of published monthly ridership estimates",
        "unit": "estimated rides",
        "value_state": "aggregate_of_published_estimates",
        "caution": "Subway's published grouping includes SIR; do not add the separate SIR estimate to Subway.",
    },
    "source": {
        "name": "MTA Monthly Ridership / Traffic Data: Beginning January 2008",
        "url": "https://data.ny.gov/d/xfre-bxip",
        "source_rows_updated_at_utc": report["source_rows_updated_at_utc"],
        "retrieved_at_utc": report["retrieved_at_utc"],
    },
    "lineage": {
        "bronze_run_id": run_id,
        "silver_table": silver_table,
        "silver_delta_version": silver_version,
        "quality_report_path": report_path,
        "gold_table": gold_table,
        "gold_delta_version": gold_version,
    },
    "rows": records,
}
metrics_text = json.dumps(payload, indent=2, sort_keys=True) + "\n"
metrics_sha256 = hashlib.sha256(metrics_text.encode("utf-8")).hexdigest()

# Write deterministic metrics first. A repeat run accepts only identical bytes.
dbutils.fs.mkdirs(export_dir)
existing = {item.name for item in dbutils.fs.ls(export_dir)}
if "metrics.json" in existing:
    if dbutils.fs.head(metrics_path, 65536) != metrics_text:
        raise ValueError("Existing metrics.json differs; do not overwrite the export")
else:
    if not dbutils.fs.put(metrics_path, metrics_text, overwrite=False):
        raise RuntimeError("Databricks did not confirm writing metrics.json")
if dbutils.fs.head(metrics_path, 65536) != metrics_text:
    raise ValueError("Written metrics.json differs from checked Gold data")

manifest = {
    "status": "complete",
    "dataset_id": payload["dataset_id"],
    "bronze_run_id": run_id,
    "gold_table": gold_table,
    "gold_delta_version": gold_version,
    "metrics_file": "metrics.json",
    "metrics_sha256": metrics_sha256,
    "metric_rows": len(records),
    "published_at_utc": datetime.now(timezone.utc).isoformat(),
}
if "manifest.json" in existing:
    saved_manifest = json.loads(dbutils.fs.head(manifest_path, 65536))
    if any(
        saved_manifest.get(key) != manifest[key]
        for key in manifest if key != "published_at_utc"
    ):
        raise ValueError("Existing manifest does not approve these metrics")
    print("Existing complete export is identical")
else:
    if not dbutils.fs.put(
        manifest_path, json.dumps(manifest, indent=2, sort_keys=True) + "\n", overwrite=False
    ):
        raise RuntimeError("Databricks did not confirm writing manifest.json")
    print("Created complete Gold JSON export")

saved_manifest = json.loads(dbutils.fs.head(manifest_path, 65536))
if saved_manifest["metrics_sha256"] != metrics_sha256:
    raise ValueError("Saved manifest checksum does not match metrics.json")
if spark.sql(f"DESCRIBE HISTORY {gold_table}").select("version").first()[0] != gold_version:
    raise ValueError("Gold changed during export; do not publish this output")

print(f"Export: {export_dir}")
print(f"Rows: {len(records)}; January-May 2019 only; full_year=false")
print(f"SHA-256: {metrics_sha256}")
