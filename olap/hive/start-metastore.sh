#!/bin/bash
set -euo pipefail

# Shared warehouse volume is written by Airflow (uid 50000) and read by Spark Thrift Server (root).
umask 000

export HIVE_CONF_DIR="${HIVE_HOME}/conf"
export HADOOP_CLIENT_OPTS="${HADOOP_CLIENT_OPTS:-} ${SERVICE_OPTS:-}"

# Hive's image entrypoint runs initSchema on every start. Check the persistent
# catalog first so restarting the service preserves an initialized schema.
if ! "${HIVE_HOME}/bin/schematool" -dbType "${DB_DRIVER}" -info; then
    "${HIVE_HOME}/bin/schematool" -dbType "${DB_DRIVER}" -initSchema
fi

exec "${HIVE_HOME}/bin/hive" --skiphadoopversion --skiphbasecp --service metastore
