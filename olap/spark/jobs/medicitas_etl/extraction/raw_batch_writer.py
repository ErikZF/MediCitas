from __future__ import annotations

import json
import os
import shutil
import uuid
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pyspark.sql import DataFrame

from medicitas_etl.extraction.window import ExtractionWindow

MANIFEST_NAME = "manifest.json"
SUCCESS_MARKER = "_SUCCESS"
STAGING_DIR = "_tmp"


class BatchValidationError(RuntimeError):
    pass


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def is_complete_batch(batch_dir: Path) -> bool:
    return (batch_dir / MANIFEST_NAME).is_file() and (batch_dir / SUCCESS_MARKER).is_file()


def read_manifest(batch_dir: Path) -> dict[str, Any]:
    return json.loads((batch_dir / MANIFEST_NAME).read_text(encoding="utf-8"))


class RawBatchWriter:
    def __init__(self, root: str | Path, dataset: str, source_table: str, clock: Callable[[], datetime] = _utc_now) -> None:
        self._root = Path(root)
        self._dataset = dataset
        self._source_table = source_table
        self._clock = clock

    def batch_dir(self, window: ExtractionWindow) -> Path:
        return self._root / self._dataset / window.batch_id

    def staging_root(self) -> Path:
        return self._root / self._dataset / STAGING_DIR

    def write(self, frame: DataFrame, window: ExtractionWindow) -> dict[str, Any]:
        final_dir = self.batch_dir(window)
        if is_complete_batch(final_dir):
            return read_manifest(final_dir)

        staging = self.staging_root() / f"{window.batch_id}.{uuid.uuid4().hex[:12]}"
        try:
            manifest = self._stage(frame, window, staging)
            _publish(staging, final_dir)
        except BaseException:
            shutil.rmtree(staging, ignore_errors=True)
            raise
        finally:
            _remove_if_empty(self.staging_root())
        return manifest

    def _stage(self, frame: DataFrame, window: ExtractionWindow, staging: Path) -> dict[str, Any]:
        data_dir = staging / "data"
        frame.write.mode("errorifexists").parquet(str(data_dir))

        persisted = frame.sparkSession.read.parquet(str(data_dir))
        if persisted.schema.simpleString() != frame.schema.simpleString():
            raise BatchValidationError(f"Persisted schema differs from the extracted one in {window.batch_id}")
        row_count = persisted.count()

        manifest = {
            "batch_id": window.batch_id,
            "dataset": self._dataset,
            "source_table": self._source_table,
            "window": {"after_change_seq": window.after, "cut_change_seq": window.cut},
            "initial_load": window.is_initial_load,
            "row_count": row_count,
            "schema": frame.schema.jsonValue(),
            "extracted_at": self._clock().isoformat(),
            "status": "complete",
        }
        _write_durably(staging / MANIFEST_NAME, json.dumps(manifest, indent=2))
        _write_durably(staging / SUCCESS_MARKER, "")
        return manifest


def _publish(staging: Path, final_dir: Path) -> None:
    if final_dir.exists():
        shutil.rmtree(final_dir)
    os.rename(staging, final_dir)


def _remove_if_empty(directory: Path) -> None:
    try:
        directory.rmdir()
    except OSError:
        pass


def _write_durably(path: Path, content: str) -> None:
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(content)
        handle.flush()
        os.fsync(handle.fileno())
