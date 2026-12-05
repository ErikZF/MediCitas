from __future__ import annotations

import json
import os
import shutil
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

from pyspark.sql import DataFrame, SparkSession
from pyspark.sql import functions as F

GATE_VIEW = "wh.v_publication_gate"
FACT_TABLE = "wh.fact_appointment"
PARTITION_COLUMN = "scheduled_month"
FACT_KEY = ("clinic_id", "appointment_id")
FACT_REQUIRED = ("clinic_id", "appointment_id", "clinic_key", "professional_key", "service_key",
                 "scheduled_date_key", "status", "source_version", PARTITION_COLUMN)
FACT_REFERENCES = {
    "clinic_key": ("wh.dim_clinic", "clinic_key"),
    "professional_key": ("wh.dim_professional", "professional_key"),
    "service_key": ("wh.dim_service", "service_key"),
    "scheduled_date_key": ("wh.dim_date", "date_key"),
    "created_date_key": ("wh.dim_date", "date_key"),
}
UNFINISHED = ("staged", "publishing")


class PublicationError(RuntimeError):
    pass


@dataclass
class Target:
    table: str
    location: str
    expected_rows: int
    partition: str | None = None
    previous_location: str | None = None
    published: bool = False


@dataclass
class Publication:
    publication_id: str
    batch_id: str
    status: str
    created_at: str
    targets: list[Target] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: dict) -> Publication:
        return cls(**{**data, "targets": [Target(**target) for target in data["targets"]]})


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def local_path(uri: str) -> Path:
    parsed = urlparse(uri)
    return Path(parsed.path if parsed.scheme in ("", "file") else uri)


class PublicationLog:
    def __init__(self, root: str | Path) -> None:
        self._root = Path(root)

    def save(self, publication: Publication) -> None:
        self._root.mkdir(parents=True, exist_ok=True)
        path = self._root / f"{publication.publication_id}.json"
        temporary = path.with_name(f".{path.name}.tmp")
        with open(temporary, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(asdict(publication), indent=2))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)

    def all(self) -> list[Publication]:
        if not self._root.is_dir():
            return []
        found = [Publication.from_dict(json.loads(p.read_text(encoding="utf-8"))) for p in self._root.glob("*.json")]
        return sorted(found, key=lambda publication: (publication.created_at, publication.publication_id))

    def unfinished(self) -> Publication | None:
        pending = [publication for publication in self.all() if publication.status in UNFINISHED]
        return pending[-1] if pending else None


def close_gate(spark: SparkSession, publication_id: str) -> None:
    spark.sql(
        f"CREATE OR REPLACE VIEW {GATE_VIEW} AS SELECT CAST(raise_error("
        f"'Warehouse publication {publication_id} in progress, retry when it completes') AS BOOLEAN) AS is_open"
    )


def open_gate(spark: SparkSession) -> None:
    spark.sql(f"CREATE OR REPLACE VIEW {GATE_VIEW} AS SELECT true AS is_open")


def gate_is_open(spark: SparkSession) -> bool:
    try:
        return bool(spark.table(GATE_VIEW).first().is_open)
    except Exception:
        return False


class WarehousePublisher:
    def __init__(
        self,
        spark: SparkSession,
        warehouse_dir: str | Path,
        clock: Callable[[], datetime] = _utc_now,
        before_target: Callable[[Target], None] | None = None,
    ) -> None:
        self._spark = spark
        root = local_path(str(warehouse_dir))
        self._staging = root / "_staging"
        self._log = PublicationLog(root / "_publications")
        self._clock = clock
        self._before_target = before_target

    @property
    def log(self) -> PublicationLog:
        return self._log

    def stage(self, batch_id: str, tables: Mapping[str, DataFrame], facts: DataFrame,
              affected_months: Sequence[str]) -> Publication:
        now = self._clock()
        publication_id = f"pub-{now:%Y%m%dT%H%M%S}-{uuid.uuid4().hex[:8]}"
        root = self._staging / publication_id
        try:
            targets = [self._stage_table(name, frame, root) for name, frame in tables.items()]
            targets += self._stage_facts(facts, affected_months, root)
            self._validate(targets, affected_months)
        except BaseException:
            shutil.rmtree(root, ignore_errors=True)
            raise
        publication = Publication(publication_id, batch_id, "staged", now.isoformat(), targets)
        self._log.save(publication)
        return publication

    def publish(self, publication: Publication) -> Publication:
        publication.status = "publishing"
        self._log.save(publication)
        close_gate(self._spark, publication.publication_id)
        for target in publication.targets:
            if target.published:
                continue
            if self._before_target:
                self._before_target(target)
            if target.previous_location is None:
                target.previous_location = self._current_location(target) or ""
                self._log.save(publication)
            self._point(target, target.location)
            target.published = True
            self._log.save(publication)
        self._verify(publication)
        publication.status = "completed"
        self._log.save(publication)
        open_gate(self._spark)
        self._prune()
        return publication

    def recover(self) -> Publication | None:
        publication = self._log.unfinished()
        if publication is None:
            if not gate_is_open(self._spark):
                open_gate(self._spark)
            return None
        if all(local_path(target.location).is_dir() for target in publication.targets):
            return self.publish(publication)
        return self._roll_back(publication)

    def _roll_back(self, publication: Publication) -> Publication:
        for target in publication.targets:
            if target.published and target.previous_location:
                self._point(target, target.previous_location)
                target.published = False
        publication.status = "rolled_back"
        self._log.save(publication)
        open_gate(self._spark)
        return publication

    def _stage_table(self, name: str, frame: DataFrame, root: Path) -> Target:
        location = root / name.split(".")[-1]
        frame.select(*self._spark.table(name).columns).write.parquet(str(location))
        return Target(name, str(location), self._spark.read.parquet(str(location)).count())

    def _stage_facts(self, facts: DataFrame, affected_months: Sequence[str], root: Path) -> list[Target]:
        location = root / "fact_appointment"
        facts.select(*self._spark.table(FACT_TABLE).columns).write.partitionBy(PARTITION_COLUMN).parquet(str(location))
        staged = self._read_staged_facts(location)
        counts = {row[PARTITION_COLUMN]: row["count"] for row in staged.groupBy(PARTITION_COLUMN).count().collect()}
        unexpected = set(counts) - set(affected_months)
        if unexpected:
            raise PublicationError(f"Staged fact rows outside the affected partitions: {sorted(unexpected)}")
        targets = []
        for month in affected_months:
            month_dir = location / f"{PARTITION_COLUMN}={month}"
            month_dir.mkdir(parents=True, exist_ok=True)
            targets.append(Target(FACT_TABLE, str(month_dir), int(counts.get(month, 0)), partition=month))
        return targets

    def _validate(self, targets: Sequence[Target], affected_months: Sequence[str]) -> None:
        staged = {target.table: target for target in targets if target.partition is None}
        fact_dirs = [Path(target.location) for target in targets if target.partition is not None]
        facts = self._read_staged_facts(fact_dirs[0].parent) if fact_dirs else self._empty_facts()

        duplicated = facts.groupBy(*FACT_KEY).count().where("count > 1").limit(1).count()
        if duplicated:
            raise PublicationError("Staged facts repeat an appointment")
        missing = facts.where(" OR ".join(f"{name} IS NULL" for name in FACT_REQUIRED)).limit(1).count()
        if missing:
            raise PublicationError("Staged facts have empty required fields")
        for column, (table, key) in FACT_REFERENCES.items():
            dimension = self._spark.read.parquet(staged[table].location) if table in staged else self._spark.table(table)
            orphans = facts.where(F.col(column).isNotNull()).join(
                dimension.select(F.col(key).alias(column)), column, "left_anti").limit(1).count()
            if orphans:
                raise PublicationError(f"Staged facts reference a {column} missing from {table}")
        elsewhere = self._spark.table(FACT_TABLE).where(~F.col(PARTITION_COLUMN).isin(*affected_months))
        if elsewhere.join(facts.select(*FACT_KEY), list(FACT_KEY), "left_semi").limit(1).count():
            raise PublicationError("A staged appointment is still published in an unaffected partition")

    def _read_staged_facts(self, location: Path) -> DataFrame:
        if not any(location.rglob("*.parquet")):
            return self._empty_facts()
        return self._spark.read.schema(self._spark.table(FACT_TABLE).schema).parquet(str(location))

    def _empty_facts(self) -> DataFrame:
        return self._spark.createDataFrame([], self._spark.table(FACT_TABLE).schema)

    def _current_location(self, target: Target) -> str | None:
        statement = f"DESCRIBE TABLE EXTENDED {target.table}"
        if target.partition is not None:
            if not self._partition_exists(target.partition):
                return None
            statement += f" PARTITION ({PARTITION_COLUMN} = '{target.partition}')"
        for row in self._spark.sql(statement).collect():
            if row[0] == "Location":
                return row[1]
        return None

    def _partition_exists(self, month: str) -> bool:
        partitions = {row[0] for row in self._spark.sql(f"SHOW PARTITIONS {FACT_TABLE}").collect()}
        return f"{PARTITION_COLUMN}={month}" in partitions

    def _point(self, target: Target, location: str) -> None:
        if target.partition is None:
            self._spark.sql(f"ALTER TABLE {target.table} SET LOCATION '{location}'")
        elif self._partition_exists(target.partition):
            self._spark.sql(f"ALTER TABLE {target.table} PARTITION ({PARTITION_COLUMN} = '{target.partition}') "
                            f"SET LOCATION '{location}'")
        else:
            self._spark.sql(f"ALTER TABLE {target.table} ADD IF NOT EXISTS PARTITION "
                            f"({PARTITION_COLUMN} = '{target.partition}') LOCATION '{location}'")

    def _verify(self, publication: Publication) -> None:
        for target in publication.targets:
            frame = self._spark.table(target.table)
            if target.partition is not None:
                frame = frame.where(F.col(PARTITION_COLUMN) == target.partition)
            if frame.count() != target.expected_rows:
                raise PublicationError(f"Published {target.table} {target.partition or ''} does not match its staged rows")

    def _prune(self) -> None:
        completed = [p for p in self._log.all() if p.status == "completed"]
        current: dict[tuple[str, str | None], str] = {}
        for publication in completed:
            for target in publication.targets:
                current[(target.table, target.partition)] = target.location
        keep = {local_path(location) for location in current.values()}
        if completed:
            keep |= {local_path(t.previous_location) for t in completed[-1].targets if t.previous_location}
        unfinished = {p.publication_id for p in self._log.all() if p.status in UNFINISHED}
        if not self._staging.is_dir():
            return
        for publication_dir in self._staging.iterdir():
            if publication_dir.name in unfinished:
                continue
            for table_dir in list(publication_dir.iterdir()):
                candidates = [table_dir] if table_dir.name != "fact_appointment" else list(table_dir.iterdir())
                for candidate in candidates:
                    if candidate.is_dir() and candidate not in keep:
                        shutil.rmtree(candidate, ignore_errors=True)
                if table_dir.is_dir() and not any(table_dir.iterdir()):
                    table_dir.rmdir()
            if not any(publication_dir.iterdir()):
                publication_dir.rmdir()
