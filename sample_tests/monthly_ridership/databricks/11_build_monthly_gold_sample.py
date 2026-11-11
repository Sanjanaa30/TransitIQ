# Databricks notebook source
"""Build one checked Gold Delta summary from the approved Silver sample.

This table covers January-May 2019 only. It is not a full-year or full-history
metric, and it keeps Subway and SIR as separate published source labels.
"""

import json
from decimal import Decimal

from pyspark.sql import functions as F


# Gold is tied to the one Bronze run approved by the quality report.
dbutils.widgets.text("run_id", "20261101T162309Z-410100b3")
run_id = dbutils.widgets.get("run_id")

root = "abfss://transitiq@transitiqdl20263847.dfs.core.windows.net"
silver_table = "dbw_transitiq_dev_3847.transitiq_dev.silver_monthly_ridership"
gold_table = "dbw_transitiq_dev_3847.transitiq_dev.gold_monthly_ridership_sample_summary"
gold_path = f"{root}/gold/tables/monthly_ridership_sample_summary"
report_path = (
    f"{root}/silver/quality/mta_monthly_ridership/"
    f"run_id={run_id}/report.json"
)

report = json.loads(dbutils.fs.head(report_path, 65536))
if (
    report.get("status") != "passed"
    or report.get("source_id") != "xfre-bxip"
    or report.get("bronze_run_id") != run_id
    or report.get("silver_table") != silver_table
    or report.get("row_count") != 20
    or report.get("period") != "2019-01 through 2019-05; incomplete year"
):
    raise ValueError("This Gold sample requires the approved 20-row Silver report")

approved_version = report["silver_delta_version"]
silver_detail = spark.sql(f"DESCRIBE DETAIL {silver_table}").first().asDict()
if (
    silver_detail["format"] != "delta"
    or silver_detail["location"].rstrip("/") != report.get("silver_location", "").rstrip("/")
):
    raise ValueError("Silver table is not at the approved Delta location")
current_version = spark.sql(f"DESCRIBE HISTORY {silver_table}").select("version").first()[0]
if current_version != approved_version:
    raise ValueError("Silver has changed since its quality report; rerun the quality gate")

# Read the exact Delta version named in the report.
silver = spark.read.option("versionAsOf", approved_version).table(silver_table)
if silver.count() != 20:
    raise ValueError("Approved Silver version no longer has 20 rows")

# Aggregate the five observed months for each service; this is not a full year.
summary = (
    silver.groupBy("service_id", "source_agency")
    .agg(
        F.min("month_start").alias("first_month"),
        F.max("month_start").alias("last_month"),
        F.countDistinct("month_start").alias("observed_months"),
        F.sum("ridership_estimate").alias("period_ridership_estimate"),
    )
    .withColumn(
        "service_name",
        F.when(F.col("service_id") == "subway", "NYC Subway (published grouping includes SIR)")
        .when(F.col("service_id") == "sir", "Staten Island Railway")
        .when(F.col("service_id") == "lirr", "Long Island Rail Road")
        .when(F.col("service_id") == "mnr", "Metro-North Railroad"),
    )
    .withColumn("metric_name", F.lit("Sum of published monthly ridership estimates"))
    .withColumn("unit", F.lit("estimated rides"))
    .withColumn("value_state", F.lit("aggregate_of_published_estimates"))
    .withColumn("full_year", F.lit(False))
    .withColumn("source_id", F.lit("xfre-bxip"))
    .withColumn("source_url", F.lit("https://data.ny.gov/resource/xfre-bxip.json"))
    .withColumn("source_rows_updated_at_utc", F.lit(report["source_rows_updated_at_utc"]))
    .withColumn("retrieved_at_utc", F.lit(report["retrieved_at_utc"]))
    .withColumn("bronze_run_id", F.lit(run_id))
    .withColumn("silver_delta_version", F.lit(approved_version))
    .withColumn("quality_report_path", F.lit(report_path))
)

rows = summary.collect()
if len(rows) != 4 or {row["source_agency"] for row in rows} != {
    "Subway", "SIR", "LIRR", "MNR"
}:
    raise ValueError("Gold summary does not cover the four intended services")
for row in rows:
    if (
        row["observed_months"] != 5
        or row["first_month"].isoformat() != "2019-01-01"
        or row["last_month"].isoformat() != "2019-05-01"
        or row["service_name"] is None
    ):
        raise ValueError(f"Gold coverage is invalid for {row['source_agency']}")
    approved_total = Decimal(report["coverage_by_service"][row["source_agency"]]["total_estimate"])
    if row["period_ridership_estimate"] != approved_total:
        raise ValueError(f"Gold total disagrees with Silver for {row['source_agency']}")

if spark.catalog.tableExists(gold_table):
    existing = spark.table(gold_table)
    columns = summary.columns
    if (
        existing.select(*columns).exceptAll(summary).limit(1).count()
        or summary.exceptAll(existing.select(*columns)).limit(1).count()
    ):
        raise ValueError("Existing Gold sample differs; do not overwrite it")
    print("Gold sample already exists with identical rows")
else:
    summary.write.format("delta").option("path", gold_path).saveAsTable(gold_table)
    print("Created Gold Delta sample table")

detail = spark.sql(f"DESCRIBE DETAIL {gold_table}").first().asDict()
if detail["format"] != "delta" or detail["location"].rstrip("/") != gold_path:
    raise ValueError("Gold is not stored at the intended ADLS Delta location")
if spark.table(gold_table).count() != 4:
    raise ValueError("Gold table does not have four service summaries")
if spark.sql(f"DESCRIBE HISTORY {silver_table}").select("version").first()[0] != approved_version:
    raise ValueError("Silver changed during Gold creation; do not publish this output")

print(f"Gold table: {gold_table}")
print(f"ADLS location: {gold_path}")
print("Coverage: January-May 2019 only; four separate service estimates")
display(
    spark.table(gold_table)
    .select("source_agency", "observed_months", "period_ridership_estimate", "full_year")
    .orderBy("source_agency")
)
