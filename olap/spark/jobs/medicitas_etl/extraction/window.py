from __future__ import annotations

from dataclasses import dataclass

_BIGINT_DIGITS = 19


@dataclass(frozen=True)
class ExtractionWindow:
    after: int
    cut: int

    def __post_init__(self) -> None:
        if self.after < 0:
            raise ValueError(f"after must be >= 0, got {self.after}")
        if self.cut < self.after:
            raise ValueError(f"cut {self.cut} is behind the checkpoint {self.after}")

    @property
    def is_empty(self) -> bool:
        return self.cut == self.after

    @property
    def is_initial_load(self) -> bool:
        return self.after == 0

    @property
    def batch_id(self) -> str:
        return f"{self.after:0{_BIGINT_DIGITS}d}-{self.cut:0{_BIGINT_DIGITS}d}"
