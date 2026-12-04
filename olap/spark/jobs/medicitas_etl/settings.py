from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field

DEFAULT_RAW_ROOT = "/data/medicitas/raw"


@dataclass(frozen=True)
class PostgresSource:
    host: str
    database: str
    user: str
    password: str = field(repr=False)
    port: int = 5432

    @property
    def jdbc_url(self) -> str:
        return f"jdbc:postgresql://{self.host}:{self.port}/{self.database}"

    @classmethod
    def appointments_from_env(cls, env: Mapping[str, str] = os.environ) -> PostgresSource:
        return cls(
            host=_required(env, "OLTP_APPOINTMENTS_HOST"),
            database=_required(env, "OLTP_APPOINTMENTS_DB"),
            user=_required(env, "OLTP_READER_USER"),
            password=_required(env, "OLTP_READER_PASSWORD"),
            port=int(env.get("OLTP_PORT", "5432")),
        )

    @classmethod
    def clinics_from_env(cls, env: Mapping[str, str] = os.environ) -> PostgresSource:
        return cls(
            host=_required(env, "OLTP_CLINICS_HOST"),
            database=_required(env, "OLTP_CLINICS_DB"),
            user=_required(env, "OLTP_READER_USER"),
            password=_required(env, "OLTP_READER_PASSWORD"),
            port=int(env.get("OLTP_PORT", "5432")),
        )

    @classmethod
    def users_from_env(cls, env: Mapping[str, str] = os.environ) -> PostgresSource:
        return cls(
            host=_required(env, "OLTP_USERS_HOST"),
            database=_required(env, "OLTP_USERS_DB"),
            user=_required(env, "OLTP_READER_USER"),
            password=_required(env, "OLTP_READER_PASSWORD"),
            port=int(env.get("OLTP_PORT", "5432")),
        )

    @classmethod
    def olap_meta_from_env(cls, env: Mapping[str, str] = os.environ) -> PostgresSource:
        return cls(
            host=env.get("OLAP_META_HOST", "db_olap_meta"),
            database=_required(env, "OLAP_META_DB"),
            user=_required(env, "OLAP_META_USER"),
            password=_required(env, "OLAP_META_PASSWORD"),
            port=int(env.get("OLAP_META_PORT", "5432")),
        )


def raw_root(env: Mapping[str, str] = os.environ) -> str:
    return env.get("OLAP_RAW_ROOT", DEFAULT_RAW_ROOT)


def _required(env: Mapping[str, str], name: str) -> str:
    value = env.get(name)
    if not value:
        raise RuntimeError(f"Missing environment variable {name}")
    return value
