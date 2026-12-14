from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from terminator.config.profile import data_profile
from terminator.config.schema import ValidationResult
from terminator.data.excel_adapter import ExcelAdapter
from terminator.data.field_pool import FieldPoolExcelAdapter


@runtime_checkable
class DataAdapter(Protocol):
    id: str

    def validate_source(self, path_or_dir: Path) -> ValidationResult:
        ...

    def load(self, path_or_dir: Path) -> tuple[int, Iterable[dict[str, Any]]]:
        ...


ADAPTERS = {adapter.id: adapter for adapter in (ExcelAdapter, FieldPoolExcelAdapter)}


def get_data_adapter(adapter_id: str | None = None, profile: dict[str, Any] | None = None) -> DataAdapter:
    config = profile if profile is not None else data_profile()
    name = adapter_id or config.get("adapter", FieldPoolExcelAdapter.id)
    if name not in ADAPTERS:
        raise ValueError(f"Unknown data adapter: {name}. Registered: {list(ADAPTERS)}")
    return ADAPTERS[name](profile=config)
