from __future__ import annotations

from typing import Any


def sample_fields(params: dict[str, Any]) -> dict[str, str]:
    fields = params.get("sample_fields")
    if fields is None:
        return {key: key for key in ("excerpt", "summary", "content", "action", "reply")}
    if not isinstance(fields, dict) or any(
        not isinstance(field, str) or not field.strip() for field in fields.values()
    ):
        raise ValueError("sample_fields 需要从样本属性到源字段名称的映射")
    return fields


def sample_source(source: dict, fields: dict[str, str]) -> dict:
    return {key: source[field] for key, field in fields.items() if field in source}
