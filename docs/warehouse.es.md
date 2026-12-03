# Probar el warehouse de citas

Esta carga toma un lote sintético, lo transforma con PySpark y guarda las citas
y sus dimensiones en Parquet. Después abre otra sesión Spark para consultarlas.
Por ahora sirve para probar la carga inicial en un warehouse vacío. La extracción
real del OLTP, las actualizaciones incrementales y el dashboard siguen pendientes.

## Privacidad

La extracción debe excluir `patient_id`, nombres, teléfonos, direcciones y cualquier
otro dato que identifique o permita identificar pacientes, además de notas clínicas.
El contrato acepta solo las columnas enumeradas y rechaza campos adicionales.

## Archivos principales

- `olap/warehouse/raw-contract.json` define las columnas aceptadas.
- `olap/warehouse/schema.sql` crea las tablas y la vista del warehouse.
- `olap/warehouse/generate.py` genera el lote sintético y sus resultados esperados.
- `olap/spark/jobs/load_warehouse.py` transforma y carga el lote.
- `olap/spark/jobs/warehouse_common.py` comparte el contrato y la configuración.
- `olap/spark/jobs/verify_warehouse.py` comprueba los datos desde otra sesión.
- `olap/warehouse/verify.ps1` prepara el entorno y ejecuta carga y verificación.

## Ejecutar la prueba

Abre PowerShell en la raíz del repositorio, con Python 3.11 o posterior y Docker
Desktop activo. Prepara el `.env` raíz desde `.env.example`.
Genera los datos en un directorio nuevo, o usa `--check` si ya existen.

```powershell
python olap/warehouse/generate.py --output test-results/warehouse-control
python olap/warehouse/generate.py --output test-results/warehouse-control --check
./olap/warehouse/verify.ps1
```

La verificación usa Hive Metastore con PostgreSQL y consulta por Spark Thrift Server.
Si ya cargaste los datos, ejecuta `./olap/warehouse/verify.ps1 -VerifyOnly`.
Puedes indicar la ruta de Python con `-Python` si hace falta.
La carga completa falla si el warehouse ya contiene citas.
`-LocalCatalog` permite probar con el catálogo Derby en un volumen separado.

## Acuerdos pendientes

Erik debe confirmar el formato del lote, el manifiesto, la ventana incremental y
la versión de cada cita. `version`, `change_seq` y el extractor aún faltan en main.
Neithan debe confirmar las vigencias del profesional, sus claves y las rutas
compartidas. El catálogo compatible usa la base `metastore_spark35`.

## Estado de las pruebas

La carga remota pasó con Spark 3.5.10, Hive Metastore 3.1.3 y PostgreSQL 16.
La verificación pasó en otra sesión y tras reiniciar los tres servicios, sin recargar.
Spark Thrift Server conservó las citas y los resultados coincidieron con el control.
Las pruebas OLAP todavía se ejecutan por separado de `npm run test:all`.
Hive 4.2.1 fallaba con `Invalid method name: 'get_table'`; el error original sigue en
`test-results/warehouse-remote.log`. Su catálogo `metastore` se conserva separado.
Las pruebas corregidas están en `test-results/catalog-fixed-load.log` y
`test-results/catalog-fixed-restart.log`. La prueba previa con Derby también pasó.
