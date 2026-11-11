# Databricks notebook source
"""Build the bounded 2025 hourly-entry Silver Delta sample from ADLS Bronze."""

import hashlib
import json

from pyspark.sql import functions as F


# Select the bounded one-day, three-complex Bronze pilot.
dbutils.widgets.text("ingest_date", "2026-11-11")
dbutils.widgets.text("run_id", "20261111T181628Z-dd7e79dc")
ingest_date = dbutils.widgets.get("ingest_date")
run_id = dbutils.widgets.get("run_id")

root = "abfss://transitiq@transitiqdl20263847.dfs.core.windows.net"
bronze_dir = (
    f"{root}/bronze/mta/hourly-entries-2025/source_id=5wq4-mkjj/"
    f"ingest_date={ingest_date}/run_id={run_id}"
)
table_name = "dbw_transitiq_dev_3847.transitiq_dev.silver_hourly_entries_2025_sample"
table_path = f"{root}/silver/tables/mta_hourly_entries_2025_sample"
expected_pairs = {
    ("subway", "612"),
    ("staten_island_railway", "501"),
    ("staten_island_railway", "502"),
}

# Verify every source page through the manifest before transformation.
manifest = json.loads(dbutils.fs.head(f"{bronze_dir}/manifest.json", 65536))
if (
    manifest.get("source_id") != "5wq4-mkjj"
    or manifest.get("run_id") != run_id
    or manifest.get("pilot_date") != "2025-04-01"
    or manifest.get("row_count") != 616
    or len(manifest.get("pages", [])) != 3
):
    raise ValueError("Bronze manifest does not identify the checked hourly pilot")
selected = {
    (item["transit_mode"], item["station_complex_id"])
    for item in manifest["selected_complexes"]
}
if selected != expected_pairs:
    raise ValueError("Bronze manifest selected different complexes")

page_paths = []
for number, page in enumerate(manifest["pages"], 1):
    name = f"response-page-{number:04d}.json"
    if page.get("page") != number or page.get("file") != name or page.get("http_status") != 200:
        raise ValueError(f"Invalid page metadata for {name}")
    path = f"{bronze_dir}/{name}"
    response = spark.read.format("binaryFile").load(path).first()
    body = bytes(response["content"])
    if len(body) != page["bytes"] or hashlib.sha256(body).hexdigest() != page["sha256"]:
        raise ValueError(f"Bronze page checksum failed: {name}")
    page_paths.append(path)

bronze = spark.read.option("multiLine", "true").json(page_paths)
required = {
    "transit_timestamp", "transit_mode", "station_complex_id", "station_complex",
    "payment_method", "fare_class_category", "ridership", "transfers",
}
if bronze.count() != 616 or not required.issubset(bronze.columns):
    raise ValueError("Bronze fields or row count differ from the checked pilot")

# Source timestamps are local payment hours without an offset. Preserve the
# original text; derive date and hour without converting through UTC.
candidate = bronze.select(
    F.col("transit_timestamp").alias("local_hour"),
    F.to_date(F.substring("transit_timestamp", 1, 10)).alias("travel_date"),
    F.substring("transit_timestamp", 12, 2).cast("int").alias("hour_of_day"),
    F.col("transit_mode").alias("source_mode"),
    F.when(F.col("transit_mode") == "subway", "subway")
    .when(F.col("transit_mode") == "staten_island_railway", "sir")
    .alias("service_id"),
    F.col("station_complex_id").cast("string").alias("station_complex_id"),
    F.col("station_complex").alias("station_complex_name"),
    F.col("payment_method"),
    F.col("fare_class_category"),
    F.col("ridership").cast("decimal(38,18)").alias("ridership_estimate"),
    F.col("transfers").cast("decimal(38,18)").alias("transfers_estimate"),
    F.lit("published_estimate").alias("value_state"),
    F.lit("5wq4-mkjj").alias("source_id"),
    F.lit(run_id).alias("bronze_run_id"),
    F.to_timestamp(F.lit(manifest["source_rows_updated_at_utc"])).alias("source_rows_updated_at_utc"),
    F.to_timestamp(F.lit(manifest["retrieved_at_utc"])).alias("retrieved_at_utc"),
)

invalid = candidate.filter(
    ~F.col("local_hour").rlike(r"^2025-04-01T(?:[01][0-9]|2[0-3]):00:00\.000$")
    | (F.col("travel_date") != F.lit("2025-04-01").cast("date"))
    | F.col("hour_of_day").isNull()
    | F.col("service_id").isNull()
    | F.col("station_complex_id").isNull()
    | F.col("station_complex_name").isNull()
    | F.col("payment_method").isNull()
    | F.col("fare_class_category").isNull()
    | F.col("ridership_estimate").isNull()
    | F.col("transfers_estimate").isNull()
    | (F.col("ridership_estimate") < 0)
    | (F.col("transfers_estimate") < 0)
    | F.col("source_rows_updated_at_utc").isNull()
    | F.col("retrieved_at_utc").isNull()
).count()
if invalid:
    raise ValueError(f"Hourly Silver candidate has {invalid} invalid rows")

duplicates = (
    candidate.groupBy(
        "local_hour", "service_id", "station_complex_id", "payment_method", "fare_class_category"
    ).count().filter(F.col("count") > 1).count()
)
if duplicates:
    raise ValueError(f"Hourly Silver candidate has {duplicates} duplicate grain keys")

pair_counts = {
    (row["source_mode"], row["station_complex_id"]): row["count"]
    for row in candidate.groupBy("source_mode", "station_complex_id").count().collect()
}
if pair_counts != {
    ("subway", "612"): 252,
    ("staten_island_railway", "501"): 233,
    ("staten_island_railway", "502"): 131,
}:
    raise ValueError(f"Unexpected measured complex coverage: {pair_counts}")

if spark.catalog.tableExists(table_name):
    saved = spark.table(table_name)
    columns = candidate.columns
    if (
        saved.select(*columns).exceptAll(candidate).limit(1).count()
        or candidate.exceptAll(saved.select(*columns)).limit(1).count()
    ):
        raise ValueError("Existing hourly Silver sample differs; do not overwrite")
    print("Hourly Silver sample already exists with identical rows")
else:
    candidate.write.format("delta").option("path", table_path).saveAsTable(table_name)
    print("Created hourly Silver Delta sample table")

detail = spark.sql(f"DESCRIBE DETAIL {table_name}").first().asDict()
if detail["format"] != "delta" or detail["location"].rstrip("/") != table_path:
    raise ValueError("Hourly Silver is not at its intended ADLS Delta location")
if spark.table(table_name).count() != 616:
    raise ValueError("Saved hourly Silver row count differs")

print(f"Table: {table_name}")
print(f"ADLS location: {table_path}")
print("Rows: 616; April 1, 2025; three measured complexes")
display(
    spark.table(table_name)
    .groupBy("source_mode", "station_complex_id")
    .count()
    .orderBy("source_mode", "station_complex_id")
)
