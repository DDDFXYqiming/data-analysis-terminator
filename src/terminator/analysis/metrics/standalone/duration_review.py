"""Paired review of observed time inversions within the same scoped records."""
from __future__ import annotations

from bisect import insort
from collections import defaultdict
from dataclasses import dataclass


GROUP_FIELDS = ("month", "region", "topic")
COUNT_FIELDS = ("observed", "parseable", "reversed", "undetermined")
COMPARE_FIELDS = ("excluded", "marker_missing")
EVIDENCE_FIELDS = ("evidence_key", "started_at", "ended_at", "excluded")
GROUP_LIMIT = 150_000


@dataclass(frozen=True)
class ReviewRules:
    topic: str
    marker: str | None
    values: frozenset[str]
    evidence: str | None
    limit: int

    @classmethod
    def parse(cls, params):
        topic = params.get("duration_topic_field")
        marker = params.get("duration_exclude_field")
        evidence = params.get("duration_evidence_field")
        values = params.get("duration_exclude_values", [])
        limit = params.get("duration_evidence_limit", 20)
        if not isinstance(values, list) or any(
            not isinstance(value, str) or not value.strip() for value in values
        ):
            raise ValueError("倒挂复算的剔除值须为非空文本列表")
        if bool(marker) != bool(values):
            raise ValueError("倒挂复算须同时选择剔除标记字段和剔除值")
        if type(limit) is not int or not 1 <= limit <= 200:
            raise ValueError("倒挂脱敏证据行数须在 1 至 200 之间")
        if not topic:
            if marker or evidence or "duration_evidence_limit" in params:
                raise ValueError("配置倒挂复核时请先选择主题字段")
            return None
        if not params.get("duration_region_field"):
            raise ValueError("倒挂复核请同时选择地区和主题字段")
        return cls(topic, marker, frozenset(value.strip() for value in values), evidence, limit)


@dataclass
class Counts:
    observed: int = 0
    parseable: int = 0
    reversed: int = 0

    def add(self, state):
        self.observed += 1
        self.parseable += state in {"valid", "reversed"}
        self.reversed += state == "reversed"

    def export(self, prefix=""):
        pct = round(self.reversed / self.parseable * 100, 2) if self.parseable else None
        return {prefix + key: value for key, value in zip(
            (*COUNT_FIELDS, "inversion_pct"),
            (self.observed, self.parseable, self.reversed, self.observed - self.parseable, pct),
        )}


class PairedCounts:
    def __init__(self):
        self.original = Counts()
        self.retained = Counts()
        self.marker_missing = 0

    def add(self, state, excluded, marker_missing):
        self.original.add(state)
        if not excluded:
            self.retained.add(state)
        self.marker_missing += marker_missing

    def export(self):
        return {
            **self.original.export(),
            **self.retained.export("retained_"),
            "excluded": self.original.observed - self.retained.observed,
            "marker_missing": self.marker_missing,
        }


def _key(values):
    return tuple((value is None, value or "") for value in values)


class Review:
    def __init__(self, rules):
        self.rules = rules
        self.totals = PairedCounts()
        self.groups = defaultdict(PairedCounts)
        self.evidence = []

    def add(self, group, state, marker, evidence, start, end):
        missing = bool(self.rules.marker and marker is None)
        excluded = marker in self.rules.values
        if group not in self.groups and len(self.groups) >= GROUP_LIMIT:
            raise ValueError("倒挂复核分组过多，请缩小范围；未返回截断结果")
        self.totals.add(state, excluded, missing)
        self.groups[group].add(state, excluded, missing)
        if state != "reversed" or evidence is None:
            return
        # Keep a deterministic bounded prefix without accumulating the source rows.
        item = (_key(group), *group, evidence, start.isoformat() + "Z", end.isoformat() + "Z", excluded)
        if len(self.evidence) < self.rules.limit or item < self.evidence[-1]:
            insort(self.evidence, item)
            if len(self.evidence) > self.rules.limit:
                self.evidence.pop()

    def finish(self):
        omitted = self.totals.original.reversed - len(self.evidence)
        return {
            "inversion_totals": {
                **self.totals.export(),
                "evidence_omitted": omitted,
            },
            "inversion_rule_rows": [{
                "topic_field": self.rules.topic,
                "exclude_field": self.rules.marker,
                "exclude_values": "、".join(sorted(self.rules.values)) or None,
                "evidence_omitted": omitted,
            }],
            "inversion_rows": [
                {**dict(zip(GROUP_FIELDS, group)), **self.groups[group].export()}
                for group in sorted(self.groups, key=_key)
            ],
            "inversion_evidence": [
                dict(zip((*GROUP_FIELDS, *EVIDENCE_FIELDS), item[1:])) for item in self.evidence
            ],
        }
