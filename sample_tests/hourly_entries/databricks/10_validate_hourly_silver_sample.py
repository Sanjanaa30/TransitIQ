# Databricks notebook source
"""Validate the saved 2025 hourly Silver sample and write its quality report."""

import hashlib
import json
from datetime import datetime, timezone

from pyspark.sql import functions as F


# Independently check the saved Silver table against the original Bronze run.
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
report_path = f"{root}/silver/quality/mta_hourly_entries_2025_sample/run_id={run_id}/report.json"

# A source page is accepted only when its size, hash, and row count match.
manifest = json.loads(dbutils.fs.head(f"{bronze_dir}/manifest.json", 65536))
if (
    manifest.get("source_id") != "5wq4-mkjj"
    or manifest.get("run_id") != run_id
    or manifest.get("pilot_date") != "2025-04-01"
    or manifest.get("row_count") != 616
    or len(manifest.get("pages", [])) != 3
):
    raise ValueError("Bronze manifest does not identify the checked hourly pilot")

page_paths = []
page_hashes = []
for number, page in enumerate(manifest["pages"], 1):
    name = f"response-page-{number:04d}.json"
    if page.get("page") != number or page.get("file") != name or page.get("http_status") != 200:
        raise ValueError(f"Bronze page metadata is invalid: {name}")
    path = f"{bronze_dir}/{name}"
    response = spark.read.format("binaryFile").load(path).first()
    body = bytes(response["content"])
    digest = hashlib.sha256(body).hexdigest()
    if len(body) != page["bytes"] or digest != page["sha256"]:
        raise ValueError(f"Bronze page size or checksum differs: {name}")
    page_paths.append(path)
    page_hashes.append(digest)

bronze = spark.read.option("multiLine", "true").json(page_paths)
required = {
    "transit_timestamp", "transit_mode", "station_complex_id", "station_complex",
    "payment_method", "fare_class_category", "ridership", "transfers",
}
if bronze.count() != 616 or not required.issubset(bronze.columns):
    raise ValueError("Bronze source fields or row count differ")

expected = bronze.select(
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

stored = spark.table(table_name)
detail = spark.sql(f"DESCRIBE DETAIL {table_name}").first().asDict()
if detail["format"] != "delta" or detail["location"].rstrip("/") != table_path:
    raise ValueError("Silver is not at the intended external Delta location")
types = dict(stored.dtypes)
for field, expected_type in {
    "local_hour": "string",
    "travel_date": "date",
    "hour_of_day": "int",
    "source_mode": "string",
    "service_id": "string",
    "station_complex_id": "string",
    "station_complex_name": "string",
    "payment_method": "string",
    "fare_class_category": "string",
    "ridership_estimate": "decimal(38,18)",
    "transfers_estimate": "decimal(38,18)",
    "value_state": "string",
    "source_id": "string",
    "bronze_run_id": "string",
    "source_rows_updated_at_utc": "timestamp",
    "retrieved_at_utc": "timestamp",
}.items():
    if types.get(field) != expected_type:
        raise ValueError(f"Silver field {field} has type {types.get(field)}, expected {expected_type}")

invalid = stored.filter(
    ~F.col("local_hour").rlike(r"^2025-04-01T(?:[01][0-9]|2[0-3]):00:00\.000$")
    | (F.col("travel_date") != F.lit("2025-04-01").cast("date"))
    | F.col("service_id").isNull()
    | F.col("station_complex_id").isNull()
    | F.col("payment_method").isNull()
    | F.col("fare_class_category").isNull()
    | F.col("ridership_estimate").isNull()
    | F.col("transfers_estimate").isNull()
    | (F.col("ridership_estimate") < 0)
    | (F.col("transfers_estimate") < 0)
    | (F.col("transfers_estimate") > F.col("ridership_estimate"))
    | (F.col("value_state") != "published_estimate")
    | (F.col("source_id") != "5wq4-mkjj")
    | (F.col("bronze_run_id") != run_id)
    | F.col("source_rows_updated_at_utc").isNull()
    | F.col("retrieved_at_utc").isNull()
).count()
if invalid or stored.count() != 616:
    raise ValueError(f"Silver has {invalid} invalid rows or an incorrect row count")

duplicates = (
    stored.groupBy(
        "local_hour", "service_id", "station_complex_id", "payment_method", "fare_class_category"
    ).count().filter(F.col("count") > 1).count()
)
if duplicates:
    raise ValueError(f"Silver has {duplicates} duplicate hourly grain keys")

columns = expected.columns
if (
    stored.select(*columns).exceptAll(expected).limit(1).count()
    or expected.exceptAll(stored.select(*columns)).limit(1).count()
):
    raise ValueError("Silver rows do not reconcile exactly to Bronze")

coverage = {
    f"{row['source_mode']}:{row['station_complex_id']}": {
        "source_rows": row["source_rows"],
        "observed_hours": row["observed_hours"],
        "ridership_estimate": str(row["ridership_estimate"]),
        "transfers_estimate": str(row["transfers_estimate"]),
    }
    for row in stored.groupBy("source_mode", "station_complex_id")
    .agg(
        F.count("*").alias("source_rows"),
        F.countDistinct("local_hour").alias("observed_hours"),
        F.sum("ridership_estimate").alias("ridership_estimate"),
        F.sum("transfers_estimate").alias("transfers_estimate"),
    )
    .collect()
}
expected_coverage = {
    "subway:612": (252, 24),
    "staten_island_railway:501": (233, 24),
    "staten_island_railway:502": (131, 21),
}
if set(coverage) != set(expected_coverage):
    raise ValueError("Silver measured-complex coverage differs")
for key, (rows, hours) in expected_coverage.items():
    if coverage[key]["source_rows"] != rows or coverage[key]["observed_hours"] != hours:
        raise ValueError(f"Silver rows or observed hours differ for {key}")

version = spark.sql(f"DESCRIBE HISTORY {table_name}").select("version").first()[0]
# This report records the approved table version and per-complex coverage.
report = {
    "status": "passed",
    "source_id": "5wq4-mkjj",
    "bronze_run_id": run_id,
    "bronze_page_sha256": page_hashes,
    "silver_table": table_name,
    "silver_location": table_path,
    "silver_delta_version": version,
    "row_count": 616,
    "pilot_date": "2025-04-01",
    "coverage_by_mode_complex": coverage,
    "source_rows_updated_at_utc": manifest["source_rows_updated_at_utc"],
    "retrieved_at_utc": manifest["retrieved_at_utc"],
    "evaluated_at_utc": datetime.now(timezone.utc).isoformat(),
    "checks": [
        "All three Bronze page checksums",
        "Silver schema, valid values and source identity",
        "Unique hourly mode-complex-payment-fare keys",
        "Exact Bronze-to-Silver row reconciliation",
        "Measured complex row and observed-hour coverage",
    ],
    "caution": "Source rows are not riders. SIR 502 has 21 observed hours; absent hours are not zero. Transfers are already included in ridership and must not be added.",
}

report_dir = report_path.rsplit("/", 1)[0]
dbutils.fs.mkdirs(report_dir)
existing = {item.name for item in dbutils.fs.ls(report_dir)}
if "report.json" in existing:
    old = json.loads(dbutils.fs.head(report_path, 65536))
    if (
        old.get("status") != "passed"
        or old.get("bronze_run_id") != run_id
        or old.get("silver_delta_version") != version
        or old.get("coverage_by_mode_complex") != coverage
    ):
        raise ValueError("Existing quality report does not match current Silver")
    print(f"PASS: existing hourly quality report matches Delta version {version}")
else:
    if not dbutils.fs.put(report_path, json.dumps(report, indent=2) + "\n", overwrite=False):
        raise RuntimeError("Databricks did not confirm writing the quality report")
    if json.loads(dbutils.fs.head(report_path, 65536)) != report:
        raise ValueError("Written quality report differs from checked result")
    print(f"PASS: wrote hourly quality report for Delta version {version}")

print(f"Report: {report_path}")
print("Rows: 616; Subway 612: 252; SIR 501: 233; SIR 502: 131")
print("Observed hours: Subway 612: 24; SIR 501: 24; SIR 502: 21")
display(stored.groupBy("source_mode", "station_complex_id").count().orderBy("source_mode", "station_complex_id"))
