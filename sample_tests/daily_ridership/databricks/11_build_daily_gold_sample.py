# Databricks notebook source
"""Build a guarded four-day Gold summary from approved daily Silver Delta."""

import json
from decimal import Decimal

from pyspark.sql import functions as F


# Start from the Silver version approved for this four-day run.
dbutils.widgets.text("run_id", "20261111T173442Z-8ba59e7c")
run_id = dbutils.widgets.get("run_id")

root = "abfss://transitiq@transitiqdl20263847.dfs.core.windows.net"
silver_table = "dbw_transitiq_dev_3847.transitiq_dev.silver_daily_ridership_sample"
gold_table = "dbw_transitiq_dev_3847.transitiq_dev.gold_daily_ridership_sample_summary"
gold_path = f"{root}/gold/tables/daily_ridership_sample_summary"
report_path = f"{root}/silver/quality/mta_daily_ridership_sample/run_id={run_id}/report.json"

report = json.loads(dbutils.fs.head(report_path, 65536))
if (
    report.get("status") != "passed"
    or report.get("source_id") != "sayj-mze2"
    or report.get("bronze_run_id") != run_id
    or report.get("silver_table") != silver_table
    or report.get("row_count") != 16
    or report.get("period") != "2020-10-23 through 2020-10-26; four-day sample"
    or report.get("missing_service_dates") != ["SIR:2020-10-24", "SIR:2020-10-25"]
):
    raise ValueError("Gold requires the approved daily Silver quality report")

approved_version = report["silver_delta_version"]
detail = spark.sql(f"DESCRIBE DETAIL {silver_table}").first().asDict()
if (
    detail["format"] != "delta"
    or detail["location"].rstrip("/") != report.get("silver_location", "").rstrip("/")
):
    raise ValueError("Silver is not at its approved Delta location")
current_version = spark.sql(f"DESCRIBE HISTORY {silver_table}").select("version").first()[0]
if current_version != approved_version:
    raise ValueError("Silver changed after its quality report; rerun the quality check")

silver = spark.read.option("versionAsOf", approved_version).table(silver_table)
if silver.count() != 16:
    raise ValueError("Approved Silver version does not contain 16 rows")

# A missing SIR day keeps the complete-period average null.
summary = (
    silver.groupBy("service_id", "source_mode")
    .agg(
        F.min("travel_date").alias("first_date"),
        F.max("travel_date").alias("last_date"),
        F.count("*").alias("expected_days"),
        F.count("ridership_estimate").alias("valid_days"),
        F.sum(F.when(F.col("value_state") == "missing", 1).otherwise(0)).alias("missing_days"),
        F.sum("ridership_estimate").alias("sum_of_valid_daily_estimates"),
    )
    .withColumn(
        "average_of_available_days",
        (F.col("sum_of_valid_daily_estimates") / F.col("valid_days")).cast("decimal(38,6)"),
    )
    .withColumn(
        "complete_period_average",
        F.when(F.col("missing_days") == 0, F.col("average_of_available_days"))
        .otherwise(F.lit(None).cast("decimal(38,6)")),
    )
    .withColumn(
        "coverage_state",
        F.when(F.col("missing_days") == 0, "complete_sample")
        .otherwise("partial_sample"),
    )
    .withColumn(
        "service_name",
        F.when(F.col("service_id") == "subway", "NYC Subway (published grouping includes SIR)")
        .when(F.col("service_id") == "sir", "Staten Island Railway")
        .when(F.col("service_id") == "lirr", "Long Island Rail Road")
        .when(F.col("service_id") == "mnr", "Metro-North Railroad"),
    )
    .withColumn("unit", F.lit("estimated rides per observed day"))
    .withColumn("source_id", F.lit("sayj-mze2"))
    .withColumn("source_url", F.lit("https://data.ny.gov/resource/sayj-mze2.json"))
    .withColumn("source_rows_updated_at_utc", F.lit(report["source_rows_updated_at_utc"]))
    .withColumn("retrieved_at_utc", F.lit(report["retrieved_at_utc"]))
    .withColumn("bronze_run_id", F.lit(run_id))
    .withColumn("silver_delta_version", F.lit(approved_version))
    .withColumn("quality_report_path", F.lit(report_path))
)

rows = summary.collect()
if len(rows) != 4 or {row["source_mode"] for row in rows} != {"Subway", "SIR", "LIRR", "MNR"}:
    raise ValueError("Gold does not cover the four intended services")
for row in rows:
    mode = row["source_mode"]
    approved = report["coverage_by_service"].get(mode)
    if not approved:
        raise ValueError(f"No approved quality coverage for {mode}")
    if (
        row["first_date"].isoformat() != "2020-10-23"
        or row["last_date"].isoformat() != "2020-10-26"
        or row["expected_days"] != 4
        or row["valid_days"] != approved["valid_days"]
        or row["missing_days"] != approved["missing_days"]
        or row["service_name"] is None
        or Decimal(str(row["sum_of_valid_daily_estimates"]))
        != Decimal(approved["sum_of_valid_daily_estimates"])
    ):
        raise ValueError(f"Gold disagrees with approved Silver coverage for {mode}")
    if (mode == "SIR") != (row["complete_period_average"] is None):
        raise ValueError(f"Complete-period average availability is wrong for {mode}")

if spark.catalog.tableExists(gold_table):
    existing = spark.table(gold_table)
    columns = summary.columns
    if (
        existing.select(*columns).exceptAll(summary).limit(1).count()
        or summary.exceptAll(existing.select(*columns)).limit(1).count()
    ):
        raise ValueError("Existing Gold sample differs; do not overwrite it")
    print("Gold daily sample already exists with identical rows")
else:
    summary.write.format("delta").option("path", gold_path).saveAsTable(gold_table)
    print("Created Gold daily Delta sample table")

saved = spark.table(gold_table)
saved_detail = spark.sql(f"DESCRIBE DETAIL {gold_table}").first().asDict()
if saved_detail["format"] != "delta" or saved_detail["location"].rstrip("/") != gold_path:
    raise ValueError("Gold is not at its intended ADLS Delta location")
if saved.count() != 4:
    raise ValueError("Gold does not contain four service summaries")
if spark.sql(f"DESCRIBE HISTORY {silver_table}").select("version").first()[0] != approved_version:
    raise ValueError("Silver changed during Gold creation")

print(f"Gold table: {gold_table}")
print(f"ADLS location: {gold_path}")
print("Coverage: October 23–26, 2020 only; SIR has two missing days")
display(
    saved.select(
        "source_mode", "expected_days", "valid_days", "missing_days",
        "sum_of_valid_daily_estimates", "average_of_available_days",
        "complete_period_average", "coverage_state",
    ).orderBy("source_mode")
)
