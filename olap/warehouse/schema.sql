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
  rescheduled_from_id STRING, rescheduled_to_id STRING, source_version BIGINT,
  batch_id STRING, loaded_at TIMESTAMP, scheduled_month STRING
) USING PARQUET PARTITIONED BY (scheduled_month);

CREATE TABLE IF NOT EXISTS wh.quarantine_appointment (
  batch_id STRING, clinic_id STRING, appointment_id STRING, source_version BIGINT,
  change_seq BIGINT, reason STRING, record STRING, rejected_at TIMESTAMP
) USING PARQUET;

CREATE VIEW IF NOT EXISTS wh.v_publication_gate AS SELECT true AS is_open;

CREATE OR REPLACE VIEW wh.v_appointment_detail AS
SELECT f.*, c.name AS clinic_name, p.professional_id, p.full_name AS professional_name,
       p.specialty_ids AS professional_specialty_ids,
       p.valid_from AS professional_valid_from,
       p.valid_to AS professional_valid_to,
       s.service_id, s.name AS service_name, d.calendar_date AS scheduled_date
FROM wh.fact_appointment f
JOIN wh.dim_clinic c ON f.clinic_key = c.clinic_key
JOIN wh.dim_professional p ON f.professional_key = p.professional_key
JOIN wh.dim_service s ON f.service_key = s.service_key
JOIN wh.dim_date d ON f.scheduled_date_key = d.date_key
  AND f.scheduled_month = date_format(d.calendar_date, 'yyyy-MM')
CROSS JOIN wh.v_publication_gate g
WHERE g.is_open;

CREATE VIEW IF NOT EXISTS wh.v_cancellation_kpi AS
SELECT
  clinic_id,
  clinic_name,
  scheduled_month,
  COUNT(*) AS total_appointments,
  SUM(CASE WHEN status = 'booked' THEN 1 ELSE 0 END) AS booked_count,
  SUM(CASE WHEN status = 'attended' THEN 1 ELSE 0 END) AS attended_count,
  SUM(CASE WHEN status = 'no_show' THEN 1 ELSE 0 END) AS no_show_count,
  SUM(CASE WHEN status = 'cancelled' THEN 1 ELSE 0 END) AS cancelled_count,
  SUM(CASE WHEN status = 'rescheduled' THEN 1 ELSE 0 END) AS rescheduled_count,
  SUM(CASE WHEN status IN ('booked', 'attended', 'no_show', 'cancelled') THEN 1 ELSE 0 END) AS effective_denominator,
  CAST(SUM(CASE WHEN status = 'cancelled' THEN 1 ELSE 0 END) AS DOUBLE)
    / NULLIF(SUM(CASE WHEN status IN ('booked', 'attended', 'no_show', 'cancelled') THEN 1 ELSE 0 END), 0)
    AS cancellation_rate,
  CAST(SUM(CASE WHEN status = 'rescheduled' THEN 1 ELSE 0 END) AS DOUBLE)
    / NULLIF(COUNT(*), 0)
    AS reschedule_rate,
  SUM(CASE WHEN status = 'rescheduled' AND rescheduled_to_id IS NOT NULL THEN 1 ELSE 0 END) AS linked_rescheduled_pairs
FROM wh.v_appointment_detail
GROUP BY clinic_id, clinic_name, scheduled_month;

CREATE TABLE IF NOT EXISTS wh.etl_run (
  run_id STRING, dag_id STRING, mode STRING, batch_id STRING,
  attempt_number INT, status STRING, started_at TIMESTAMP,
  finished_at TIMESTAMP, duration_seconds DOUBLE,
  window_after BIGINT, window_cut BIGINT,
  date_range_start STRING, date_range_end STRING,
  rows_extracted BIGINT, rows_loaded BIGINT, error_message STRING
) USING PARQUET;

CREATE OR REPLACE VIEW wh.v_last_successful_load AS
SELECT c.clinic_id, l.last_successful_load_at
FROM wh.dim_clinic c
CROSS JOIN (SELECT MAX(finished_at) AS last_successful_load_at FROM wh.etl_run WHERE status = 'success') l
CROSS JOIN wh.v_publication_gate g
WHERE g.is_open;

CREATE OR REPLACE VIEW wh.v_kpi_appointment_status AS
SELECT clinic_id, clinic_name, scheduled_date, scheduled_month,
       professional_id, professional_name, service_id, service_name, status,
       COUNT(*) AS appointment_count
FROM wh.v_appointment_detail
GROUP BY clinic_id, clinic_name, scheduled_date, scheduled_month,
         professional_id, professional_name, service_id, service_name, status;

CREATE OR REPLACE VIEW wh.v_kpi_absence AS
SELECT clinic_id, clinic_name, scheduled_date, scheduled_month,
       professional_id, professional_name, service_id, service_name,
       COUNT_IF(status = 'no_show') AS no_show_count,
       COUNT_IF(status IN ('attended', 'no_show')) AS outcome_count,
       COUNT_IF(status = 'no_show') / NULLIF(COUNT_IF(status IN ('attended', 'no_show')), 0) AS absence_rate
FROM wh.v_appointment_detail
GROUP BY clinic_id, clinic_name, scheduled_date, scheduled_month,
         professional_id, professional_name, service_id, service_name;

CREATE OR REPLACE VIEW wh.v_kpi_cancellation AS
SELECT clinic_id, clinic_name, scheduled_date, scheduled_month,
       professional_id, professional_name, service_id, service_name,
       COUNT_IF(status = 'cancelled') AS cancelled_count,
       COUNT_IF(status IN ('booked', 'attended', 'no_show', 'cancelled')) AS effective_count,
       COUNT_IF(status = 'cancelled')
         / NULLIF(COUNT_IF(status IN ('booked', 'attended', 'no_show', 'cancelled')), 0) AS cancellation_rate
FROM wh.v_appointment_detail
GROUP BY clinic_id, clinic_name, scheduled_date, scheduled_month,
         professional_id, professional_name, service_id, service_name;

CREATE OR REPLACE VIEW wh.v_kpi_lead_time AS
SELECT clinic_id, clinic_name, scheduled_date, scheduled_month,
       professional_id, professional_name, service_id, service_name,
       SUM(CASE WHEN status <> 'rescheduled' THEN lead_hours END) AS lead_hours_sum,
       COUNT(CASE WHEN status <> 'rescheduled' THEN lead_hours END) AS lead_hours_count,
       AVG(CASE WHEN status <> 'rescheduled' THEN lead_hours END) AS average_lead_hours
FROM wh.v_appointment_detail
GROUP BY clinic_id, clinic_name, scheduled_date, scheduled_month,
         professional_id, professional_name, service_id, service_name;
