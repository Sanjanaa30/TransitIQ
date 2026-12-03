-- Run in Athena after the monthly Silver Parquet version has been published.
-- Replace <bucket> and <run_id> with the values printed by the processor.
-- Use a configured Athena workgroup and query-results S3 location.

CREATE DATABASE IF NOT EXISTS transitiq_dev;

CREATE EXTERNAL TABLE IF NOT EXISTS transitiq_dev.monthly_ridership (
  month_start DATE,
  source_agency STRING,
  service_id STRING,
  ridership_estimate DECIMAL(38,18),
  value_state STRING,
  source_id STRING,
  bronze_run_id STRING,
  bronze_sha256 STRING,
  retrieved_at_utc STRING,
  source_rows_updated_at_utc STRING
)
STORED AS PARQUET
LOCATION 's3://<bucket>/silver/mta/monthly-ridership/version=<run_id>/';

-- For a later approved version, update this table's location deliberately:
-- ALTER TABLE transitiq_dev.monthly_ridership
-- SET LOCATION 's3://<bucket>/silver/mta/monthly-ridership/version=<new_run_id>/';

-- Reconcile the table with the saved quality report before using it for charts.
SELECT service_id,
       COUNT(*) AS observed_months,
       MIN(month_start) AS first_month,
       MAX(month_start) AS last_month,
       SUM(ridership_estimate) AS period_estimate
FROM transitiq_dev.monthly_ridership
GROUP BY service_id
ORDER BY service_id;
