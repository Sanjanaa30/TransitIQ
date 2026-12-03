-- Register exactly one approved Subway terminal OTP Silver version in Athena.
-- The verifier fills in <bucket> and <run_id> and checks the table location.

CREATE DATABASE IF NOT EXISTS transitiq_dev;

CREATE EXTERNAL TABLE IF NOT EXISTS transitiq_dev.subway_terminal_otp (
  month_start DATE,
  division STRING,
  `line` STRING,
  day_type STRING,
  on_time_trips BIGINT,
  scheduled_trips BIGINT,
  published_on_time_fraction DECIMAL(38,18),
  source_id STRING,
  bronze_run_id STRING,
  bronze_sha256 STRING,
  source_revision_utc STRING,
  retrieved_at_utc STRING
)
STORED AS PARQUET
LOCATION 's3://<bucket>/silver/mta/reliability/subway-terminal-otp/version=<run_id>/';

SELECT division, "line", day_type,
       COUNT(*) AS observed_months,
       SUM(on_time_trips) AS on_time_trips,
       SUM(scheduled_trips) AS scheduled_trips
FROM transitiq_dev.subway_terminal_otp
GROUP BY division, "line", day_type
ORDER BY division, "line", day_type;
