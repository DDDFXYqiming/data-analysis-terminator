from __future__ import annotations

import numbers
from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, BinaryIO

import pandas as pd

from terminator.config.schema import ValidationResult
from terminator.logger import get_logger

logger = get_logger()
ARCHIVE_PARTS = "part-*.csv"
_TEXT_TYPES = frozenset(("keyword", "string", "text"))
_EMPTY_STRING_ONLY = {"keep_default_na": False, "na_values": [""]}


@dataclass(frozen=True)
class ReviewedParts:
    total: int


def _engine() -> str | None:
    try:
        import python_calamine  # noqa: F401
    except ImportError:
        return None
    return "calamine"


def read_sheet(path: Path | BinaryIO, *, sheet_name=0, engine=None, suffix: str | None = None, **kwargs) -> pd.DataFrame:
    if isinstance(path, Path):
        suffix = path.suffix.lower()
    elif suffix is None:
        raise ValueError("读取上传文件时需要指定文件格式")
    if suffix == ".csv":
        return pd.read_csv(path, encoding="utf-8-sig", **kwargs)
    return pd.read_excel(path, sheet_name=sheet_name, engine=engine, **kwargs)


def _clean_datetime_string(val: Any) -> Any:
    if pd.isna(val):
        return val
    s = str(val).strip()
    while s.endswith(":"):
        s = s[:-1]
    return s


def _archive_options(path: Path, pattern: str | None) -> dict[str, Any]:
    return _EMPTY_STRING_ONLY if path.is_dir() and pattern == ARCHIVE_PARTS else {}


def _text_columns(field_aliases, field_types, types=_TEXT_TYPES):
    text = {name for name, kind in field_types.items() if kind in types}
    return (text - field_aliases.keys()) | {source for source, target in field_aliases.items() if target in text}


def _literal_text(value):
    # Pandas applies its NA vocabulary to strings even with dtype=str and,
    # for Excel, after conversion. Wrap only declared text as parser-opaque
    # bytes, then unwrap before validation or export. Never change NA handling
    # for other columns, including undeclared columns in a partial schema.
    return None if pd.isna(value) or value == "" else str(value).encode("utf-8")


def _read_import_sheet(path, text_columns, list_columns, options, **kwargs):
    if options:
        return read_sheet(path, dtype=dict.fromkeys(text_columns | list_columns, str) or None,
                          **options, **kwargs)
    frame = read_sheet(path, converters=dict.fromkeys(text_columns, _literal_text) or None,
                       dtype=dict.fromkeys(list_columns, str) or None, **kwargs)
    for name in text_columns.intersection(frame.columns):
        frame[name] = frame[name].map(lambda value: value.decode("utf-8") if isinstance(value, bytes) else value)
    return frame


def _excel_files(path: Path, input_glob: str | None) -> list[Path]:
    if path.is_file():
        return [path]
    if input_glob == ARCHIVE_PARTS:
        return sorted(f for f in path.glob(input_glob) if f.is_file())
    patterns = (input_glob,) if input_glob else ("*.xlsx", "*.xlsm")
    return [
        file for pattern in patterns for file in sorted(path.glob(pattern))
        if file.is_file() and file.suffix.lower() in {".xlsx", ".xlsm"} and not file.name.startswith("~$")
    ]


class ConversionReport:
    def __init__(self) -> None:
        self.by_field: dict[str, dict[str, int]] = {}
        self.examples: list[dict[str, Any]] = []

    def note(self, field: str, reason: str, *, row: int | None = None) -> None:
        bucket = self.by_field.setdefault(field, {})
        bucket[reason] = bucket.get(reason, 0) + 1
        if len(self.examples) < 5:
            self.examples.append({"field": field, "row": row, "reason": reason})

    @property
    def has_issues(self) -> bool:
        return bool(self.by_field)

    def summary(self) -> dict[str, Any]:
        """给接口/日志用的摘要。总数单独算，方便前端直接显示。"""
        total = sum(sum(reasons.values()) for reasons in self.by_field.values())
        return {
            "total": total,
            "byField": {k: dict(v) for k, v in self.by_field.items()},
            "examples": list(self.examples),
            "message": self._message(),
        }

    def _message(self) -> str:
        if not self.by_field:
            return ""
        parts = []
        for field, reasons in self.by_field.items():
            count = sum(reasons.values())
            detail = "、".join(f"{reason} {n} 处" for reason, n in reasons.items())
            parts.append(f"「{field}」有 {count} 个值转不过去（{detail}）")
        return "；".join(parts)


def _blank_count(column: pd.Series) -> int:
    missing = column.isna()
    try:
        blank_str = column.astype("string").str.strip() == ""
    except Exception:
        blank_str = None
    if blank_str is None:
        return int(missing.sum())
    return int((missing | blank_str.fillna(False)).sum())


def validate_excel_source(
    path: Path,
    required_fields: list[str],
    field_aliases: dict[str, str],
    sheet_name: str | None = None,
    input_glob: str | None = None,
    no_empty_fields: Collection[str] | None = None,
    sample_rows: int = 200,
    *,
    field_types: dict[str, str] | None = None,
) -> ValidationResult:
    errors: list[str] = []
    warnings: list[str] = []

    if not path.exists():
        return ValidationResult(ok=False, errors=[f"Path not found: {path}"])

    files = _excel_files(path, input_glob)
    if not files:
        return ValidationResult(ok=False, errors=[f"No Excel files matching {input_glob or '*.xlsx/*.xlsm'} in {path}"])

    empty_hits: dict[str, int] = {}
    scanned_rows = 0

    try:
        rows = max(1, sample_rows) if no_empty_fields else 1
        df = _read_import_sheet(files[0], _text_columns(field_aliases, field_types or {}), set(),
                                _archive_options(path, input_glob), sheet_name=sheet_name or 0, nrows=rows,
                                engine=_engine())
        scanned_rows = len(df)
        columns = set(df.columns)

        reverse_aliases = {v: k for k, v in field_aliases.items()}

        for field in required_fields:
            original = reverse_aliases.get(field, field)
            if original not in columns and field not in columns:
                label = f"{original}（{field}）" if original != field else field
                errors.append(f"缺少必填列「{label}」，请补上该列或重新映射表头")

        for field in (no_empty_fields or ()):
            original = reverse_aliases.get(field, field)
            actual = field if field in columns else original
            if actual not in columns:
                continue
            blank = _blank_count(df[actual])
            if blank:
                empty_hits[str(field)] = blank

    except Exception as e:
        errors.append(f"Failed to read Excel: {e}")

    for field, blank in empty_hits.items():
        errors.append(
            f"字段「{field}」被设为不许为空，但在前 {scanned_rows} 行里有 {blank} 个空单元格"
        )

    return ValidationResult(
        ok=len(errors) == 0,
        errors=errors,
        warnings=warnings,
        details={"files": [str(f) for f in files]},
    )


def counted_frames(
    files: list[Path], sheet_name: str | None, read: Callable[[Path], pd.DataFrame],
) -> tuple[int, Iterable[pd.DataFrame]]:
    if len(files) == 1:
        frame = read(files[0])
        return len(frame), iter([frame])
    total = sum(len(read_sheet(path, sheet_name=sheet_name or 0, usecols=[0], engine=_engine())) for path in files)
    return total, map(read, files)


def load_excel_files(
    path: Path,
    field_aliases: dict[str, str],
    field_types: dict[str, str],
    sheet_name: str | None = None,
    input_glob: str | None = None,
    field_formats: dict[str, str] | None = None,
    report: ConversionReport | None = None,
    reviewed_parts: ReviewedParts | None = None,
    reviewed_rows=None,
) -> tuple[int, Iterable[dict[str, Any]]]:
    formats = field_formats or {}
    from terminator.data.field_pool import ReviewedRows

    files = _excel_files(path, input_glob)

    text_columns = _text_columns(field_aliases, field_types)
    list_columns = _text_columns(field_aliases, field_types, {"string_list"})

    options = _archive_options(path, input_glob)

    def read(path: Path) -> pd.DataFrame:
        logger.info(f"Loading {path}")
        return _read_import_sheet(path, text_columns, list_columns, options,
                                  sheet_name=sheet_name or 0, engine=_engine())

    if isinstance(reviewed_rows, ReviewedRows):
        total = reviewed_rows.total
        field_aliases = {}
        options = _EMPTY_STRING_ONLY
        read_dtype = dict.fromkeys(_text_columns({}, field_types, _TEXT_TYPES | {"string_list"}), str) or None

        def stream_frames():
            reviewed_rows.stream.seek(0)
            with pd.read_csv(reviewed_rows.stream, header=None, names=reviewed_rows.columns, dtype=read_dtype,
                             chunksize=10000, **options) as chunks:
                for frame in chunks:
                    yield frame.reset_index(drop=True)
        frames = stream_frames()
    elif options and isinstance(reviewed_parts, ReviewedParts):
        total, frames = reviewed_parts.total, map(read, files)
    else:
        total, frames = counted_frames(files, sheet_name, read)

    def iter_records() -> Iterable[dict[str, Any]]:
        row_offset = 0
        for df in frames:
            if field_aliases:
                df = df.rename(columns=field_aliases)
            if not df.columns.is_unique:
                raise ValueError("映射后的列名重复，请检查表头映射")

            for field, type_name in field_types.items():
                if field not in df.columns or type_name not in ("date", "datetime", "string_list", "number"):
                    continue
                before = df[field].notna() if report is not None else None

                if type_name in ("datetime", "date"):
                    df[field] = df[field].apply(_clean_datetime_string)
                    fmt = formats.get(field)
                    if fmt:
                        df[field] = pd.to_datetime(df[field], format=fmt, errors="coerce")
                    else:
                        df[field] = pd.to_datetime(df[field], format="mixed", errors="coerce")
                elif type_name == "string_list":
                    df[field] = df[field].apply(
                        lambda x: [s.strip() for s in str(x).split(",")] if pd.notna(x) else []
                    )
                elif type_name == "number":
                    df[field] = pd.to_numeric(df[field], errors="coerce")

                if report is not None and before is not None:
                    lost = before & df[field].isna()
                    if lost.any():
                        reason = {
                            "datetime": "不是合法日期",
                            "date": "不是合法日期",
                            "number": "不是合法数字",
                        }.get(type_name, "转换失败")
                        for pos in lost[lost].index:
                            report.note(field, reason, row=row_offset + int(pos) + 2)

            row_offset += len(df)
            columns = tuple(df.columns)
            matrix = df.values
            if (isinstance(reviewed_rows, ReviewedRows) and matrix.dtype.kind == "O"
                    and all(field_types.get(col) in {"keyword", "string", "text", "number"} for col in columns)):
                for values in df.to_numpy(dtype=object, na_value=None).tolist():
                    yield dict(zip(columns, values))
                continue
            rows = df.itertuples(index=False, name=None) if matrix.dtype.kind == "M" else matrix
            for values in rows:
                record: dict[str, Any] = {}
                for col, val in zip(columns, values):
                    if type(val) is str or isinstance(val, list):
                        record[col] = val
                    elif pd.isna(val):
                        record[col] = None
                    elif (options and field_types.get(col) == "integer"
                          and isinstance(val, numbers.Real) and float(val).is_integer()):
                        record[col] = int(val)
                    elif isinstance(val, datetime):
                        if field_types.get(col) == "date":
                            record[col] = val.date().isoformat()
                        else:
                            record[col] = val.isoformat()
                    else:
                        record[col] = val if isinstance(val, numbers.Number) else str(val)
                yield record

    return total, iter_records()

