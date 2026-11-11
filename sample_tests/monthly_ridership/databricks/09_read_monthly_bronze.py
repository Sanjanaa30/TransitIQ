# Databricks notebook source
"""Read the existing monthly Bronze sample without writing another copy."""

# These widgets point to one completed Bronze pilot run in ADLS.
dbutils.widgets.text("ingest_date", "2026-11-01")
dbutils.widgets.text("run_id", "20261101T162309Z-410100b3")
dbutils.widgets.text("expected_rows", "20")

ingest_date = dbutils.widgets.get("ingest_date")
run_id = dbutils.widgets.get("run_id")
expected_rows = int(dbutils.widgets.get("expected_rows"))

path = (
    "abfss://transitiq@transitiqdl20263847.dfs.core.windows.net/"
    "bronze/mta/monthly-ridership/source_id=xfre-bxip/"
    f"ingest_date={ingest_date}/run_id={run_id}/response.json"
)

# Read the original JSON page and confirm its small expected row count.
bronze = spark.read.option("multiLine", "true").json(path)
required_columns = {"month", "agency", "ridership"}
if not required_columns.issubset(bronze.columns):
    raise ValueError(f"Bronze columns missing: {sorted(required_columns - set(bronze.columns))}")

row_count = bronze.count()
if row_count != expected_rows:
    raise ValueError(f"Expected {expected_rows} Bronze rows; found {row_count}")

print(f"Bronze path: {path}")
print(f"Bronze rows: {row_count}")
bronze.printSchema()
display(bronze.select("month", "agency", "ridership").limit(8))
