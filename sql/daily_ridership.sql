-- Register one approved daily Silver version for SQL analysis in Athena.
-- Replace <bucket> and <run_id> only after the Gold manifest exists.

CREATE DATABASE IF NOT EXISTS transitiq_dev;

CREATE EXTERNAL TABLE IF NOT EXISTS transitiq_dev.daily_ridership (
  travel_date DATE,
  source_mode STRING,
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
LOCATION 's3://<bucket>/silver/mta/daily-ridership/version=<run_id>/';

-- Check days, missing counts, and sums against the quality report.
SELECT service_id,
       COUNT(*) AS days,
       SUM(CASE WHEN ridership_estimate IS NULL THEN 1 ELSE 0 END) AS missing_days,
       MIN(travel_date) AS first_date,
       MAX(travel_date) AS last_date,
       SUM(ridership_estimate) AS estimate_total
FROM transitiq_dev.daily_ridership
GROUP BY service_id
ORDER BY service_id;
