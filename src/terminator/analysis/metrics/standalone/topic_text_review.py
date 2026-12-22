"""Authorized exact text counts. No input content or vocabulary leaves this calculation."""
from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
import json
import os
import re

from terminator.analysis.metrics.standalone.contributions import docs
from terminator.analysis.metrics.standalone.duplicate_exact import ExactMemberRange, ExactPolicy, calendar_month, scalar
from terminator.analysis.metrics.standalone.same_record_signals import MAX_TEXT, is_short

MODE = "topic_text_review"
MEMBERS = "topic_review_exact_members"
MEMBER_GROUPS = "text_member_group_rows"
MEMBER_WORDS = "text_member_word_rows"
MEMBER_SCOPES = "text_member_scope_rows"
MEMBER_WIDE = "text_member_word_wide_rows"
MEMBER_ROWSETS = (MEMBER_GROUPS, MEMBER_WORDS, MEMBER_WIDE, MEMBER_SCOPES)
MEMBER_MEASURES = ("sample_size", "valid_text_rows", "label_rank")
TERM_MEASURES = ("matching_records", "overlap_occurrences", "hit_pct")
MAX_MEMBER_ROWS = 250_000
MEMBER_BUDGET_FIELDS = ("scan_row_limit", "spool_bytes", "spool_limit_bytes", "spool_budget_bytes",
                        "word_work", "word_work_limit")
MIB = 1024**2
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
    MEMBERS: docs("boolean", "同时核对当前范围和精确重复成员的独立词表分母（无明细）"),
    "topic_review_member_device_field": docs("string", "精确成员：独立的设备／对象键", fieldType="any"),
    "topic_review_member_window": docs("string", "精确成员窗口：combined 全期合并，per_month 按月重新判定"),
    "topic_review_member_month_field": docs("string", "精确成员逐月时的账期字段", fieldType="any"),
    "topic_review_member_min_repeats": docs("integer", "成员组至少多少行（默认 2）"),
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
class MemberBudget:
    scan_rows: int
    spool_bytes: int
    word_work: int

    @classmethod
    def deployment(cls):
        def limit(name, default, high):
            raw = os.getenv(name, str(default))
            if not raw.isascii() or not raw.isdecimal() or len(raw) > len(str(high)) or not 1 <= int(raw) <= high:
                raise ValueError(f"部署配置 {name} 须为 1 到 {high:,} 的整数")
            return int(raw)

        return cls(limit("DAT_TOPIC_MEMBER_MAX_SCAN_ROWS", MAX_MEMBER_ROWS, 10_000_000),
                   limit("DAT_TOPIC_MEMBER_MAX_SPOOL_MIB", 128, 2048) * MIB,
                   limit("DAT_TOPIC_MEMBER_MAX_WORD_WORK", MAX_SCAN_WORK, 10_000_000_000))

    def signature(self):
        return {"scan_row_limit": self.scan_rows, "spool_budget_bytes": self.spool_bytes,
                "word_work_limit": self.word_work}

    def matches(self, result):
        rows = result.get(MEMBER_SCOPES) if isinstance(result, dict) else None
        if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
            return False
        return all(type(rows[0].get(k)) is int and rows[0][k] == value for k, value in self.signature().items())

    def check_scan(self, count, *, trusted=False):
        if count > self.scan_rows:
            scope = "来源已确认" if trusted else "至少读到"
            raise ValueError(f"精确成员词表超出完整扫描行数上限 {self.scan_rows:,}；{scope} {count:,} 行。"
                             "请缩小授权范围或由部署方调整 DAT_TOPIC_MEMBER_MAX_SCAN_ROWS，未生成部分汇总")


class MemberWordWork:
    """One total work budget, with a bounded per-call cache shared by both views."""

    def __init__(self, rules, limit):
        self.words = rules.words
        self.work = 0
        self.limit = limit
        self.match = lru_cache(maxsize=64)(self._measure)

    def _measure(self, text):
        self.work += len(text) * (len(self.words) + 1)
        if self.work > self.limit:
            raise ValueError(f"精确成员词匹配工作上限 {self.limit:,} 单位；"
                             "请缩小范围或由部署方调整 DAT_TOPIC_MEMBER_MAX_WORD_WORK，未生成部分汇总")
        return tuple(_occurrences(text, word) for word in self.words)

    def close(self):
        self.match.cache_clear()


@dataclass(frozen=True)
class MemberRules:
    site: str
    device: str
    month: str | None
    policy: ExactPolicy

    @classmethod
    def parse(cls, params, data, content, fields):
        if not params.get(MEMBERS):
            return None
        if params.get("inputs") or not params.get("topic_review_words"):
            raise ValueError("成员词表须设置字面词表，并只使用当前授权来源，不能绑定上游明细")
        site, device = params.get("province_field"), params.get("topic_review_member_device_field")
        window = params.get("topic_review_member_window", "combined")
        month = params.get("topic_review_member_month_field")
        if window not in ("combined", "per_month") or (window == "per_month") != (month is not None):
            raise ValueError("成员按月时请选择账期字段；合并窗口不另指定账期")
        sources = (site, device, content, *((month,) if month is not None else ()))
        if any(not _selected_name(f) for f in sources) or len(set(sources)) != len(sources):
            raise ValueError("请选择互不相同的成员站点、设备、正文和账期字段")
        if device in fields:
            raise ValueError("精确成员设备键只能参与内部判定，不能作为词表输出分组")
        if data is not None:
            types = data.get("field_types") or {}
            if types.get(site) not in LABEL or types.get(device) not in LABEL or (
                    month is not None and types.get(month) not in LABEL | {"date", "datetime"}):
                raise ValueError("精确成员须使用当前方案已声明站点、设备和账期字段")
        policy = ExactPolicy.parse({"duplicate_key": "province_grid_raw", "duplicate_window": window,
                                    "duplicate_min_repeats": params.get("topic_review_member_min_repeats", 2)})
        return cls(site, device, month, policy)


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
    members: MemberRules | None = None

    @classmethod
    def parse(cls, params, data=None):
        active = params.get(MODE, False)
        if type(active) is not bool:
            raise ValueError("文本复核开关应为布尔值")
        members = params.get(MEMBERS, False)
        if type(members) is not bool or members and not active:
            raise ValueError("精确成员范围须先开启文本复核")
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
        members = MemberRules.parse(params, data, content, fields)
        return cls(tuple(axes), fields, content, short, exact.strip() or None if exact else None,
                   unique, len(raw) - len(unique), frozenset(public), members)

    def source_fields(self):
        fields = [*self.columns, self.content]
        if self.members:
            fields.extend(f for f in (self.members.site, self.members.device, self.members.month) if f is not None)
        return list(dict.fromkeys(fields))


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
    def __init__(self, rules, *, retain_distinct=True, match=None):
        self.rules = rules
        self.retain_distinct = retain_distinct
        self.match = match
        self.groups = {}
        self.total = self._counts()
        self.stored = self.work = 0

    def _counts(self):
        return Counts(terms=[[0, 0] for _ in self.rules.words])

    def key(self, source):
        return tuple((calendar_month(_source(source, f)) or None if axis == "month" else _group_key(_source(source, f)))
                     for axis, f in zip(self.rules.axes, self.rules.columns, strict=True))

    def add(self, source, *, weight=1):
        key = self.key(source)
        self.add_values(key, _source(source, self.rules.content), weight=weight)

    def add_values(self, key, raw, *, weight):
        rules = self.rules
        if key not in self.groups:
            if (len(self.groups) + 1) * max(1, len(rules.words)) > MAX_ROWS:
                raise ValueError("文本复核分组和词表组合超出上限，请缩小范围；未生成部分汇总")
            self.groups[key] = self._counts()
        counts = (self.total, self.groups[key])
        for count in counts:
            count.rows += weight
        if isinstance(raw, str) and len(raw) > MAX_TEXT:
            raise ValueError(f"原文本超过 {MAX_TEXT} 字符，未生成部分汇总")
        if raw is None or isinstance(raw, str) and not raw.strip():
            for count in counts:
                count.blank += weight
            return
        if not isinstance(raw, str):
            for count in counts:
                count.invalid += weight
            return
        text = raw.strip()
        if self.match is not None:
            words = self.match(text)
        else:
            self.work += len(text) * (len(rules.words) + 1)
            if self.work > MAX_SCAN_WORK:
                raise ValueError("文本复核扫描预算不足，请缩小范围；未生成部分汇总")
            words = [_occurrences(text, word) for word in rules.words]
        for count in counts:
            if self.retain_distinct and text not in count.distinct:
                self.stored += 4 * len(text) + 112
                if self.stored > MAX_DISTINCT_BYTES:
                    raise ValueError("可精确核对的不同文本超出上限，请缩小范围")
                count.distinct.add(text)
            count.short += weight * is_short(text, rules.short_max)
            count.exact += weight * (text == rules.exact)
            count.hits += weight * any(words)
            for stat, n in zip(count.terms, words, strict=True):
                stat[0] += weight * bool(n)
                stat[1] += weight * n

    def public_keys(self):
        rules = self.rules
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
        return sorted(public_keys, key=lambda item: tuple((v is None, v or "") for v in item[0]))

    def finish(self):
        rules = self.rules
        groups, word_rows = [], []
        for shown, key in self.public_keys():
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


def word_slots(words):
    if not isinstance(words, list) or len(words) > 20 or any(not isinstance(w, str) or not w.strip() for w in words):
        return ()
    return range(1, len(set(w.strip() for w in words)) + 1)


class MemberReview:
    """Use the same scoped scan for ordinary text coverage and exact members."""

    def __init__(self, rules, *, profile=None, checkpoint=None):
        self.rules = rules
        self.budget = MemberBudget.deployment()
        self.matcher = MemberWordWork(rules, self.budget.word_work)
        self.all = Review(rules, retain_distinct=False, match=self.matcher.match)
        self.confirmed = Review(rules, retain_distinct=False, match=self.matcher.match)
        self.index = ExactMemberRange(profile, disk_limit=self.budget.spool_bytes)
        self.checkpoint = checkpoint
        self.eligible = self.uncertain = 0

    def add(self, source):
        self.budget.check_scan(self.all.total.rows + 1)
        rules, members = self.rules, self.rules.members
        reporting_key = self.all.key(source)
        body = _source(source, rules.content)
        self.all.add_values(reporting_key, body, weight=1)
        site, device = (_source(source, field) for field in (members.site, members.device))
        month = calendar_month(_source(source, members.month)) if members.month else ""
        if (not isinstance(body, str) or not _group_key(site) or not _group_key(device)):
            self.uncertain += 1
            return
        reason, key = members.policy.bind(body, body, scalar(site), scalar(device), month)
        if key is None:
            self.uncertain += 1
            return
        self.eligible += 1
        self.index.add(key, json.dumps(reporting_key, ensure_ascii=False, separators=(",", ":")))

    def _label_ranks(self, review):
        if "theme" not in self.rules.axes:
            return {}
        pos = self.rules.axes.index("theme")
        groups = {}
        for key, stats in review.groups.items():
            if key[pos] is not None and stats.rows:
                scope = key[:pos] + key[pos+1:]
                groups.setdefault(scope, {})[key] = stats.rows
        ranks = {}
        for counts in groups.values():
            by_size = {size: rank for rank, size in enumerate(sorted(set(counts.values()), reverse=True), 1)}
            ranks.update({key: by_size[n] for key, n in counts.items()})
        return ranks

    def finish(self):
        # Unknown key/text evidence can change group membership. Do not publish
        # any inferred duplicate denominator, even if the known subset has no groups.
        if not self.uncertain:
            for i, (body, bucket, amount) in enumerate(self.index.members(self.rules.members.policy.minimum), 1):
                fields = json.loads(bucket)
                key = tuple(tuple(value) if isinstance(value, list) else value for value in fields)
                self.confirmed.add_values(key, body, weight=amount)
                if self.checkpoint is not None and i % 512 == 0:
                    self.checkpoint()
        group_rows, word_rows, wide_rows = [], [], []
        public_keys = self.all.public_keys()
        for scope, review in (("all", self.all), ("exact_members", self.confirmed)):
            known = scope == "all" or not self.uncertain
            ranks = self._label_ranks(review) if known else {}
            empty = review._counts()
            for shown, key in public_keys:
                counts = review.groups.get(key, empty)
                samples = counts.rows
                valid = samples - counts.blank - counts.invalid
                row = {
                    "record_scope": scope, **dict(zip(self.rules.axes, shown, strict=True)),
                    "sample_size": samples if known else None, "valid_text_rows": valid if known else None,
                    "label_rank": ranks.get(key),
                    "status": ("unavailable" if not known else "empty_scope" if not samples
                               else "no_valid_text" if not valid else "ok"),
                }
                group_rows.append(row)
                wide = dict(row)
                for slot, (matches, occurrences) in enumerate(counts.terms, 1):
                    measures = {
                        "matching_records": matches if known and (valid or not samples) else None,
                        "overlap_occurrences": occurrences if known and (valid or not samples) else None,
                        "hit_pct": matches / valid * 100 if known and valid else None,
                    }
                    word_rows.append({**row, "word_slot": slot, **measures})
                    wide.update({f"word_{slot}_{name}": count for name, count in measures.items()})
                wide_rows.append(wide)
        note = ("词表只对同一授权读集核对；命中记录和重叠出现次数分列，比例分母为本范围具可核验正文的记录数。"
                "精确范围按站点、设备、完整原文和所选窗口判定，按每行自身标签归属。"
                "排名在各范围和其他选定分组内按样本数降序，同数同名次。只输出批准的标签或当次匿名代号、词位及计数。")
        if self.uncertain:
            note += " 有记录缺少可判成员的键、账期或正文；成员分母和命中未知，不填零。"
        status = "unavailable" if self.uncertain else "ok" if self.all.total.rows else "empty_scope"
        return {
            "topic_text_review": True, MEMBERS: True, "scope": note, "complete": True, "approximate": False,
            MEMBER_GROUPS: group_rows, MEMBER_WORDS: word_rows, MEMBER_WIDE: wide_rows,
            MEMBER_SCOPES: [{"status": status, "input_rows": self.all.total.rows, "eligible_rows": self.eligible,
                             "unknown_rows": self.uncertain,
                             "member_rows": None if self.uncertain else self.confirmed.total.rows,
                             "window": self.rules.members.policy.window, "note": note,
                             "word_work": self.matcher.work, **self.budget.signature(), **self.index.usage()}],
            "rowset_coverage": {name: "limited" if self.uncertain and name != MEMBER_SCOPES else "complete"
                                for name in MEMBER_ROWSETS},
        }

    def close(self):
        try:
            self.index.close()
        finally:
            self.matcher.close()
