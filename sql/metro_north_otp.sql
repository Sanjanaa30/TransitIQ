-- Register one approved Metro-North Silver version; the verifier supplies its path.

CREATE DATABASE IF NOT EXISTS transitiq_dev;

CREATE EXTERNAL TABLE IF NOT EXISTS transitiq_dev.metro_north_otp (
  month_start DATE,
  branch_line STRING,
  published_otp_fraction DECIMAL(38,18),
  am_peak_fraction DECIMAL(38,18),
  pm_peak_fraction DECIMAL(38,18),
  off_peak_fraction DECIMAL(38,18),
  source_id STRING,
  bronze_run_id STRING,
  bronze_sha256 STRING,
  source_revision_utc STRING,
  retrieved_at_utc STRING
)
STORED AS PARQUET
LOCATION 's3://<bucket>/silver/mta/reliability/metro-north-otp/version=<run_id>/';

SELECT branch_line,
       COUNT(*) AS observed_months,
       SUM(CASE WHEN am_peak_fraction IS NULL THEN 1 ELSE 0 END) AS missing_am,
       SUM(CASE WHEN pm_peak_fraction IS NULL THEN 1 ELSE 0 END) AS missing_pm,
       SUM(CASE WHEN off_peak_fraction IS NULL THEN 1 ELSE 0 END) AS missing_off
FROM transitiq_dev.metro_north_otp
GROUP BY branch_line
ORDER BY branch_line;

SELECT CAST(month_start AS VARCHAR) AS month_start,
       branch_line,
       CAST(published_otp_fraction AS VARCHAR) AS published_otp_fraction
FROM transitiq_dev.metro_north_otp
WHERE branch_line IN ('East of Hudson', 'West of Hudson')
ORDER BY month_start, branch_line;
