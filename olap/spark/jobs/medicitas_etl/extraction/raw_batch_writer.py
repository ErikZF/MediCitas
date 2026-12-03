from __future__ import annotations

import json
import os
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pyspark.sql import DataFrame

from medicitas_etl.extraction.window import ExtractionWindow

MANIFEST_NAME = "manifest.json"


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class RawBatchWriter:
    def __init__(self, root: str | Path, dataset: str, source_table: str, clock: Callable[[], datetime] = _utc_now) -> None:
        self._root = Path(root)
        self._dataset = dataset
        self._source_table = source_table
        self._clock = clock

    def batch_dir(self, window: ExtractionWindow) -> Path:
        return self._root / self._dataset / window.batch_id

    def write(self, frame: DataFrame, window: ExtractionWindow) -> dict[str, Any]:
        batch_dir = self.batch_dir(window)
        manifest_path = batch_dir / MANIFEST_NAME
        manifest_path.unlink(missing_ok=True)

        data_dir = batch_dir / "data"
        frame.write.mode("overwrite").parquet(str(data_dir))
        row_count = frame.sparkSession.read.parquet(str(data_dir)).count()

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
        _write_atomically(manifest_path, json.dumps(manifest, indent=2))
        return manifest


def _write_atomically(path: Path, content: str) -> None:
    temporary = path.with_name(f".{path.name}.tmp")
    with open(temporary, "w", encoding="utf-8") as handle:
        handle.write(content)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, path)
