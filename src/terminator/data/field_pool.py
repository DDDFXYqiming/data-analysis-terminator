from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal, TextIO, get_args

from terminator.config.schema import ValidationResult

NUMERIC_TYPES = ("number", "integer", "float")
PoolFieldType = Literal[
    "string", "keyword", "text", "number", "integer", "float",
    "datetime", "date", "boolean", "string_list", "empty",
]
POOL_FIELD_TYPES = get_args(PoolFieldType)
FIELD_TYPES = tuple(kind for kind in POOL_FIELD_TYPES if kind != "empty")


def check_field_names(names: list[str]) -> None:
    seen = set()
    for i, name in enumerate(names, 1):
        if not isinstance(name, str) or not name.strip():
            raise ValueError(f"第 {i} 列的字段名为空")
        if "\x00" in name:
            raise ValueError(f"第 {i} 列的字段名含有空字符，请检查表头或编码")
        if name.strip() in seen:
            raise ValueError(f"重复字段名：{name}")
        seen.add(name.strip())


def selected_fields(data: dict[str, Any]) -> list[str]:
    names = data.get("required_fields")
    if not isinstance(names, list) or not names:
        raise ValueError("字段池必须至少选择一列")
    check_field_names(names)
    fields = set(names)
    types = data.get("field_types")
    if types is not None:
        if not isinstance(types, dict) or not fields <= types.keys() or any(v not in POOL_FIELD_TYPES for v in types.values()):
            raise ValueError("字段池 field_types 与所选列不符")

    roles = data.get("field_roles")
    if roles is not None:
        if not isinstance(roles, dict) or not fields <= roles.keys() or any(v not in ("display", "calculate") for v in roles.values()):
            raise ValueError("字段池 field_roles 与所选列不符")

    aliases = data.get("field_aliases")
    if aliases is not None:
        if not isinstance(aliases, dict) or not all(isinstance(v, str) for v in aliases.values()):
            raise ValueError("字段池别名与所选列不符")
        if not fields <= set(aliases.values()):
            raise ValueError("字段池别名与所选列不符")
        check_field_names(list(aliases))
    return names


def _typed_value(value: Any, kind: str, zone: str) -> Any:
    from terminator.analysis.portable.definition import decimal_value, input_datetime, instant
    from terminator.data.excel_loader import _clean_datetime_string

    if value is None or not str(value).strip():
        return None
    if kind in ("date", "datetime"):
        text = input_datetime(_clean_datetime_string(value))
        if kind == "date":
            instant(text)
            return text[:10]
        return instant(text, zone).isoformat(timespec="milliseconds") + "Z"
    number = decimal_value(str(value).strip())
    if kind == "integer":
        if number % 1 or not -2147483648 <= number <= 2147483647:
            raise ValueError("需要 32 位整数")
        return int(number)
    return number


@dataclass(frozen=True)
class ReviewedRows:
    stream: TextIO
    columns: list[str]
    total: int

    def frames(self, fields):
        import pandas as pd

        self.stream.seek(0)
        with pd.read_csv(self.stream, names=self.columns, header=None, dtype=object,
                         keep_default_na=False, chunksize=10000) as chunks:
            for frame in chunks:
                yield frame.loc[:, fields]


class FieldPoolExcelAdapter:
    id = "field_pool"

    def __init__(self, profile: dict[str, Any]):
        self.data = profile

    def _files(self, path: Path) -> list[Path]:
        from terminator.data.excel_loader import _excel_files

        files = _excel_files(path, self.data.get("input_glob"))
        if not files:
            raise ValueError(f"找不到 Excel 文件：{path}")
        return files

    def _read(self, path: Path, fields: list[str], *, header_only: bool = False):
        from terminator.data.excel_loader import _engine, read_sheet

        options = dict(sheet_name=self.data.get("sheet_name") or 0, engine=_engine(),
                       header=None, dtype=object, keep_default_na=False)
        header = read_sheet(path, **options, nrows=1)
        names = [] if header.empty else [str(v) for v in header.iloc[0]]
        check_field_names(names)
        aliases = self.data.get("field_aliases") or {}
        mapped = [aliases.get(name, name) for name in names]
        check_field_names(mapped)
        missing = [name for name in fields if name not in mapped]
        if missing:
            raise ValueError(f"{path.name} 缺少所选列：{', '.join(missing)}")
        if header_only:
            return
        positions = {name: index for index, name in enumerate(mapped)}
        indices = sorted(positions[name] for name in fields)
        frame = read_sheet(path, **options, usecols=indices)
        frame.columns = [mapped[i] for i in indices]
        return frame.iloc[1:].loc[:, fields]

    def validate_source(self, path_or_dir: Path) -> ValidationResult:
        try:
            fields = selected_fields(self.data)
            reviewed = self.data.get("_reviewed_rows")
            if isinstance(reviewed, ReviewedRows):
                check_field_names(reviewed.columns)
                if set(fields) - set(reviewed.columns):
                    raise ValueError("预检结果缺少已选字段")
                return ValidationResult(ok=True)
            for path in self._files(path_or_dir):
                self._read(path, fields, header_only=True)
        except Exception as exc:
            return ValidationResult(ok=False, errors=[str(exc)])
        return ValidationResult(ok=True)

    def load(self, path_or_dir: Path) -> tuple[int, Iterable[dict[str, Any]]]:
        import pandas as pd
        from terminator.data.excel_loader import _clean_datetime_string, counted_frames

        from terminator.data.source import local, portable_import

        strict = portable_import(self.data)
        es_portable = strict and not local(self.data)
        fields = selected_fields(self.data)
        reviewed = self.data.get("_reviewed_rows")
        if isinstance(reviewed, ReviewedRows):
            total, frames = reviewed.total, reviewed.frames(fields)
        else:
            files = self._files(path_or_dir)
            total, frames = counted_frames(files, self.data.get("sheet_name"), lambda path: self._read(path, fields))
        zone = self.data.get("timezone") or "UTC"
        convert = lru_cache(maxsize=2048, typed=True)(_typed_value)
        required = (self.data.get("no_empty_fields") or ()) if strict else ()

        def text(value):
            if isinstance(value, str):
                return value or None
            return str(value) if pd.notna(value) else None

        def records():
            for frame in frames:
                for field in fields:
                    kind = self.data["field_types"][field]
                    if strict and kind in (*NUMERIC_TYPES, "datetime", "date"):
                        converted = []
                        for i, value in enumerate(frame[field], 2):
                            try:
                                parsed = convert(value, kind, zone)
                                if es_portable and isinstance(parsed, Decimal) and Decimal(str(float(parsed))) != parsed:
                                    raise ValueError("超出双精度数值范围")
                                converted.append(parsed)
                            except (ValueError, OverflowError) as exc:
                                reason = "未发布新版本" if not es_portable else "请核对索引中已写入的记录"
                                raise ValueError(f"第 {i} 行「{field}」不能转为 {kind}，{reason}") from exc
                        frame[field] = pd.Series(converted, index=frame.index, dtype=object)
                    elif kind in ("datetime", "date"):
                        dates = pd.to_datetime(frame[field].map(_clean_datetime_string), format="mixed", errors="coerce")
                        frame[field] = dates.map(
                            lambda v: (v.date() if kind == "date" else v).isoformat() if pd.notna(v) else None
                        )
                    elif kind in NUMERIC_TYPES:
                        values = pd.to_numeric(frame[field], errors="coerce")
                        if kind == "integer":
                            valid = values.dropna()
                            if ((valid % 1 != 0) | ~valid.between(-2147483648, 2147483647)).any():
                                raise ValueError(f"字段 {field} 需要 32 位整数")
                            values = values.astype("Int64")
                        frame[field] = values
                    elif kind == "boolean":
                        raw = frame[field].astype("string").str.strip().str.lower()
                        flags = raw.map({"true": True, "false": False, "1": True, "0": False, "是": True, "否": False})
                        if (raw.notna() & raw.ne("") & flags.isna()).any():
                            raise ValueError(f"字段 {field} 需要布尔值（true/false、1/0、是/否）")
                        frame[field] = flags
                    elif kind == "string_list":
                        frame[field] = frame[field].map(
                            lambda v: [part.strip() for part in str(v).split(",") if part.strip()] if pd.notna(v) else []
                        )
                    else:
                        frame[field] = frame[field].map(text)
                columns = [frame[field].to_numpy(dtype=object, na_value=None) for field in fields]
                for line, values in enumerate(zip(*columns), 2):
                    row = dict(zip(fields, values))
                    for name in required:
                        value = row.get(name)
                        if value in (None, "", []) or isinstance(value, str) and not value.strip():
                            raise ValueError(f"第 {line} 行「{name}」不能为空")
                    yield row

        return total, records()
