# Databricks notebook source
"""Build the fixed four-day daily-ridership Silver Delta sample from ADLS Bronze."""

import hashlib
import json
from datetime import date, timedelta

from pyspark.sql import functions as F


# Select the one checked four-day Bronze extract.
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

# Verify provenance and expected coverage before reading the original page.
manifest = json.loads(dbutils.fs.head(f"{bronze_dir}/manifest.json", 65536))
if manifest.get("source_id") != "sayj-mze2" or manifest.get("run_id") != run_id:
    raise ValueError("Bronze manifest identifies a different source or run")
if manifest.get("requested_start_date") != "2020-10-23" or manifest.get("requested_end_date") != "2020-10-26":
    raise ValueError("This first Silver job expects October 23–26, 2020")
if manifest.get("row_count") != 16 or manifest.get("missing_count_rows") != 2:
    raise ValueError("Bronze manifest counts differ from the checked extract")
if len(manifest.get("pages", [])) != 1:
    raise ValueError("This first Silver job expects one response page")

response_file = f"{bronze_dir}/response.json"
raw_bytes = bytes(spark.read.format("binaryFile").load(response_file).first()["content"])
page = manifest["pages"][0]
if len(raw_bytes) != page["bytes"] or hashlib.sha256(raw_bytes).hexdigest() != page["sha256"]:
    raise ValueError("Bronze response does not match its manifest checksum")

bronze = spark.read.option("multiLine", "true").json(response_file)
if not {"date", "mode", "count"}.issubset(bronze.columns) or bronze.count() != 16:
    raise ValueError("Bronze fields or row count differ from the checked extract")

# The source gives a New York travel date at midnight. Keep DATE, with no UTC conversion.
candidate = bronze.select(
    F.to_date(F.substring("date", 1, 10)).alias("travel_date"),
    F.col("mode").alias("source_mode"),
    F.when(F.col("mode") == "Subway", "subway")
    .when(F.col("mode") == "SIR", "sir")
    .when(F.col("mode") == "LIRR", "lirr")
    .when(F.col("mode") == "MNR", "mnr")
    .alias("service_id"),
    F.col("count").cast("decimal(38,18)").alias("ridership_estimate"),
    F.when(F.col("count").isNull(), "missing")
    .otherwise("published_estimate")
    .alias("value_state"),
    F.lit("sayj-mze2").alias("source_id"),
    F.lit(run_id).alias("bronze_run_id"),
    F.to_timestamp(F.lit(manifest["source_rows_updated_at_utc"])).alias("source_rows_updated_at_utc"),
    F.to_timestamp(F.lit(manifest["retrieved_at_utc"])).alias("retrieved_at_utc"),
)

invalid = candidate.filter(
    F.col("travel_date").isNull()
    | F.col("service_id").isNull()
    | (F.col("ridership_estimate") < 0)
    | (F.col("source_rows_updated_at_utc").isNull())
    | (F.col("retrieved_at_utc").isNull())
    | ((F.col("value_state") == "published_estimate") & F.col("ridership_estimate").isNull())
    | ((F.col("value_state") == "missing") & F.col("ridership_estimate").isNotNull())
).count()
if invalid:
    raise ValueError(f"Silver candidate has {invalid} invalid rows")

expected = {
    (service, date(2020, 10, 23) + timedelta(days=offset))
    for service in ("subway", "sir", "lirr", "mnr")
    for offset in range(4)
}
actual = {(row["service_id"], row["travel_date"]) for row in candidate.select("service_id", "travel_date").collect()}
if actual != expected or candidate.count() != 16:
    raise ValueError("Service-date coverage or uniqueness failed")
missing = candidate.filter(F.col("value_state") == "missing").select("service_id", "travel_date").collect()
if {(row["service_id"], row["travel_date"]) for row in missing} != {
    ("sir", date(2020, 10, 24)), ("sir", date(2020, 10, 25))
}:
    raise ValueError("Missing-value dates differ from the checked Bronze extract")

candidate.createOrReplaceTempView("_transitiq_daily_silver_candidate")
# Create the Delta table once; a repeat run verifies the saved contents.
if not spark.catalog.tableExists(table_name):
    spark.sql(f"""
        CREATE TABLE IF NOT EXISTS {table_name}
        USING DELTA
        LOCATION '{table_path}'
        AS SELECT * FROM _transitiq_daily_silver_candidate
    """)

stored = spark.table(table_name)
detail = spark.sql(f"DESCRIBE DETAIL {table_name}").first().asDict()
if detail["format"] != "delta" or detail["location"].rstrip("/") != table_path:
    raise ValueError("Stored Silver is not the intended external Delta table")
if stored.count() != 16 or stored.exceptAll(candidate).count() or candidate.exceptAll(stored).count():
    raise ValueError("Stored Silver rows differ from the checked candidate")

print("PASS: created or verified daily Silver Delta sample")
print(f"Table: {table_name}")
print(f"Location: {table_path}")
print("Rows: 16; published estimates: 14; missing: 2")
display(
    stored.groupBy("source_mode", "value_state")
    .count()
    .orderBy("source_mode", "value_state")
)
