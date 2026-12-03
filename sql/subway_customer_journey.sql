-- Register one approved customer journey Silver version in Athena.

CREATE DATABASE IF NOT EXISTS transitiq_dev;

CREATE EXTERNAL TABLE IF NOT EXISTS transitiq_dev.subway_customer_journey (
  month_start DATE,
  division STRING,
  `line` STRING,
  period STRING,
  num_passengers DECIMAL(38,20),
  additional_platform_time DECIMAL(38,20),
  additional_train_time DECIMAL(38,20),
  total_apt DECIMAL(38,20),
  total_att DECIMAL(38,20),
  over_five_mins DECIMAL(38,20),
  over_five_mins_perc DECIMAL(38,20),
  customer_journey_time DECIMAL(38,20),
  source_id STRING,
  bronze_run_id STRING,
  bronze_sha256 STRING,
  source_revision_utc STRING,
  retrieved_at_utc STRING
)
STORED AS PARQUET
LOCATION 's3://<bucket>/silver/mta/reliability/subway-customer-journey/version=<run_id>/';

SELECT division, "line", period,
       COUNT(*) AS observed_months,
       SUM(num_passengers) AS estimated_passenger_journeys,
       SUM(over_five_mins) AS estimated_journeys_over_5_minutes,
       SUM(CASE WHEN additional_platform_time < 0 OR additional_train_time < 0
                THEN 1 ELSE 0 END) AS negative_additional_time_rows
FROM transitiq_dev.subway_customer_journey
GROUP BY division, "line", period
ORDER BY division, "line", period;
