FROM apache/hive:3.1.3

USER root

ARG POSTGRES_JDBC_VERSION=42.7.5

# Official apache/hive images do not bundle the PostgreSQL JDBC driver
ADD "https://jdbc.postgresql.org/download/postgresql-${POSTGRES_JDBC_VERSION}.jar" \
    "/opt/hive/lib/postgresql-${POSTGRES_JDBC_VERSION}.jar"

COPY start-metastore.sh /opt/hive/start-metastore.sh

RUN chmod 644 "/opt/hive/lib/postgresql-${POSTGRES_JDBC_VERSION}.jar" \
    && sed -i 's/\r$//' /opt/hive/start-metastore.sh \
    && mkdir -p /data/medicitas/warehouse \
    && chmod -R 777 /data/medicitas

USER hive

ENTRYPOINT ["bash", "/opt/hive/start-metastore.sh"]
