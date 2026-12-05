# Appointment quarantine (E2-5, CA5)

**English** · [Español](olap-quarantine.es.md)

The transformation never drops silently: every appointment that cannot reach the fact table lands
in `wh.quarantine_appointment` with a reason. Code: `olap/spark/jobs/medicitas_etl/warehouse/quarantine.py`.

## Flow

1. Deduplicate by `(clinic_id, appointment_id)`: the highest `version` wins.
2. Validate that latest version. If it fails it goes to quarantine and the appointment does **not**
   reach the fact table; an older version is never published in its place (E2-8).
3. Link the valid ones to their dimensions. Those without a clinic, a service or a professional
   version valid when they were created also go to quarantine.

## Reasons

The first failing rule wins, in this order:

| Reason | Rule |
| --- | --- |
| `missing_required_field` | Missing one of: clinic, appointment, professional, service, status, start, end, duration, creation or version |
| `invalid_status` | Status outside `booked`, `attended`, `no_show`, `cancelled`, `rescheduled` |
| `invalid_version` | `version < 1` |
| `invalid_duration` | Duration `<= 0` or `> 1440` minutes |
| `duration_mismatch` | `ends_at - starts_at` differs from the duration |
| `created_after_start` | Created after its start |
| `unknown_clinic` | Clinic not in `dim_clinic` |
| `unknown_service` | Service not in `dim_service` for that clinic |
| `unknown_professional_version` | No `dim_professional` version valid at `created_at` |

## Table

| Column | Content |
| --- | --- |
| `batch_id` | Batch being applied |
| `clinic_id`, `appointment_id`, `source_version`, `change_seq` | Identify the rejected version |
| `reason` | Reason from the table above |
| `record` | Full raw record as JSON (contract without patient data, E2-10) |
| `rejected_at` | Rejection time |

A rejected version appears once even when it arrives repeated.

```sql
SELECT reason, COUNT(*) FROM wh.quarantine_appointment GROUP BY reason;
```

## Tests

| Test | Covers |
| --- | --- |
| `olap/spark/tests/test_quarantine.py` | One case per reason, precedence, invalid latest version kept out of the fact table, full record without duplicates |
| `olap/spark/tests/test_control_dataset.py` | Quarantine matches `olap/control-dataset/data/expected/expected_rejected.csv` exactly |
