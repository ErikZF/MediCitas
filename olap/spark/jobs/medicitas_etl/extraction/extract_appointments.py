from __future__ import annotations

from typing import Any, Protocol

from pyspark.sql import DataFrame

from medicitas_etl.extraction.appointment_schema import conform
from medicitas_etl.extraction.window import ExtractionWindow


class CutProvider(Protocol):
    def freeze_cut(self) -> int: ...


class AppointmentReader(Protocol):
    def read(self, window: ExtractionWindow) -> DataFrame: ...


class BatchWriter(Protocol):
    def write(self, frame: DataFrame, window: ExtractionWindow) -> dict[str, Any]: ...


class BatchRegistry(Protocol):
    def checkpoint(self) -> int: ...

    def register(self, manifest: dict[str, Any], run_id: str | None) -> None: ...


def extract_appointments(
    cut: CutProvider,
    reader: AppointmentReader,
    writer: BatchWriter,
    registry: BatchRegistry,
    after: int | None = None,
    run_id: str | None = None,
) -> dict[str, Any] | None:
    start = registry.checkpoint() if after is None else after
    window = ExtractionWindow(after=start, cut=cut.freeze_cut())
    if window.is_empty:
        return None
    manifest = writer.write(conform(reader.read(window)), window)
    registry.register(manifest, run_id)
    return manifest
