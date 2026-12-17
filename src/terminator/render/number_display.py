"""Display-only values for report and ledger columns; never rewrite source cells."""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, localcontext
from math import isfinite
import re
from typing import Any
from urllib.parse import urlsplit


KINDS = frozenset(("number", "ratio", "percent", "pp", "raw", "date", "text", "link"))
_OLD = {
    "int": ("number", 0, True), "float": ("number", 2, True), "hours": ("number", 1, True),
    "percent": ("percent", 2, False), "percent1": ("percent", 1, False),
    "percent2": ("percent", 2, False), "pct": ("percent", 2, False),
    "pct1": ("percent", 1, False), "pct2": ("percent", 2, False),
    "share": ("ratio", 2, False), "pp": ("pp", 2, False), "score": ("number", 2, False),
}
CATEGORIES = {
    "int":"integer", "money":"money", "currency":"money", "hours":"duration", "score":"score",
    "percent":"percent", "percent1":"percent", "percent2":"percent", "pct":"percent",
    "pct1":"percent", "pct2":"percent", "share":"percent", "pp":"points",
}
_PATTERN = re.compile(
    r'(?P<before>"[^"\x00-\x1f]{0,32}")?(?P<sign>[+\-])?(?P<digits>#,##0|0)(?P<decimals>\.0{1,6})?'
    r'(?P<pct>%)?(?P<after>"[^"\x00-\x1f]{0,32}")?\Z'
)
_BASIC_KEYS = frozenset((
    "kind", "digits", "group", "prefix", "suffix", "missing", "sign", "negative", "symbol",
    "compact", "compact_at", "pattern", "date_style", "max_chars", "alert_below", "alert_above",
))


def parse_pattern(pattern: str) -> dict[str, Any]:
    """Supported subset only: fixed cells, optional unit literals, optional negative sign section."""
    if not isinstance(pattern, str) or len(pattern) > 100:
        raise ValueError("自定义格式过长或不是文本")
    match = re.fullmatch(r'((?:"[^"]*"|[^;"])+?)(?:;((?:"[^"]*"|[^;"])+))?', pattern)
    parts = match.groups() if match else ()
    positive = _PATTERN.fullmatch(parts[0]) if parts else None
    negative = _PATTERN.fullmatch(parts[1]) if len(parts) == 2 and parts[1] else None
    if not positive or (len(parts) == 2 and parts[1] and not negative):
        raise ValueError('仅支持诸如 #,##0.00、0.0%、0.00"小时"、+#,##0.00;-#,##0.00')
    common = ("before", "digits", "decimals", "pct", "after")
    if positive["sign"] == "-" or (negative and
        (negative["sign"] != "-" or any(positive[k] != negative[k] for k in common))):
        raise ValueError("正负格式只能在正负号上不同")
    return {
        "kind": "ratio" if positive["pct"] else "number",
        "digits": len(positive["decimals"] or "") - 1 if positive["decimals"] else 0,
        "group": positive["digits"] == "#,##0",
        "sign": positive["sign"] == "+",
        "negative": "minus",
        "prefix": (positive["before"] or "")[1:-1],
        "suffix": (positive["after"] or "")[1:-1],
        "symbol": True,
    }


def validate_rule(rule: object, *, column: bool = False) -> dict[str, Any]:
    if column and isinstance(rule, dict) and rule == {"source": "global"}:
        return rule
    if not isinstance(rule, dict) or not rule or rule.keys() - _BASIC_KEYS:
        raise ValueError("显示格式包含未知或空配置")
    if "kind" in rule and rule["kind"] not in KINDS:
        raise ValueError("不支持的显示格式")
    for key, maximum in (("digits", 6), ("max_chars", 400)):
        if key in rule and (type(rule[key]) is not int or not (int(key != "digits") <= rule[key] <= maximum)):
            raise ValueError(f"{key} 超出取值范围")
    for key in ("group", "sign", "symbol", "compact"):
        if key in rule and type(rule[key]) is not bool:
            raise ValueError(f"{key} 必须是开关")
    for key in ("prefix", "suffix", "missing"):
        if key in rule and (not isinstance(rule[key], str) or len(rule[key]) > 40 or
                            re.search(r'[\x00-\x1f\x7f"]', rule[key])):
            raise ValueError(f"{key} 应为不含双引号或控制字符的 40 字内文字")
    if "negative" in rule and rule["negative"] not in ("minus", "parentheses"):
        raise ValueError("负数格式无效")
    if "date_style" in rule and rule["date_style"] not in ("iso", "month_cn", "month_year"):
        raise ValueError("日期格式无效")
    for key in ("compact_at", "alert_below", "alert_above"):
        if key in rule and (type(rule[key]) not in (int, float) or not isfinite(rule[key])
                            or key == "compact_at" and rule[key] < 10_000):
            raise ValueError(f"{key} 必须是有效范围内的数字")
    if "pattern" in rule:
        parse_pattern(rule["pattern"])
    return rule


def select_rule(display: object, metric: str, column: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
    """Column → metric → global; explicit global bypasses the metric format."""
    policy = display if isinstance(display, dict) else {}
    group = policy.get("metrics")
    own = column.get("number_display")
    categories = policy.get("categories")
    kind = column.get("format")
    category = categories.get(CATEGORIES.get(kind)) if isinstance(categories, dict) and isinstance(kind, str) else None
    defaults = ((category, "global"), (policy.get("global"), "global"))
    if own == {"source": "global"}:
        options = defaults
    else:
        options = ((own, "column"), (group.get(metric) if isinstance(group, dict) else None, "metric"),
                   *defaults)
    for value, source in options:
        if value is None:
            continue
        try:
            return validate_rule(value), source
        except (ValueError, TypeError, OverflowError):
            continue
    return None, "legacy"


def _resolved(rule: dict[str, Any], legacy: object) -> dict[str, Any]:
    old_kind, digits, group = _OLD.get(legacy, ("number", 2, True)) if isinstance(legacy, str) else ("number", 2, True)
    resolved = {"kind": old_kind, "digits": digits, "group": group, **rule}
    if rule.get("kind") in ("ratio", "percent", "pp") and "group" not in rule:
        resolved["group"] = False
    if rule.get("pattern"):
        parsed = parse_pattern(rule["pattern"])
        basis_kind = resolved["kind"]
        resolved.update(parsed)
        # Unescaped % scales ratios; if configured as percent points keep the underlying unit.
        if parsed["kind"] == "ratio" and basis_kind in ("percent", "pp"):
            resolved["kind"] = basis_kind
    return resolved


def _number(value: Any) -> Decimal | None:
    if type(value) not in (float, int, Decimal):
        return None
    try:
        number = Decimal(str(value))
        return number if number.is_finite() else None
    except InvalidOperation:
        return None


def alert_color(value: Any, rule: dict[str, Any] | None) -> bool:
    number = _number(value)
    return bool(number is not None and rule and (
        "alert_below" in rule and number < Decimal(str(rule["alert_below"])) or
        "alert_above" in rule and number > Decimal(str(rule["alert_above"]))
    ))


def display_link(value: Any, rule: dict[str, Any] | None) -> str | None:
    if not (rule and rule.get("kind") == "link" and isinstance(value, str) and len(value) <= 2048):
        return None
    try:
        url = urlsplit(value)
        if re.match(r"^https?://", value, flags=re.I) and url.scheme in ("http", "https") and url.hostname and not url.username and not url.password and not re.search(r"[\s\x00-\x1f]", value):
            return value
    except ValueError:
        pass
    return None


def _date_label(value: Any, style: str) -> str | None:
    if isinstance(value, (date, datetime)):
        year, month, day = value.year, value.month, value.day
    elif isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}(?:-\d{2})?", value):
        y, m, *d = map(int, value.split("-"))
        try:
            date(y, m, d[0] if d else 1)
        except ValueError:
            return None
        year, month, day = y, m, d[0] if d else None
    else:
        return None
    if style == "month_cn":
        return f"{year}年{month}月"
    if style == "month_year":
        return f"{month:02d}/{year}"
    return f"{year:04d}-{month:02d}" + (f"-{day:02d}" if day else "")


def display_text(value: Any, rule: dict[str, Any], legacy: object = None) -> str:
    spec = _resolved(rule, legacy)
    if value is None or (isinstance(value, str) and value == "") or type(value) is float and not isfinite(value):
        return spec.get("missing", "—")
    kind = spec["kind"]
    if kind == "date":
        return _date_label(value, spec.get("date_style", "iso")) or str(value)
    if kind in ("text", "link"):
        raw = str(value)
        size = spec.get("max_chars", len(raw))
        return raw if len(raw) <= size else raw[:size] + "…"
    number = _number(value)
    if number is None or kind == "raw":
        return str(value)
    digits = spec["digits"]
    scale = Decimal(100) if kind == "ratio" else Decimal(1)
    unit = ""
    if spec.get("compact") and kind == "number" and abs(number) >= spec.get("compact_at", 100_000):
        unit = "亿" if abs(number) >= 100_000_000 else "万"
        scale /= 100_000_000 if unit == "亿" else 10_000
    with localcontext() as ctx:
        ctx.prec = max(40, len(number.as_tuple().digits) + 15, number.adjusted() + 15)
        value_abs = (abs(number) * scale).quantize(Decimal(1).scaleb(-digits), rounding=ROUND_HALF_UP)
    raw = format(value_abs, ("," if spec["group"] else "") + f".{digits}f")
    if spec.get("symbol", True):
        unit += "%" if kind in ("ratio", "percent") else "PP" if kind == "pp" else ""
    text = str(spec.get("prefix", "")) + raw + unit + str(spec.get("suffix", ""))
    if number < 0:
        return f"({text})" if spec.get("negative") == "parentheses" else "-" + text
    return ("+" if spec.get("sign") else "") + text


def excel_format(value: Any, rule: dict[str, Any], legacy: object = None) -> str | None:
    """Number format only; a fixed set of Excel syntax, with no formulas or random input syntax."""
    spec = _resolved(rule, legacy)
    kind = spec["kind"]
    if kind == "date":
        if not isinstance(value, (date, datetime)):
            return None
        return {"month_cn": 'yyyy"年"m"月"', "month_year": "mm/yyyy"}.get(spec.get("date_style"), "yyyy-mm-dd")
    if kind not in ("number", "ratio", "percent", "pp") or _number(value) is None:
        return None
    digits = spec["digits"]
    quote = lambda text: '"' + str(text).replace('"', '""') + '"' if text else ""
    prefix, suffix = quote(spec.get("prefix")), quote(spec.get("suffix"))
    number = ("#,##0" if spec["group"] else "0") + ("." + "0" * digits if digits else "")
    if kind == "ratio":
        # Excel scales with %, so hiding it without converting the value isn't representable.
        number += "%"
    elif kind in ("percent", "pp") and spec.get("symbol", True):
        number += quote("%" if kind == "percent" else "PP")
    label = prefix + number + suffix
    positive = ("+" if spec.get("sign") else "") + label
    negative = "(" + label + ")" if spec.get("negative") == "parentheses" else "-" + label
    return f"{positive};{negative}"


def validate_display_config(render: dict[str, Any]) -> None:
    """Reject invalid new format controls before replacing the existing render file."""
    policy = render.get("number_display")
    if policy is not None:
        if not isinstance(policy, dict) or policy.keys() - {"global", "metrics", "categories"}:
            raise ValueError("显示格式层级配置无效")
        if "global" in policy:
            validate_rule(policy["global"])
        if "categories" in policy:
            categories = policy["categories"]
            if not isinstance(categories, dict) or categories.keys() - set(CATEGORIES.values()):
                raise ValueError("全局分类格式无效")
            for rule in categories.values():
                validate_rule(rule)
        if "metrics" in policy:
            metrics = policy["metrics"]
            if not isinstance(metrics, dict):
                raise ValueError("指标显示格式必须按指标名保存")
            for rule in metrics.values():
                validate_rule(rule)
    pending = [render.get("content_templates"), render.get("ledgers")]
    visited = set()
    while pending:
        item = pending.pop()
        if id(item) in visited:
            continue
        visited.add(id(item))
        if isinstance(item, dict):
            columns = item.get("columns")
            if isinstance(columns, list):
                for column in columns:
                    if isinstance(column, dict) and "number_display" in column:
                        validate_rule(column["number_display"], column=True)
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)


def ledger_display_only(before: object, after: object) -> bool:
    """True only when every worksheet and raw column definition is unchanged."""
    def strip_column(col):
        return {k: v for k, v in col.items() if k != "number_display"} if isinstance(col, dict) else col

    def strip_sheet(sheet):
        if not isinstance(sheet, dict) or not isinstance(sheet.get("columns"), list):
            return sheet
        return {**sheet, "columns": [strip_column(col) for col in sheet["columns"]]}

    def strip_metric(ledger):
        if not isinstance(ledger, dict) or not isinstance(ledger.get("sheets"), list):
            return ledger
        return {**ledger, "sheets": [strip_sheet(sheet) for sheet in ledger["sheets"]]}

    def strip_ledgers(ledgers):
        return {i: strip_metric(ledger) for i, ledger in ledgers.items()} if isinstance(ledgers, dict) else ledgers

    return (isinstance(before, dict) and isinstance(after, dict) and before != after
            and strip_ledgers(before) == strip_ledgers(after))
