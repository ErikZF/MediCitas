# Python 3.11 is used instead of 3.13 because PySpark 3.5.x does not support Python 3.13
FROM apache/airflow:slim-3.4.0-python3.11

USER root

ARG POSTGRES_JDBC_VERSION=42.7.5

# Install Java runtime (required for PySpark local mode) and basic process utilities
RUN apt-get update && apt-get install -y --no-install-recommends \
    default-jre-headless \
    procps \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/*

ENV JAVA_HOME=/usr/lib/jvm/default-java
ENV SPARK_CONF_DIR=/opt/spark/conf

# Download PostgreSQL JDBC driver for Spark OLTP extraction
ADD "https://jdbc.postgresql.org/download/postgresql-${POSTGRES_JDBC_VERSION}.jar" \
    "/opt/spark/jars/postgresql-${POSTGRES_JDBC_VERSION}.jar"

RUN chmod 644 "/opt/spark/jars/postgresql-${POSTGRES_JDBC_VERSION}.jar" \
    && mkdir -p /opt/spark/conf /opt/spark/jars /data/medicitas/warehouse \
    && chown -R airflow:root /opt/spark \
    && chmod -R 777 /data/medicitas

USER airflow

# Install PostgreSQL adapter for Airflow metadata DB, PySpark matching Spark Thrift Server, and Postgres provider
RUN pip install --no-cache-dir \
    psycopg2-binary \
    pyspark==3.5.10 \
    apache-airflow-providers-postgres

# Link the PostgreSQL JDBC driver into PySpark's jars directory so spark.read.jdbc works out of the box
RUN PYSPARK_JARS_DIR="$(python -c 'import os, pyspark; print(os.path.join(os.path.dirname(pyspark.__file__), "jars"))')" \
    && ln -sf "/opt/spark/jars/postgresql-${POSTGRES_JDBC_VERSION}.jar" "${PYSPARK_JARS_DIR}/postgresql-${POSTGRES_JDBC_VERSION}.jar"
