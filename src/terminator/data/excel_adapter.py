from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import Any

from terminator.config.profile import data_profile
from terminator.config.schema import ValidationResult


class ExcelAdapter:
    id = "excel"

    def __init__(self, profile: dict[str, Any] | None = None):
        self._profile = profile or data_profile()
        self._field_aliases = self._profile.get("field_aliases", {})
        self._required_fields = self._profile.get("required_fields", [])
        self._no_empty_fields = self._profile.get("no_empty_fields", [])
        self._field_types = self._profile.get("field_types", {})
        self._field_formats = self._profile.get("field_formats", {})
        self._sheet_name = self._profile.get("sheet_name")
        self._input_glob = self._profile.get("input_glob")

    def validate_source(self, path_or_dir: Path) -> ValidationResult:
        from terminator.data.excel_loader import validate_excel_source

        return validate_excel_source(
            path_or_dir,
            required_fields=self._required_fields,
            field_aliases=self._field_aliases,
            sheet_name=self._sheet_name,
            input_glob=self._input_glob,
            no_empty_fields=self._no_empty_fields,
        )

    def load(
        self,
        path_or_dir: Path,
        report: Any = None,
    ) -> tuple[int, Iterable[dict[str, Any]]]:
        from terminator.data.excel_loader import load_excel_files

        total, records = load_excel_files(
            path_or_dir,
            field_aliases=self._field_aliases,
            field_types=self._field_types,
            sheet_name=self._sheet_name,
            input_glob=self._input_glob,
            field_formats=self._field_formats,
            reviewed_parts=self._profile.get("_reviewed_parts"),
            report=report,
        )
        return total, records
