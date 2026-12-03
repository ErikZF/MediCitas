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


def extract_appointments(after: int, cut: CutProvider, reader: AppointmentReader, writer: BatchWriter) -> dict[str, Any] | None:
    window = ExtractionWindow(after=after, cut=cut.freeze_cut())
    if window.is_empty:
        return None
    return writer.write(conform(reader.read(window)), window)
