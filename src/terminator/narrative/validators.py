from __future__ import annotations

from typing import Any


def validate_narrative(text: str, chapter: str = "", report_data: Any = None) -> tuple[bool, list[str]]:
    errors: list[str] = []

    if not text or not text.strip():
        errors.append("Empty narrative text")
        return False, errors

    if len(text.strip()) < 20:
        errors.append(f"Narrative too short ({len(text.strip())} chars)")

    if "```" in text:
        errors.append("Contains code block markers")

    if text.count("{") > 5 or text.count("}") > 5:
        errors.append("Contains excessive curly braces (possible unrendered template)")

    return len(errors) == 0, errors

