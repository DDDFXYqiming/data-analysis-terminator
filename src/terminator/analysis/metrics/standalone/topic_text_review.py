"""Authorized exact text counts. No input content or vocabulary leaves this calculation."""
from __future__ import annotations

from dataclasses import dataclass, field
import re

from terminator.analysis.metrics.standalone.contributions import docs
from terminator.analysis.metrics.standalone.duplicate_exact import calendar_month
from terminator.analysis.metrics.standalone.same_record_signals import MAX_TEXT, is_short

MODE = "topic_text_review"
AXES = {"region": "province_field", "category": "category_field", "subcategory": "category_two_field",
        "theme": "theme_field", "month": "topic_review_month_field"}
COUNTS = ("observed", "blank_text", "invalid_text", "valid_text", "short_count", "distinct_text",
          "exact_records", "keyword_records")
WORDS = ("word_slot", "matching_records", "overlap_occurrences")
MAX_ROWS = 100_000
MAX_DISTINCT_BYTES = 32_000_000
MAX_SCAN_WORK = 200_000_000
TEXT = {"text", "string", "keyword"}
LABEL = {"string", "keyword", "integer"}
SAFE_LABEL = re.compile(r"[\w\- +（）()·]{1,80}\Z")
MASK = "未公开组 "

PARAMS = {
    MODE: docs("boolean", "按地区与分类复核短句和词表（不输出原文）"),
    "topic_review_axes": docs("array", "复核分组：region, category, subcategory, theme, month",
                              itemType="string"),
    "topic_review_public_labels": docs("array", "允许在成品中公开的分类标签：如 region:北, theme:设备",
                                       itemType="string"),
    "topic_review_month_field": docs("string", "选了 month 分组时使用的独立账期列", fieldType="any"),
    "topic_review_short_max": docs("integer", "去首尾空白后至多多少字符算短句（含），默认 5"),
    "topic_review_exact_text": docs("string", "可选：与完整文本严格相等的检查短句（不输出）"),
    "topic_review_words": docs("array", "可选：要检查的字面词表，最多 20 个；只输出词位和计数",
                               itemType="string"),
}


def enabled(params):
    return params.get(MODE) is True


def _selected_name(value):
    return (isinstance(value, str) and 0 < len(value) <= 200
            and value == value.strip() and value.isprintable() and not value.startswith("_"))


@dataclass(frozen=True)
class Rules:
    axes: tuple[str, ...]
    columns: tuple[str, ...]
    content: str
    short_max: int
    exact: str | None
    words: tuple[str, ...]
    duplicate_words: int
    public_labels: frozenset[tuple[str, str]]

    @classmethod
    def parse(cls, params, data=None):
        active = params.get(MODE, False)
        if type(active) is not bool:
            raise ValueError("文本复核开关应为布尔值")
        if not active:
            return None
        if params.get("scope", "default") != "default":
            raise ValueError("文本复核只读取当前方案已授权范围")
        axes = params.get("topic_review_axes", ["region", "theme"])
        if (not isinstance(axes, list) or not 1 <= len(axes) <= len(AXES)
                or any(not isinstance(key, str) or key not in AXES for key in axes) or len(set(axes)) != len(axes)):
            raise ValueError("文本复核请选择不重复的有效分组（地区、分类、子类、主题、账期）")
        # Require explicit bindings in the new mode; inherited legacy defaults are not privacy approvals.
        fields = tuple(params.get(AXES[key]) for key in axes)
        content = params.get("content_field")
        if any(not _selected_name(f) for f in (*fields, content)) or len(set((*fields, content))) != len(fields) + 1:
            raise ValueError("请明确选择相互独立的脱敏分组列与正文列")
        if data is not None:
            types = data.get("field_types") or {}
            if (types.get(content) not in TEXT or any(types.get(f) not in (
                    LABEL | {"date", "datetime"} if key == "month" else LABEL
                ) for key, f in zip(axes, fields, strict=True))):
                raise ValueError("只选方案声明的文本列、脱敏分类列和账期列；不接受正文作为分组")
        short = params.get("topic_review_short_max", 5)
        if type(short) is not int or not 1 <= short <= 500:
            raise ValueError("短句上限须为 1–500 字符")
        exact = params.get("topic_review_exact_text")
        if exact is not None and (not isinstance(exact, str) or len(exact) > MAX_TEXT):
            raise ValueError("全句检查须是有效的字面文本")
        raw = params.get("topic_review_words", [])
        if not isinstance(raw, list) or len(raw) > 20 or any(
            not isinstance(word, str) or not 1 <= len(word.strip()) <= 100 or not word.strip().isprintable()
            for word in raw
        ):
            raise ValueError("词表最多 20 个非空字面词，每项 1–100 字符")
        unique = tuple(dict.fromkeys(word.strip() for word in raw))
        allowed = params.get("topic_review_public_labels", [])
        if not isinstance(allowed, list) or len(allowed) > 200:
            raise ValueError("公开分类白名单最多 200 个“分组:标签”")
        public = set()
        for item in allowed:
            axis, sep, value = item.partition(":") if isinstance(item, str) else ("", "", "")
            value = value.strip()
            if not sep or axis not in axes or axis == "month" or not _public_label(value):
                raise ValueError("公开分类白名单须为已选非账期分组:公开标签，不接受路径或身份标识")
            public.add((axis, value))
        return cls(tuple(axes), fields, content, short, exact.strip() or None if exact else None,
                   unique, len(raw) - len(unique), frozenset(public))

    def source_fields(self):
        return [*self.columns, self.content]


def _source(source, name):
    if name in source:
        return source[name]
    for part in name.split("."):
        if not isinstance(source, dict) or part not in source:
            return None
        source = source[part]
    return source


def _public_label(label):
    # Even explicit approvals do not admit obvious paths, contacts or long IDs.
    return (SAFE_LABEL.fullmatch(label) and not label.startswith(MASK)
            and not re.search(r"\d{9,}|[0-9a-fA-F]{16,}", label))


def _group_key(raw):
    if type(raw) is int:
        return ("int", raw)
    if not isinstance(raw, str):
        return None
    if len(raw) > 512:
        raise ValueError("分类标签超过范围，未生成部分汇总")
    return ("str", raw.strip()) if raw.strip() else None


def _occurrences(content, word):
    total, start = 0, 0
    while (index := content.find(word, start)) >= 0:
        total += 1
        start = index + 1
    return total


@dataclass
class Counts:
    rows: int = 0
    blank: int = 0
    invalid: int = 0
    short: int = 0
    exact: int = 0
    hits: int = 0
    distinct: set[str] = field(default_factory=set)
    terms: list[list[int]] = field(default_factory=list)

    def summary(self, rule):
        valid = self.rows - self.blank - self.invalid
        return dict(zip(COUNTS, (self.rows, self.blank, self.invalid, valid, self.short if valid else None,
                    len(self.distinct) if valid else None, self.exact if valid and rule.exact else None,
                    self.hits if valid and rule.words else None), strict=True))


class Review:
    def __init__(self, rules):
        self.rules = rules
        self.groups = {}
        self.total = self._counts()
        self.stored = self.work = 0

    def _counts(self):
        return Counts(terms=[[0, 0] for _ in self.rules.words])

    def add(self, source):
        rules = self.rules
        key = tuple((calendar_month(_source(source, f)) or None if axis == "month" else _group_key(_source(source, f)))
                    for axis, f in zip(rules.axes, rules.columns, strict=True))
        if key not in self.groups:
            if (len(self.groups) + 1) * max(1, len(rules.words)) > MAX_ROWS:
                raise ValueError("文本复核分组和词表组合超出上限，请缩小范围；未生成部分汇总")
            self.groups[key] = self._counts()
        counts = (self.total, self.groups[key])
        for count in counts:
            count.rows += 1
        raw = _source(source, rules.content)
        if isinstance(raw, str) and len(raw) > MAX_TEXT:
            raise ValueError(f"原文本超过 {MAX_TEXT} 字符，未生成部分汇总")
        if raw is None or isinstance(raw, str) and not raw.strip():
            for count in counts:
                count.blank += 1
            return
        if not isinstance(raw, str):
            for count in counts:
                count.invalid += 1
            return
        text = raw.strip()
        self.work += len(text) * (len(rules.words) + 1)
        if self.work > MAX_SCAN_WORK:
            raise ValueError("文本复核扫描预算不足，请缩小范围；未生成部分汇总")
        words = [_occurrences(text, word) for word in rules.words]
        for count in counts:
            if text not in count.distinct:
                self.stored += 4 * len(text) + 112
                if self.stored > MAX_DISTINCT_BYTES:
                    raise ValueError("可精确核对的不同文本超出上限，请缩小范围")
                count.distinct.add(text)
            count.short += is_short(text, rules.short_max)
            count.exact += text == rules.exact
            count.hits += any(words)
            for stat, n in zip(count.terms, words, strict=True):
                stat[0] += bool(n)
                stat[1] += n

    def finish(self):
        rules = self.rules
        groups, word_rows = [], []
        masked = {axis: {} for axis in rules.axes if axis != "month"}
        public_keys = []
        for key in self.groups:
            values = []
            for axis, value in zip(rules.axes, key, strict=True):
                if value is None or axis == "month":
                    shown = value
                elif (axis, str(value[1])) in rules.public_labels:
                    shown = str(value[1])
                else:
                    aliases = masked[axis]
                    shown = aliases.setdefault(value, f"{MASK}{len(aliases) + 1}")
                values.append(shown)
            public_keys.append((tuple(values), key))
        for shown, key in sorted(public_keys, key=lambda item: tuple((v is None, v or "") for v in item[0])):
            count = self.groups[key]
            group = dict(zip(rules.axes, shown, strict=True))
            result = count.summary(rules)
            groups.append({**group, **result})
            valid = result["valid_text"]
            for i, (matches, occurrences) in enumerate(count.terms, 1):
                word_rows.append({**group, "word_slot": i, "matching_records": matches if valid else None,
                                  "overlap_occurrences": occurrences if valid else None})
        total = self.total.summary(rules)
        note = ("只检查授权范围；去首尾空白后按字面比较。词表命中按记录去重，"
                "重叠次数另列；不输出被检查文本或规则内容。未明确公开的分类仅用本次计算的匿名标签，空键不补造。")
        return {
            "topic_text_review": True, "scope": note, "complete": True, "approximate": False,
            "text_review_group_rows": groups, "text_review_word_rows": word_rows,
            "text_review_summary_rows": [{
                **total, "short_max": rules.short_max, "word_count": len(rules.words),
                "duplicate_words": rules.duplicate_words, "exact_configured": rules.exact is not None,
                "status": "ok" if total["valid_text"] else "no_valid_text" if total["observed"] else "empty_scope",
                "note": note,
            }],
        }
