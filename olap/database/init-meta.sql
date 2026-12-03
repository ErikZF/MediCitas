-- Metadata databases for the OLAP stack (strictly metadata, no OLTP or warehouse data).
-- Executed automatically by the PostgreSQL entrypoint on first initialization.

-- Keep the Hive 3 catalog separate from any existing Hive 4 schema.
SELECT 'CREATE DATABASE metastore_spark35'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'metastore_spark35')\gexec

SELECT 'CREATE DATABASE airflow'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'airflow')\gexec

SELECT 'CREATE DATABASE superset'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'superset')\gexec
