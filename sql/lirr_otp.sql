-- Register one approved LIRR Silver version; the verifier supplies its S3 path.

CREATE DATABASE IF NOT EXISTS transitiq_dev;

CREATE EXTERNAL TABLE IF NOT EXISTS transitiq_dev.lirr_otp (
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
LOCATION 's3://<bucket>/silver/mta/reliability/lirr-otp/version=<run_id>/';

SELECT branch_line,
       COUNT(*) AS observed_months,
       SUM(CASE WHEN am_peak_fraction IS NULL THEN 1 ELSE 0 END) AS missing_am,
       SUM(CASE WHEN pm_peak_fraction IS NULL THEN 1 ELSE 0 END) AS missing_pm
FROM transitiq_dev.lirr_otp
GROUP BY branch_line
ORDER BY branch_line;

SELECT CAST(month_start AS VARCHAR) AS month_start,
       CAST(published_otp_fraction AS VARCHAR) AS published_otp_fraction
FROM transitiq_dev.lirr_otp
WHERE branch_line = 'System Total'
ORDER BY month_start;
