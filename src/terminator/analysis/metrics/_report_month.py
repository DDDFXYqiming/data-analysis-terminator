"""Resolve explicit reporting focus separately from the full series."""
import re

_MONTH = re.compile(r"[0-9]{4}(?:0[1-9]|1[0-2])")


def configured_month(context):
    if context.get("start_date") or context.get("end_date"):
        return ""
    raw = str(context.get("target_month") or "").strip()
    return raw[:4] + "-" + raw[4:] if _MONTH.fullmatch(raw) else ""


def focus_month(definition, context):
    if (definition.params.get("period") or definition.params.get("start_date")
            or definition.params.get("end_date")
            or definition.params.get("calendar_interval", "month") not in ("month", "1M")):
        return ""
    return configured_month(context)


def focus_label(data):
    month = data.get("report_focus_month")
    if isinstance(month, str) and re.fullmatch(r"[0-9]{4}-(?:0[1-9]|1[0-2])", month):
        return f"本期：{month[:4]}年{int(month[-2:])}月"
    return ""


def selected_pair(rows, focus, month=lambda row: row["month"]):
    """Return the selected month and its calendar predecessor, never a different fallback month."""
    if not rows:
        return None, None
    index = len(rows) - 1
    if focus:
        index = next((i for i, row in enumerate(rows) if month(row) == focus), -1)
        if index < 0:
            return None, None
    current = rows[index]
    previous = rows[index - 1] if index else None
    if focus and previous:
        year, number = map(int, focus.split("-"))
        expected = f"{year:04d}-{number-1:02d}" if number > 1 else f"{year-1:04d}-12"
        if month(previous) != expected:
            previous = None
    return current, previous
