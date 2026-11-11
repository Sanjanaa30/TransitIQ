# Databricks notebook source
"""Independently validate the saved four-day daily Silver Delta sample."""

import hashlib
import json
from datetime import date, datetime, timedelta, timezone

from pyspark.sql import functions as F


# The quality decision is for one exact Bronze run and Silver Delta version.
dbutils.widgets.text("ingest_date", "2026-11-11")
dbutils.widgets.text("run_id", "20261111T173442Z-8ba59e7c")
ingest_date = dbutils.widgets.get("ingest_date")
run_id = dbutils.widgets.get("run_id")

root = "abfss://transitiq@transitiqdl20263847.dfs.core.windows.net"
bronze_dir = (
    f"{root}/bronze/mta/daily-ridership/source_id=sayj-mze2/"
    f"ingest_date={ingest_date}/run_id={run_id}"
)
table_name = "dbw_transitiq_dev_3847.transitiq_dev.silver_daily_ridership_sample"
table_path = f"{root}/silver/tables/mta_daily_ridership_sample"
report_path = f"{root}/silver/quality/mta_daily_ridership_sample/run_id={run_id}/report.json"

# Recheck the original source manifest independently of the Silver build.
manifest = json.loads(dbutils.fs.head(f"{bronze_dir}/manifest.json", 65536))
if (
    manifest.get("source_id") != "sayj-mze2"
    or manifest.get("run_id") != run_id
    or manifest.get("requested_start_date") != "2020-10-23"
    or manifest.get("requested_end_date") != "2020-10-26"
    or manifest.get("row_count") != 16
    or manifest.get("missing_count_rows") != 2
):
    raise ValueError("Bronze manifest does not identify the checked daily sample")
if len(manifest.get("pages", [])) != 1:
    raise ValueError("Expected exactly one original response page")

page = manifest["pages"][0]
response_path = f"{bronze_dir}/response.json"
response = spark.read.format("binaryFile").load(response_path).first()
body = bytes(response["content"])
if len(body) != page["bytes"] or hashlib.sha256(body).hexdigest() != page["sha256"]:
    raise ValueError("Bronze response bytes do not match the manifest")

bronze = spark.read.option("multiLine", "true").json(response_path)
if bronze.count() != 16 or not {"date", "mode", "count"}.issubset(bronze.columns):
    raise ValueError("Bronze source fields or row count changed")

expected = bronze.select(
    F.to_date(F.substring("date", 1, 10)).alias("travel_date"),
    F.col("mode").alias("source_mode"),
    F.when(F.col("mode") == "Subway", "subway")
    .when(F.col("mode") == "SIR", "sir")
    .when(F.col("mode") == "LIRR", "lirr")
    .when(F.col("mode") == "MNR", "mnr")
    .alias("service_id"),
    F.col("count").cast("decimal(38,18)").alias("ridership_estimate"),
    F.when(F.col("count").isNull(), "missing").otherwise("published_estimate").alias("value_state"),
    F.lit("sayj-mze2").alias("source_id"),
    F.lit(run_id).alias("bronze_run_id"),
    F.to_timestamp(F.lit(manifest["source_rows_updated_at_utc"])).alias("source_rows_updated_at_utc"),
    F.to_timestamp(F.lit(manifest["retrieved_at_utc"])).alias("retrieved_at_utc"),
)

stored = spark.table(table_name)
detail = spark.sql(f"DESCRIBE DETAIL {table_name}").first().asDict()
if detail["format"] != "delta" or detail["location"].rstrip("/") != table_path:
    raise ValueError("Silver is not at the intended external Delta location")
types = dict(stored.dtypes)
for field, expected_type in {
    "travel_date": "date",
    "source_mode": "string",
    "service_id": "string",
    "ridership_estimate": "decimal(38,18)",
    "value_state": "string",
    "source_id": "string",
    "bronze_run_id": "string",
    "source_rows_updated_at_utc": "timestamp",
    "retrieved_at_utc": "timestamp",
}.items():
    if types.get(field) != expected_type:
        raise ValueError(f"Silver field {field} has type {types.get(field)}, expected {expected_type}")

invalid = stored.filter(
    F.col("travel_date").isNull()
    | F.col("service_id").isNull()
    | F.col("source_mode").isNull()
    | (F.col("ridership_estimate") < 0)
    | ((F.col("value_state") == "missing") & F.col("ridership_estimate").isNotNull())
    | ((F.col("value_state") == "published_estimate") & F.col("ridership_estimate").isNull())
    | (~F.col("value_state").isin("missing", "published_estimate"))
    | (F.col("source_id") != "sayj-mze2")
    | (F.col("bronze_run_id") != run_id)
    | F.col("source_rows_updated_at_utc").isNull()
    | F.col("retrieved_at_utc").isNull()
).count()
if invalid:
    raise ValueError(f"Silver has {invalid} invalid rows")

duplicates = (
    stored.groupBy("service_id", "travel_date")
    .count()
    .filter(F.col("count") > 1)
    .count()
)
if duplicates or stored.count() != 16:
    raise ValueError("Silver row count or unique service-date key failed")

keys = {(row["service_id"], row["travel_date"]) for row in stored.select("service_id", "travel_date").collect()}
expected_keys = {
    (service, date(2020, 10, 23) + timedelta(days=offset))
    for service in ("subway", "sir", "lirr", "mnr")
    for offset in range(4)
}
if keys != expected_keys:
    raise ValueError("Silver does not have all four dates for all four services")

columns = expected.columns
if (
    stored.select(*columns).exceptAll(expected).limit(1).count()
    or expected.exceptAll(stored.select(*columns)).limit(1).count()
):
    raise ValueError("Silver rows do not reconcile exactly to Bronze")

missing_dates = {
    (row["service_id"], row["travel_date"])
    for row in stored.filter(F.col("value_state") == "missing").select("service_id", "travel_date").collect()
}
if missing_dates != {("sir", date(2020, 10, 24)), ("sir", date(2020, 10, 25))}:
    raise ValueError("Missing count values were lost, filled or moved")

coverage = {
    row["source_mode"]: {
        "expected_days": row["expected_days"],
        "valid_days": row["valid_days"],
        "missing_days": row["missing_days"],
        "sum_of_valid_daily_estimates": str(row["sum_of_valid_daily_estimates"]),
    }
    for row in stored.groupBy("source_mode")
    .agg(
        F.count("*").alias("expected_days"),
        F.count("ridership_estimate").alias("valid_days"),
        F.sum(F.when(F.col("value_state") == "missing", 1).otherwise(0)).alias("missing_days"),
        F.sum("ridership_estimate").alias("sum_of_valid_daily_estimates"),
    )
    .collect()
}
if set(coverage) != {"Subway", "SIR", "LIRR", "MNR"}:
    raise ValueError("Silver service coverage is incomplete")
for mode, info in coverage.items():
    if info["expected_days"] != 4 or info["valid_days"] + info["missing_days"] != 4:
        raise ValueError(f"Silver day coverage is invalid for {mode}")
    if info["missing_days"] != (2 if mode == "SIR" else 0):
        raise ValueError(f"Silver missing-day count is invalid for {mode}")

version = spark.sql(f"DESCRIBE HISTORY {table_name}").select("version").first()[0]
now = datetime.now(timezone.utc)
# Save passed checks, missing-value coverage, and the approved Delta version.
report = {
    "status": "passed",
    "source_id": "sayj-mze2",
    "bronze_run_id": run_id,
    "bronze_response_sha256": page["sha256"],
    "silver_table": table_name,
    "silver_location": table_path,
    "silver_delta_version": version,
    "row_count": 16,
    "period": "2020-10-23 through 2020-10-26; four-day sample",
    "coverage_by_service": coverage,
    "missing_service_dates": ["SIR:2020-10-24", "SIR:2020-10-25"],
    "source_rows_updated_at_utc": manifest["source_rows_updated_at_utc"],
    "retrieved_at_utc": manifest["retrieved_at_utc"],
    "evaluated_at_utc": now.isoformat(),
    "checks": [
        "Bronze manifest and response checksum",
        "Silver schema and valid value states",
        "Unique and complete service-date keys",
        "Exact Bronze-to-Silver row reconciliation",
        "Two SIR blanks preserved as missing",
    ],
    "measure_note": "Daily published estimates. Missing is not zero. Subway grouping includes SIR.",
}

report_dir = report_path.rsplit("/", 1)[0]
dbutils.fs.mkdirs(report_dir)
existing_files = {item.name for item in dbutils.fs.ls(report_dir)}
if "report.json" in existing_files:
    old = json.loads(dbutils.fs.head(report_path, 65536))
    if (
        old.get("status") != "passed"
        or old.get("bronze_run_id") != run_id
        or old.get("silver_delta_version") != version
        or old.get("coverage_by_service") != coverage
    ):
        raise ValueError("Existing quality report does not match the current Silver table")
    print(f"PASS: existing daily quality report matches Delta version {version}")
else:
    if not dbutils.fs.put(report_path, json.dumps(report, indent=2) + "\n", overwrite=False):
        raise RuntimeError("Databricks did not confirm writing the quality report")
    if json.loads(dbutils.fs.head(report_path, 65536)) != report:
        raise ValueError("Written quality report does not match the checked result")
    print(f"PASS: wrote daily quality report for Delta version {version}")

print(f"Report: {report_path}")
print("Rows: 16; valid estimates: 14; SIR missing: 2")
display(stored.groupBy("source_mode", "value_state").count().orderBy("source_mode", "value_state"))
