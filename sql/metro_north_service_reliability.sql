-- Register one approved Metro-North service reliability Silver version.

CREATE DATABASE IF NOT EXISTS transitiq_dev;

CREATE EXTERNAL TABLE IF NOT EXISTS transitiq_dev.metro_north_service_reliability (
  month_start DATE,
  service_territory STRING,
  major_incidents BIGINT,
  four_to_six_minute_delay_fraction DECIMAL(38,18),
  published_average_delay_per_late_train DECIMAL(38,18),
  trains_over_15_minutes_late BIGINT,
  short_trains BIGINT,
  source_id STRING,
  bronze_run_id STRING,
  bronze_sha256 STRING,
  source_revision_utc STRING,
  retrieved_at_utc STRING
)
STORED AS PARQUET
LOCATION 's3://<bucket>/silver/mta/reliability/metro-north-service/version=<run_id>/';

SELECT service_territory,
       COUNT(*) AS observed_months,
       SUM(major_incidents) AS major_incidents,
       SUM(trains_over_15_minutes_late) AS trains_over_15_minutes_late,
       SUM(short_trains) AS short_trains,
       SUM(CASE WHEN four_to_six_minute_delay_fraction IS NULL
                THEN 1 ELSE 0 END) AS missing_optional_delay
FROM transitiq_dev.metro_north_service_reliability
GROUP BY service_territory
ORDER BY service_territory;
