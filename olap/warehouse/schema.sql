CREATE DATABASE IF NOT EXISTS wh;

CREATE TABLE IF NOT EXISTS wh.dim_date (
  date_key INT, calendar_date DATE, calendar_year INT, calendar_month INT
) USING PARQUET;

CREATE TABLE IF NOT EXISTS wh.dim_clinic (
  clinic_key STRING, clinic_id STRING, identifier STRING, name STRING,
  time_zone STRING, is_active BOOLEAN
) USING PARQUET;

CREATE TABLE IF NOT EXISTS wh.dim_service (
  service_key STRING, clinic_id STRING, service_id STRING, specialty_id STRING,
  name STRING, specialty_name STRING, duration_minutes INT, is_active BOOLEAN
) USING PARQUET;

CREATE TABLE IF NOT EXISTS wh.dim_professional (
  professional_key STRING, clinic_id STRING, professional_id STRING,
  full_name STRING, is_active BOOLEAN, specialty_ids ARRAY<STRING>,
  valid_from TIMESTAMP, valid_to TIMESTAMP, is_current BOOLEAN
) USING PARQUET;

CREATE TABLE IF NOT EXISTS wh.fact_appointment (
  clinic_id STRING, appointment_id STRING, clinic_key STRING,
  professional_key STRING, service_key STRING,
  created_date_key INT, scheduled_date_key INT,
  created_at TIMESTAMP, starts_at TIMESTAMP, ends_at TIMESTAMP,
  status_changed_at TIMESTAMP, updated_at TIMESTAMP,
  status STRING, duration_minutes INT, lead_hours DOUBLE,
  rescheduled_from_id STRING, source_version BIGINT,
  batch_id STRING, loaded_at TIMESTAMP, scheduled_month STRING
) USING PARQUET PARTITIONED BY (scheduled_month);

CREATE VIEW IF NOT EXISTS wh.v_appointment_detail AS
SELECT f.*, c.name AS clinic_name, p.professional_id, p.full_name AS professional_name,
       s.service_id, s.name AS service_name, d.calendar_date AS scheduled_date
FROM wh.fact_appointment f
JOIN wh.dim_clinic c ON f.clinic_key = c.clinic_key
JOIN wh.dim_professional p ON f.professional_key = p.professional_key
JOIN wh.dim_service s ON f.service_key = s.service_key
JOIN wh.dim_date d ON f.scheduled_date_key = d.date_key;

CREATE TABLE IF NOT EXISTS wh.etl_run (
  run_id STRING, dag_id STRING, mode STRING, batch_id STRING,
  attempt_number INT, status STRING, started_at TIMESTAMP,
  finished_at TIMESTAMP, duration_seconds DOUBLE,
  window_after BIGINT, window_cut BIGINT,
  date_range_start STRING, date_range_end STRING,
  rows_extracted BIGINT, rows_loaded BIGINT, error_message STRING
) USING PARQUET;
