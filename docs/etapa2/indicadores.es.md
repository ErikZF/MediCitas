# Indicadores de citas

[English](indicadores.md)

Las cuatro vistas de Spark SQL agrupan el último estado de cada cita por clínica,
fecha programada en la zona local, profesional y servicio. También exponen el mes
programado para seleccionar un período.

| Indicador | Vista | Cálculo |
|---|---|---|
| Citas por estado | `wh.v_kpi_appointment_status` | Suma de `appointment_count` por estado. P1 conserva `booked`, `attended`, `no_show`, `cancelled` y `rescheduled`. |
| Ausentismo | `wh.v_kpi_absence` | `no_show / (attended + no_show)`. |
| Cancelación | `wh.v_kpi_cancellation` | `cancelled / (booked + attended + no_show + cancelled)`. |
| Anticipación | `wh.v_kpi_lead_time` | Promedio de las horas entre creación e inicio. Se excluye la cita original reprogramada. La nueva usa su propia creación. |

Para combinar fechas, profesionales o servicios, suma los componentes antes de
dividir. Las vistas devuelven cero filas cuando no hay citas y `NULL` cuando
el divisor es cero. En el control de Costa Rica para noviembre de 2026 hay
siete citas, una reprogramada. El ausentismo es 1/3, la cancelación es 1/6 y
la anticipación promedio es 91,5 horas.

`wh.v_last_successful_load` muestra el último cierre exitoso global del ETL en
UTC, una vez por clínica para que también le aplique RLS. Las ejecuciones
fallidas quedan fuera y, si todavía no hubo una ejecución exitosa, la hora es
`NULL`.

## Cómo revisar el dashboard en Superset

1. Inicia sesión en Superset y abre **Dashboards → MediCitas · Indicadores de
   citas**. En la instancia local de revisión puedes [abrirlo directamente](http://127.0.0.1:18088/superset/dashboard/medicitas-kpis/).
2. En la barra de filtros, elige la clínica. En **Período de las citas**, usa
   **Advanced** para indicar las fechas y pulsa **Apply**. Puedes elegir un
   profesional o un servicio antes de pulsar **Apply filters**.
3. Lee **Citas por estado** para ver cuántas citas hay de cada tipo.
   **Ausentismo** indica qué parte de las citas atendidas o con inasistencia
   terminó en inasistencia. **Cancelación** mide la proporción de citas
   canceladas entre las citas que no se reprogramaron. **Anticipación** muestra
   cuántas horas transcurrieron, en promedio, entre la reserva y la cita.

Para comprobar el [conjunto de control](../../olap/control-dataset/data/expected/expected_kpis.csv),
elige **Control Costa Rica** (`c-cr`) y el intervalo del **1 de noviembre de 2026** al **1 de diciembre de
2026**, con fin exclusivo. Con la carga inicial verás **7 citas**, **33,3 %** de
ausentismo, **16,7 %** de cancelación y **91,5 h** de anticipación. Si se aplicó
la segunda carga de la demo, la cancelación sube a **33,3 %** y la tarjeta de
última carga muestra una hora posterior en UTC. Usa **⋯ → View as table** para
leer las cifras exactas.

Las cuentas de clínica solo ven su clínica: ver [cuentas y RLS en Superset](olap-superset-security.es.md).
