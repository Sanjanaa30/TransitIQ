-- Register one approved SIR Silver version; the verifier supplies its S3 path.

CREATE DATABASE IF NOT EXISTS transitiq_dev;

CREATE EXTERNAL TABLE IF NOT EXISTS transitiq_dev.sir_otp (
  month_start DATE,
  time_group STRING,
  scheduled_trips BIGINT,
  on_time_trips BIGINT,
  delayed_trains BIGINT,
  published_on_time_fraction DECIMAL(38,18),
  on_time_trips_with_boat BIGINT,
  delayed_trains_with_boat BIGINT,
  published_on_time_fraction_with_boat DECIMAL(38,18),
  incomplete_trips BIGINT,
  published_trip_complete_fraction DECIMAL(38,18),
  source_id STRING,
  bronze_run_id STRING,
  bronze_sha256 STRING,
  source_revision_utc STRING,
  retrieved_at_utc STRING
)
STORED AS PARQUET
LOCATION 's3://<bucket>/silver/mta/reliability/sir-otp/version=<run_id>/';

SELECT time_group,
       COUNT(*) AS observed_months,
       SUM(scheduled_trips) AS scheduled_trips,
       SUM(on_time_trips) AS on_time_trips,
       SUM(on_time_trips_with_boat) AS on_time_trips_with_boat
FROM transitiq_dev.sir_otp
GROUP BY time_group
ORDER BY time_group;
