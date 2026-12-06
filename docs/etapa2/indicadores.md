# Appointment KPIs

[Español](indicadores.es.md)

The four Spark SQL views group each appointment's latest status by clinic,
local scheduled date, professional, and service. They also expose the
scheduled month for reporting.

| KPI | View | Calculation |
|---|---|---|
| Appointments by status | `wh.v_kpi_appointment_status` | Sum `appointment_count` by status. Stage 1 preserves `booked`, `attended`, `no_show`, `cancelled`, and `rescheduled`. |
| No-show rate | `wh.v_kpi_absence` | `no_show / (attended + no_show)`. |
| Cancellation rate | `wh.v_kpi_cancellation` | `cancelled / (booked + attended + no_show + cancelled)`. |
| Average lead time | `wh.v_kpi_lead_time` | Mean hours between creation and scheduled start. A rescheduled original is excluded. Its replacement uses its own creation time. |

Sum the components before dividing when combining dates, professionals, or
services. Empty periods return zero rows. A zero denominator returns `NULL`.
The Costa Rica control group for November 2026 has seven appointments, a
no-show rate of 1/3, a cancellation rate of 1/6, and an average lead time of
91.5 hours.

`wh.v_last_successful_load` returns the latest successful global ETL completion
time in UTC, once per clinic so that RLS also applies to it. The time is `NULL`
before the first successful run.

## Reviewing the dashboard in Superset

1. Sign in to Superset and open **Dashboards → MediCitas · Indicadores de citas**.
   On the local review instance, you can [open it directly](http://127.0.0.1:18088/superset/dashboard/medicitas-kpis/).
2. Choose a clinic. Under **Período de las citas**, use **Advanced** to enter the
   dates and click **Apply**. You can choose a professional or service before
   clicking **Apply filters**.
3. **Appointments by status** counts each status. **No-show rate** is the
   share of recorded attendance outcomes marked as no-show. **Cancellation**
   measures the share cancelled among appointments that were not rescheduled.
   **Lead time** shows the average hours between booking and the appointment.

To verify the [control dataset](../../olap/control-dataset/data/expected/expected_kpis.csv),
choose **Control Costa Rica** (`c-cr`) and **November 1 to December 1, 2026**, with an exclusive end
date. The initial load shows **7 appointments**, a **33.3%** no-show rate, a
**16.7%** cancellation rate, and **91.5 h** of average lead time. If the second
demo load has run, cancellation rises to **33.3%** and the last load card
shows a later time in UTC. Use **⋯ → View as table** to read the exact values.

Clinic accounts only see their own clinic: see [Superset accounts and RLS](olap-superset-security.md).
