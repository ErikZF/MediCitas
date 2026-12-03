import os

# Core security and metadata DB settings (read from container environment)
SECRET_KEY = os.environ["SUPERSET_SECRET_KEY"]
SQLALCHEMY_DATABASE_URI = os.environ["SQLALCHEMY_DATABASE_URI"]

# Behind local port mapping / reverse proxy
ENABLE_PROXY_FIX = True

# Allow SQL Lab and dashboard queries against Spark Thrift Server
FEATURE_FLAGS = {
    "EMBEDDED_SUPERSET": False,
}

# Reasonable default query timeout for Spark SQL over Parquet
SQLLAB_TIMEOUT = 120
SUPERSET_WEBSERVER_TIMEOUT = 120
