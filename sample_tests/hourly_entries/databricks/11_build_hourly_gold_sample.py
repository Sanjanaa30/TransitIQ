# Databricks notebook source
"""Build a guarded Gold summary for three measured complexes on one day."""

import json
from decimal import Decimal

from pyspark.sql import functions as F


# Use the quality report to select one exact Silver Delta version.
dbutils.widgets.text("run_id", "20261111T181628Z-dd7e79dc")
run_id = dbutils.widgets.get("run_id")

root = "abfss://transitiq@transitiqdl20263847.dfs.core.windows.net"
silver_table = "dbw_transitiq_dev_3847.transitiq_dev.silver_hourly_entries_2025_sample"
gold_table = "dbw_transitiq_dev_3847.transitiq_dev.gold_hourly_entries_2025_sample_complex_summary"
gold_path = f"{root}/gold/tables/hourly_entries_2025_sample_complex_summary"
report_path = f"{root}/silver/quality/mta_hourly_entries_2025_sample/run_id={run_id}/report.json"

report = json.loads(dbutils.fs.head(report_path, 65536))
if (
    report.get("status") != "passed"
    or report.get("source_id") != "5wq4-mkjj"
    or report.get("bronze_run_id") != run_id
    or report.get("silver_table") != silver_table
    or report.get("row_count") != 616
    or report.get("pilot_date") != "2025-04-01"
):
    raise ValueError("Gold requires the approved hourly Silver report")

approved_version = report["silver_delta_version"]
detail = spark.sql(f"DESCRIBE DETAIL {silver_table}").first().asDict()
if (
    detail["format"] != "delta"
    or detail["location"].rstrip("/") != report.get("silver_location", "").rstrip("/")
):
    raise ValueError("Silver is not at the approved Delta location")
if spark.sql(f"DESCRIBE HISTORY {silver_table}").select("version").first()[0] != approved_version:
    raise ValueError("Silver changed since its quality report")

silver = spark.read.option("versionAsOf", approved_version).table(silver_table)
if silver.count() != 616:
    raise ValueError("Approved Silver version does not contain 616 rows")
methods = {row["payment_method"] for row in silver.select("payment_method").distinct().collect()}
if methods != {"metrocard", "omny"}:
    raise ValueError(f"Payment methods differ from the checked pilot: {methods}")

# A row is a fare-category record, not one rider. Keep transfer estimates
# separate because the source defines them as included within ridership.
summary = (
    silver.groupBy("service_id", "source_mode", "station_complex_id", "station_complex_name")
    .agg(
        F.count("*").alias("source_rows"),
        F.countDistinct("local_hour").alias("observed_hours"),
        F.sum("ridership_estimate").alias("sum_of_observed_hour_estimates"),
        F.sum("transfers_estimate").alias("transfer_subset_estimate"),
        F.sum(F.when(F.col("payment_method") == "omny", F.col("ridership_estimate"))
              .otherwise(F.lit(0).cast("decimal(38,18)"))).alias("omny_estimate"),
        F.sum(F.when(F.col("payment_method") == "metrocard", F.col("ridership_estimate"))
              .otherwise(F.lit(0).cast("decimal(38,18)"))).alias("metrocard_estimate"),
    )
    .withColumn("observation_date", F.lit("2025-04-01").cast("date"))
    .withColumn("hour_coverage_state",
                F.when(F.col("observed_hours") == 24, "24_hours_observed")
                 .otherwise("fewer_than_24_hours_observed"))
    .withColumn("source_id", F.lit("5wq4-mkjj"))
    .withColumn("source_url", F.lit("https://data.ny.gov/resource/5wq4-mkjj.json"))
    .withColumn("source_rows_updated_at_utc", F.lit(report["source_rows_updated_at_utc"]))
    .withColumn("retrieved_at_utc", F.lit(report["retrieved_at_utc"]))
    .withColumn("bronze_run_id", F.lit(run_id))
    .withColumn("silver_delta_version", F.lit(approved_version))
    .withColumn("quality_report_path", F.lit(report_path))
)

rows = summary.collect()
if len(rows) != 3:
    raise ValueError("Gold must contain exactly three measured-complex summaries")
expected_keys = {
    "subway:612", "staten_island_railway:501", "staten_island_railway:502"
}
if {f"{row['source_mode']}:{row['station_complex_id']}" for row in rows} != expected_keys:
    raise ValueError("Gold complex coverage differs from the pilot")
for row in rows:
    key = f"{row['source_mode']}:{row['station_complex_id']}"
    approved = report["coverage_by_mode_complex"][key]
    if (
        row["source_rows"] != approved["source_rows"]
        or row["observed_hours"] != approved["observed_hours"]
        or Decimal(str(row["sum_of_observed_hour_estimates"]))
           != Decimal(approved["ridership_estimate"])
        or Decimal(str(row["transfer_subset_estimate"]))
           != Decimal(approved["transfers_estimate"])
        or row["station_complex_name"] is None
        or row["observed_hours"] > 24
    ):
        raise ValueError(f"Gold differs from approved Silver coverage for {key}")
    if row["omny_estimate"] + row["metrocard_estimate"] != row["sum_of_observed_hour_estimates"]:
        raise ValueError(f"Payment-method estimates do not reconcile for {key}")

# A repeat run accepts the same summary but never silently changes Gold.
if spark.catalog.tableExists(gold_table):
    existing = spark.table(gold_table)
    columns = summary.columns
    if (
        existing.select(*columns).exceptAll(summary).limit(1).count()
        or summary.exceptAll(existing.select(*columns)).limit(1).count()
    ):
        raise ValueError("Existing hourly Gold sample differs; do not overwrite")
    print("Hourly Gold sample already exists with identical rows")
else:
    summary.write.format("delta").option("path", gold_path).saveAsTable(gold_table)
    print("Created hourly Gold Delta sample table")

saved = spark.table(gold_table)
saved_detail = spark.sql(f"DESCRIBE DETAIL {gold_table}").first().asDict()
if saved_detail["format"] != "delta" or saved_detail["location"].rstrip("/") != gold_path:
    raise ValueError("Gold is not at the intended external Delta location")
if saved.count() != 3:
    raise ValueError("Saved Gold does not have three complex summaries")
if spark.sql(f"DESCRIBE HISTORY {silver_table}").select("version").first()[0] != approved_version:
    raise ValueError("Silver changed during Gold creation")

print(f"Gold table: {gold_table}")
print(f"ADLS location: {gold_path}")
print("Coverage: April 1, 2025; three selected complexes only")
display(saved.select(
    "source_mode", "station_complex_id", "source_rows", "observed_hours",
    "sum_of_observed_hour_estimates", "transfer_subset_estimate",
    "omny_estimate", "metrocard_estimate", "hour_coverage_state",
).orderBy("source_mode", "station_complex_id"))
