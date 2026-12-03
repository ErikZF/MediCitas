FROM apache/superset:latest

USER root

# Install PostgreSQL driver (for Superset metadata DB) and PyHive (for Spark Thrift Server)
# Supports both modern uv/.venv Superset images and older pip-based images
RUN if [ -d /app/.venv ]; then \
        uv pip install --python /app/.venv/bin/python \
            psycopg2-binary \
            "pyhive[hive_pure_sasl]" \
            thrift; \
    else \
        pip install --no-cache-dir \
            psycopg2-binary \
            "pyhive[hive_pure_sasl]" \
            thrift; \
    fi

USER superset
