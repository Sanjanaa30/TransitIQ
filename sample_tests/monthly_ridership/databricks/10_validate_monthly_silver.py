# Databricks notebook source
"""Validate the bounded monthly Silver Delta sample and record its approval.

Run this notebook only for the selected Bronze extraction. It is a first-source
quality gate, not a claim that all historical months or sources are loaded.
"""

import hashlib
import json
from datetime import datetime, timezone

from pyspark.sql import functions as F


# Select the Bronze run whose Silver table version will be checked.
dbutils.widgets.text("ingest_date", "2026-11-01")
dbutils.widgets.text("run_id", "20261101T162309Z-410100b3")
ingest_date = dbutils.widgets.get("ingest_date")
run_id = dbutils.widgets.get("run_id")

root = "abfss://transitiq@transitiqdl20263847.dfs.core.windows.net"
bronze_dir = (
    f"{root}/bronze/mta/monthly-ridership/source_id=xfre-bxip/"
    f"ingest_date={ingest_date}/run_id={run_id}"
)
table_name = "dbw_transitiq_dev_3847.transitiq_dev.silver_monthly_ridership"
table_path = f"{root}/silver/tables/mta_monthly_ridership"
report_path = (
    f"{root}/silver/quality/mta_monthly_ridership/"
    f"run_id={run_id}/report.json"
)

# Read the source manifest before trusting the Bronze response or Silver table.
manifest = json.loads(dbutils.fs.head(f"{bronze_dir}/manifest.json", 65536))
if manifest.get("source_id") != "xfre-bxip" or manifest.get("run_id") != run_id:
    raise ValueError("Bronze manifest identifies a different source or run")
if int(manifest.get("row_count", -1)) != 20:
    raise ValueError("This first quality gate expects the 20-row bounded sample")
if (manifest.get("requested_start_month") != "2019-01"
        or manifest.get("requested_end_month") != "2019-05"):
    raise ValueError("This first quality gate expects January-May 2019")
if len(manifest.get("pages", [])) != 1:
    raise ValueError("This first quality gate expects one Bronze response page")

bronze_file = spark.read.format("binaryFile").load(f"{bronze_dir}/response.json").first()
bronze_bytes = bytes(bronze_file["content"])
page = manifest["pages"][0]
if len(bronze_bytes) != int(page["bytes"]):
    raise ValueError("Bronze response size differs from the manifest")
if hashlib.sha256(bronze_bytes).hexdigest() != page["sha256"]:
    raise ValueError("Bronze response checksum differs from the manifest")

bronze = spark.read.option("multiLine", "true").json(f"{bronze_dir}/response.json")
if bronze.count() != 20 or not {"month", "agency", "ridership"}.issubset(bronze.columns):
    raise ValueError("Bronze row count or required columns are invalid")

expected = bronze.select(
    F.to_date(F.substring("month", 1, 10)).alias("month_start"),
    F.col("agency").alias("source_agency"),
    F.when(F.col("agency") == "Subway", "subway")
    .when(F.col("agency") == "SIR", "sir")
    .when(F.col("agency") == "LIRR", "lirr")
    .when(F.col("agency") == "MNR", "mnr")
    .alias("service_id"),
    F.col("ridership").cast("decimal(38,18)").alias("ridership_estimate"),
    F.lit("published_estimate").alias("value_state"),
    F.lit("xfre-bxip").alias("source_id"),
    F.lit(run_id).alias("bronze_run_id"),
    F.to_timestamp(F.lit(manifest["source_rows_updated_at_utc"])).alias(
        "source_rows_updated_at_utc"
    ),
    F.to_timestamp(F.lit(manifest["retrieved_at_utc"])).alias("retrieved_at_utc"),
)

stored = spark.table(table_name)
detail = spark.sql(f"DESCRIBE DETAIL {table_name}").first().asDict()
if detail["format"] != "delta" or detail["location"].rstrip("/") != table_path:
    raise ValueError("Silver is not the intended external Delta table")
if stored.count() != 20:
    raise ValueError("Silver row count differs from the approved sample")

invalid = stored.filter(
    F.col("month_start").isNull()
    | F.col("service_id").isNull()
    | F.col("ridership_estimate").isNull()
    | (F.col("ridership_estimate") < 0)
    | F.col("source_rows_updated_at_utc").isNull()
    | F.col("retrieved_at_utc").isNull()
    | (F.col("source_id") != "xfre-bxip")
    | (F.col("bronze_run_id") != run_id)
).count()
if invalid:
    raise ValueError(f"Silver has {invalid} invalid rows")

duplicates = (
    stored.groupBy("service_id", "month_start")
    .count()
    .filter(F.col("count") > 1)
    .count()
)
if duplicates:
    raise ValueError(f"Silver has {duplicates} duplicate service-month keys")

# Compare all values, including provenance timestamps. Select the same column
# order because Spark's EXCEPT ALL compares columns by position.
columns = expected.columns
if (
    stored.select(*columns).exceptAll(expected).limit(1).count()
    or expected.exceptAll(stored.select(*columns)).limit(1).count()
):
    raise ValueError("Silver rows do not reconcile exactly to Bronze")

coverage = {
    row["source_agency"]: {
        "months": row["months"],
        "total_estimate": str(row["total_estimate"]),
    }
    for row in stored.groupBy("source_agency")
    .agg(
        F.count("*").alias("months"),
        F.sum("ridership_estimate").alias("total_estimate"),
    )
    .collect()
}
if set(coverage) != {"Subway", "SIR", "LIRR", "MNR"}:
    raise ValueError("Silver service coverage is incomplete")
if any(value["months"] != 5 for value in coverage.values()):
    raise ValueError("Silver does not have five months for each service")
actual_months = {
    row["month_start"].isoformat()
    for row in stored.select("month_start").distinct().collect()
}
if actual_months != {f"2019-{month:02d}-01" for month in range(1, 6)}:
    raise ValueError("Silver does not contain exactly January-May 2019")

version = spark.sql(f"DESCRIBE HISTORY {table_name}").select("version").first()[0]
now = datetime.now(timezone.utc)
updated = datetime.fromisoformat(manifest["source_rows_updated_at_utc"])
warnings = []
if (now - updated).days > 45:
    warnings.append("Publisher row update is more than 45 days old; review freshness")

# Record the exact approved Delta version so Gold can detect later changes.
report = {
    "status": "passed",
    "source_id": "xfre-bxip",
    "bronze_run_id": run_id,
    "bronze_response_sha256": page["sha256"],
    "silver_table": table_name,
    "silver_location": table_path,
    "silver_delta_version": version,
    "row_count": 20,
    "period": "2019-01 through 2019-05; incomplete year",
    "coverage_by_service": coverage,
    "source_rows_updated_at_utc": manifest["source_rows_updated_at_utc"],
    "retrieved_at_utc": manifest["retrieved_at_utc"],
    "evaluated_at_utc": now.isoformat(),
    "checks": [
        "Bronze manifest and response integrity",
        "Silver schema, types and source identity",
        "Silver unique service-month keys",
        "Exact Bronze-to-Silver row reconciliation",
        "Five months for each of four services",
    ],
    "warnings": warnings,
    "measure_note": "Published estimates; Subway grouping includes SIR. Do not add SIR to Subway.",
}

# The report is immutable for this Bronze run. A repeat run checks the current
# table again, then accepts only a report for the same Delta version.
report_dir = report_path.rsplit("/", 1)[0]
dbutils.fs.mkdirs(report_dir)
existing_files = {item.name for item in dbutils.fs.ls(report_dir)}
old_report = (
    json.loads(dbutils.fs.head(report_path, 65536))
    if "report.json" in existing_files
    else None
)

if old_report is not None:
    if (
        old_report.get("status") != "passed"
        or old_report.get("bronze_run_id") != run_id
        or old_report.get("silver_delta_version") != version
        or old_report.get("coverage_by_service") != coverage
    ):
        raise ValueError("Existing quality report does not match the current Silver table")
    print(f"PASS: existing quality report still matches Delta version {version}")
else:
    if not dbutils.fs.put(report_path, json.dumps(report, indent=2) + "\n", overwrite=False):
        raise RuntimeError("Databricks did not confirm writing the quality report")
    saved_report = json.loads(dbutils.fs.head(report_path, 65536))
    if saved_report != report:
        raise ValueError("Written quality report does not match the checked result")
    print(f"PASS: wrote quality report for Delta version {version}")

print(f"Report: {report_path}")
print("Rows: 20; four services; January-May 2019 only")
