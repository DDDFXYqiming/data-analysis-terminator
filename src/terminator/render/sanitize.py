from __future__ import annotations

from typing import Any


def collect_banned_words(profile: dict[str, Any]) -> dict[str, str]:
    metrics_cfg = (profile.get("metrics") or {}).get("metrics") or []
    for metric in metrics_cfg:
        replacements = metric.get("text_replacements")
        if replacements:
            return {str(k): str(v) for k, v in replacements.items()}
    return {}


def sanitize_output(content: str, banned_words: dict[str, str]) -> str:
    if not banned_words:
        return content
    result = str(content or "")
    for old, new in banned_words.items():
        result = result.replace(old, new)
    return result


def collect_label_texts(report_data: dict[str, Any]) -> list[str]:
    labels: list[str] = []
    seen: set[str] = set()

    def _add(value: Any) -> None:
        text = str(value or "").strip()
        if text and text not in seen:
            seen.add(text)
            labels.append(text)

    raw = report_data.get("raw", {})
    if isinstance(raw, dict):
        for ch_data in raw.values():
            if not isinstance(ch_data, dict):
                continue
            for m_val in ch_data.values():
                if not isinstance(m_val, dict):
                    continue
                for rows_key in ("target_rows", "focus_rows", "rows", "items"):
                    for row in m_val.get(rows_key) or []:
                        if isinstance(row, dict):
                            _add(row.get("category"))
                            _add(row.get("problem"))
                for item in m_val.get("items") or []:
                    if isinstance(item, dict):
                        _add(item.get("problem"))
                        _add(item.get("name"))
    return labels


def protect_labels(content: str, labels: list[str]) -> tuple[str, dict[str, str]]:
    mapping: dict[str, str] = {}
    if not labels:
        return content, mapping
    result = str(content or "")
    for idx, label in enumerate(sorted(set(labels), key=len, reverse=True)):
        if not label or label not in result:
            continue
        placeholder = "\x00LBL%d\x00" % idx
        mapping[placeholder] = label
        result = result.replace(label, placeholder)
    return result, mapping


def restore_labels(content: str, mapping: dict[str, str]) -> str:
    if not mapping:
        return content
    result = str(content or "")
    for placeholder, original in mapping.items():
        result = result.replace(placeholder, original)
    return result


def sanitize_output_protecting_labels(content: str, banned_words: dict[str, str], labels: list[str]) -> str:
    protected, mapping = protect_labels(content, labels)
    sanitized = sanitize_output(protected, banned_words)
    return restore_labels(sanitized, mapping)

