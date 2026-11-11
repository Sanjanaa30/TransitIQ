# Databricks notebook source
"""Export the guarded daily Gold sample as a complete JSON package in ADLS."""

import hashlib
import json
from datetime import datetime, timezone
from decimal import Decimal


# Export only the Gold table tied to this approved sample run.
dbutils.widgets.text("run_id", "20261111T173442Z-8ba59e7c")
run_id = dbutils.widgets.get("run_id")

root = "abfss://transitiq@transitiqdl20263847.dfs.core.windows.net"
silver_table = "dbw_transitiq_dev_3847.transitiq_dev.silver_daily_ridership_sample"
gold_table = "dbw_transitiq_dev_3847.transitiq_dev.gold_daily_ridership_sample_summary"
gold_path = f"{root}/gold/tables/daily_ridership_sample_summary"
report_path = f"{root}/silver/quality/mta_daily_ridership_sample/run_id={run_id}/report.json"
export_dir = f"{root}/gold/exports/daily_ridership_sample/run_id={run_id}"
metrics_path = f"{export_dir}/metrics.json"
manifest_path = f"{export_dir}/manifest.json"

report = json.loads(dbutils.fs.head(report_path, 65536))
if (
    report.get("status") != "passed"
    or report.get("source_id") != "sayj-mze2"
    or report.get("bronze_run_id") != run_id
    or report.get("silver_table") != silver_table
    or report.get("row_count") != 16
    or report.get("period") != "2020-10-23 through 2020-10-26; four-day sample"
):
    raise ValueError("The approved daily Silver report is missing or invalid")

silver_version = spark.sql(f"DESCRIBE HISTORY {silver_table}").select("version").first()[0]
if silver_version != report.get("silver_delta_version"):
    raise ValueError("Silver changed after approval; rerun the quality check")

detail = spark.sql(f"DESCRIBE DETAIL {gold_table}").first().asDict()
if detail["format"] != "delta" or detail["location"].rstrip("/") != gold_path:
    raise ValueError("Gold is not at the intended external Delta location")
gold_version = spark.sql(f"DESCRIBE HISTORY {gold_table}").select("version").first()[0]
gold_rows = spark.read.option("versionAsOf", gold_version).table(gold_table).collect()
if len(gold_rows) != 4:
    raise ValueError("Gold must contain exactly four service summaries")

records = []
for row in gold_rows:
    item = row.asDict()
    mode = item["source_mode"]
    approved = report["coverage_by_service"].get(mode)
    if approved is None:
        raise ValueError(f"Gold service {mode} is absent from the quality report")
    total = Decimal(str(item["sum_of_valid_daily_estimates"]))
    average = Decimal(str(item["average_of_available_days"]))
    if (
        item["first_date"].isoformat() != "2020-10-23"
        or item["last_date"].isoformat() != "2020-10-26"
        or item["expected_days"] != 4
        or item["valid_days"] != approved["valid_days"]
        or item["missing_days"] != approved["missing_days"]
        or item["valid_days"] + item["missing_days"] != 4
        or item["coverage_state"] != ("complete_sample" if item["missing_days"] == 0 else "partial_sample")
        or item["source_id"] != "sayj-mze2"
        or item["bronze_run_id"] != run_id
        or item["silver_delta_version"] != silver_version
        or item["quality_report_path"] != report_path
        or total != Decimal(approved["sum_of_valid_daily_estimates"])
        or abs(average - total / item["valid_days"]) > Decimal("0.000001")
    ):
        raise ValueError(f"Gold coverage, calculation or lineage is invalid for {mode}")
    complete_average = item["complete_period_average"]
    if (complete_average is None) != (item["missing_days"] > 0):
        raise ValueError(f"Complete-period average availability is wrong for {mode}")
    if complete_average is not None and Decimal(str(complete_average)) != average:
        raise ValueError(f"Complete-period average differs from available-day average for {mode}")
    records.append({
        "service_id": item["service_id"],
        "service_name": item["service_name"],
        "source_mode": mode,
        "expected_days": 4,
        "valid_days": item["valid_days"],
        "missing_days": item["missing_days"],
        "sum_of_valid_daily_estimates": format(total, "f"),
        "average_of_available_days": format(average, "f"),
        "complete_period_average": (
            format(complete_average, "f") if complete_average is not None else None
        ),
        "coverage_state": item["coverage_state"],
    })

if {item["source_mode"] for item in records} != {"Subway", "SIR", "LIRR", "MNR"}:
    raise ValueError("Gold does not cover exactly the four selected services")
records.sort(key=lambda item: item["service_id"])

# Give dashboard readers the source, units, dates, and missing-day context.
payload = {
    "schema_version": 1,
    "dataset_id": "daily_ridership_sample_summary",
    "period": {"first_date": "2020-10-23", "last_date": "2020-10-26", "expected_days": 4},
    "measures": {
        "sum_of_valid_daily_estimates": "Estimated rides on days with a published count; a partial-period sum if days are missing.",
        "average_of_available_days": "Estimated rides per day with a published count; valid_days is the denominator.",
        "complete_period_average": "Estimated rides per day only when all four dates have a published count; otherwise null.",
        "value_state": "aggregate_of_published_estimates",
        "caution": "Missing is not zero. Subway's published grouping includes SIR; do not add SIR to Subway.",
    },
    "source": {
        "name": "MTA Daily Ridership and Traffic: Beginning 2020",
        "url": "https://data.ny.gov/d/sayj-mze2",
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

# Write metrics first; a complete manifest is the publication signal.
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
    print("Existing complete daily export is identical")
else:
    if not dbutils.fs.put(
        manifest_path, json.dumps(manifest, indent=2, sort_keys=True) + "\n", overwrite=False
    ):
        raise RuntimeError("Databricks did not confirm writing manifest.json")
    print("Created complete daily Gold JSON export")

saved_manifest = json.loads(dbutils.fs.head(manifest_path, 65536))
if saved_manifest["metrics_sha256"] != metrics_sha256:
    raise ValueError("Saved manifest checksum does not match metrics.json")
if spark.sql(f"DESCRIBE HISTORY {gold_table}").select("version").first()[0] != gold_version:
    raise ValueError("Gold changed during export; do not use this output")

print(f"Export: {export_dir}")
print("Rows: 4; October 23–26, 2020; SIR complete-period average is null")
print(f"SHA-256: {metrics_sha256}")
