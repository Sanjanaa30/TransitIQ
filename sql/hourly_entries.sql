-- The verifier registers only approved month partitions at exact S3 locations.

CREATE DATABASE IF NOT EXISTS transitiq_dev;

CREATE EXTERNAL TABLE IF NOT EXISTS transitiq_dev.hourly_complex_hour (
  year_month STRING,
  local_hour STRING,
  local_date DATE,
  hour_of_day TINYINT,
  source_mode STRING,
  service_id STRING,
  station_complex_id STRING,
  entry_estimate DECIMAL(38,18),
  source_rows BIGINT,
  source_id STRING,
  bronze_set_id STRING,
  bronze_run_id STRING,
  bronze_sha256 STRING,
  source_revision_utc STRING
)
PARTITIONED BY (period_month STRING)
STORED AS PARQUET
LOCATION 's3://<bucket>/silver/mta/hourly-entries/complex-hour/';

CREATE EXTERNAL TABLE IF NOT EXISTS transitiq_dev.hourly_fare_month (
  year_month STRING,
  month_start DATE,
  source_mode STRING,
  service_id STRING,
  station_complex_id STRING,
  payment_method STRING,
  fare_class_category STRING,
  entry_estimate DECIMAL(38,18),
  transfer_subset_estimate DECIMAL(38,18),
  source_rows BIGINT,
  source_id STRING,
  bronze_set_id STRING,
  source_revision_utc STRING
)
PARTITIONED BY (period_month STRING)
STORED AS PARQUET
LOCATION 's3://<bucket>/silver/mta/hourly-entries/fare-month/';

SELECT period_month, COUNT(*) AS rows,
       SUM(entry_estimate) AS entry_estimate,
       SUM(source_rows) AS source_rows
FROM transitiq_dev.hourly_complex_hour
WHERE period_month BETWEEN '<first_month>' AND '<last_month>'
GROUP BY period_month
ORDER BY period_month;

SELECT period_month, COUNT(*) AS rows,
       SUM(entry_estimate) AS entry_estimate,
       SUM(source_rows) AS source_rows
FROM transitiq_dev.hourly_fare_month
WHERE period_month BETWEEN '<first_month>' AND '<last_month>'
GROUP BY period_month
ORDER BY period_month;
