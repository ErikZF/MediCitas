FROM apache/hive:4.2.1

USER root

ARG POSTGRES_JDBC_VERSION=42.7.5

# Official apache/hive images do not bundle the PostgreSQL JDBC driver
ADD "https://jdbc.postgresql.org/download/postgresql-${POSTGRES_JDBC_VERSION}.jar" \
    "/opt/hive/lib/postgresql-${POSTGRES_JDBC_VERSION}.jar"

RUN chmod 644 "/opt/hive/lib/postgresql-${POSTGRES_JDBC_VERSION}.jar" \
    && mkdir -p /data/medicitas/warehouse \
    && chmod -R 777 /data/medicitas

USER hive
