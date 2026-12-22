from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any

from terminator.analysis.metrics.standalone._record_scan import RecordCollector, label_map, label_text, labels, scan_query
from terminator.analysis.metrics.standalone import topic_text_review as text_review
from terminator.config.schema import MetricDefinition

_FIELDS = {
    "flag_field": "flag",
    "theme_field": "topic",
    "object_field": "object",
    "province_field": "region",
    "category_field": "category",
    "category_two_field": "subcategory",
    "content_field": "content",
}
_STAGE_ROWS = 200


def _fields(definition: MetricDefinition) -> dict[str, str]:
    return {key: definition.text_param(key, default=value) for key, value in _FIELDS.items()}


def _stage(theme: str, texts: list[str], marks: dict[str, Any], total: int) -> str:
    joined = " ".join(texts)
    for rule in marks.get("stage_rules") or []:
        keywords = [str(item) for item in (rule or {}).get("keywords") or []]
        if sum(joined.count(keyword) for keyword in keywords) >= max(2, total // 10):
            return str((rule or {}).get("name") or "")
    for rule in marks.get("stage_theme_rules") or []:
        keywords = [str(item) for item in (rule or {}).get("keywords") or []]
        if any(keyword in theme for keyword in keywords):
            return str((rule or {}).get("name") or "")
    return str(marks.get("stage_default") or "")


def matched_count(facts: dict[str, Any]) -> int:
    return sum(item["count"] for item in facts["ranked"])


class Module:
    module = "topic_facts"
    PARAM_SCHEMA = {
        **{name: {"type": "string", "desc": label, "fieldType": "any"} for name, label in zip(
            _FIELDS, ("状态标记", "脱敏主题", "业务对象", "地区", "一级分类", "二级分类", "正文"), strict=True
        )},
        "fallback_labels": {"type": "array", "itemType": "string", "desc": "旧主题统计的兜底标签"},
        "fallback_objects": {"type": "array", "itemType": "string", "desc": "旧主题统计的兜底对象"},
        **text_review.PARAMS,
    }
    PARAM_KEYS = ("unit_text", "region_unit", *PARAM_SCHEMA)

    def build_query(self, definition: MetricDefinition, context: dict[str, Any]) -> dict[str, Any]:
        rules = text_review.Rules.parse(definition.params, context.get("data_profile") or {})
        return scan_query(context, rules.source_fields() if rules else self.scan_fields(definition))

    def requires_exact_scan(self, definition: MetricDefinition) -> bool:
        return text_review.enabled(definition.params)

    def required_scan_field(self, definition: MetricDefinition) -> str:
        rules = text_review.Rules.parse(definition.params)
        return rules.content if rules else definition.text_param("theme_field", default=_FIELDS["theme_field"])

    def scan_fields(self, definition: MetricDefinition) -> list[str]:
        rules = text_review.Rules.parse(definition.params)
        return rules.source_fields() if rules else list(_fields(definition).values())

    def normalize(self, definition: MetricDefinition, response: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        return self.normalize_pages(definition, [response["hits"]["hits"]], context)

    def normalize_pages(self, definition: MetricDefinition, pages, context: dict[str, Any]) -> dict[str, Any]:
        collector = self.record_collector(definition, context)
        with collector:
            for page in pages:
                collector.consume(page)
            return collector.finish()

    def record_collector(self, definition: MetricDefinition, context: dict[str, Any]) -> RecordCollector:
        rules = text_review.Rules.parse({**definition.params, "inputs": definition.inputs},
                                       context.get("data_profile") or {})
        if rules:
            member_review = rules.members is not None
            collector = (text_review.MemberReview(rules, profile=context.get("profile_path"),
                                                  checkpoint=context.get("_scan_checkpoint"))
                         if member_review else text_review.Review(rules))

            def consume_review(page):
                for hit in page:
                    collector.add(hit.get("_source") or {})

            return RecordCollector(consume_review, lambda: {"id": definition.id, **collector.finish()},
                                   collector.close if member_review else None)
        fields = _fields(definition)
        theme_field = fields["theme_field"]
        object_field = fields["object_field"]
        province_field = fields["province_field"]
        category_field = fields["category_field"]
        category_two_field = fields["category_two_field"]
        content_field = fields["content_field"]
        new_theme = label_text(context, "new_theme_label")
        over24_label = label_text(context, "over24_label")
        fallback = set(
            definition.text_list_param("fallback_labels")
            or (context.get("data_profile") or {}).get("theme_fallbacks")
            or []
        )
        fallback_objects = set(definition.text_list_param("fallback_objects")) | {""}
        themes: dict[str, dict[str, Any]] = {}
        emerging: dict[tuple[str, str, str], list[Any]] = {}
        label_counts: Counter[str] = Counter()
        province_totals: Counter[str] = Counter()
        province_themes: dict[str, Counter[str]] = defaultdict(Counter)
        province_examples: dict[tuple[str, str], str] = {}
        over24_count = 0
        total = 0

        def consume(page):
            nonlocal over24_count, total
            for hit in page:
                row = hit.get("_source") or {}
                total += 1
                theme = str(row.get(theme_field) or "")
                label_counts[theme] += 1
                over24_count += bool(over24_label) and str(row.get(fields["flag_field"]) or "") == over24_label
                content = str(row.get(content_field) or "")
                obj = str(row.get(object_field) or "")
                province = str(row.get(province_field) or "")
                category = str(row.get(category_field) or "")
                category_two = str(row.get(category_two_field) or "")
                if province:
                    province_totals[province] += 1
                if theme and theme not in fallback:
                    if province:
                        province_themes[province][theme] += 1
                        province_examples.setdefault((province, theme), content[:60])
                    bucket = themes.get(theme)
                    if bucket is None:
                        bucket = themes[theme] = {
                            "count": 0,
                            "objects": Counter(),
                            "provinces": Counter(),
                            "categories": Counter(),
                            "contents": set(),
                            "texts": [],
                            "example": content[:160],
                            "example_province": province,
                            "composition": {},
                        }
                    bucket["count"] += 1
                    if obj not in fallback_objects:
                        bucket["objects"][obj] += 1
                    if province:
                        bucket["provinces"][province] += 1
                    bucket["categories"][category] += 1
                    bucket["contents"].add(hash(content.strip()))
                    if len(bucket["texts"]) < _STAGE_ROWS:
                        bucket["texts"].append(content)
                    key = (category, category_two, obj)
                    comp = bucket["composition"].get(key)
                    if comp is None:
                        bucket["composition"][key] = [1, content[:120], province]
                    else:
                        comp[0] += 1
                elif new_theme and theme == new_theme:
                    key = (category, category_two, obj)
                    comp = emerging.get(key)
                    if comp is None:
                        emerging[key] = [1, content[:160]]
                    else:
                        comp[0] += 1

        def finish():
            state = {
                "themes": themes,
                "emerging": emerging,
                "label_counts": label_counts,
                "province_totals": province_totals,
                "province_themes": province_themes,
                "province_examples": province_examples,
                "over24_count": over24_count,
                "total": total,
                "fallback": fallback,
            }
            return self._build(definition, state, context)

        return RecordCollector(consume, finish)

    def _build(
        self,
        definition: MetricDefinition,
        state: dict[str, Any],
        context: dict[str, Any],
    ) -> dict[str, Any]:
        unit = definition.text_param("unit_text", default="条")
        marks = labels(context)
        pending = label_map(context, "pending")
        sample_size = state["total"]
        ranked = []
        composition = {}
        for theme, bucket in sorted(state["themes"].items(), key=lambda item: -item[1]["count"]):
            objects = Counter(bucket["objects"])
            provinces = Counter(bucket["provinces"])
            categories = Counter(bucket["categories"])
            repeat = bucket["count"] - len(bucket["contents"])
            leading = provinces.most_common(3)
            ranked.append(
                {
                    "problem": theme,
                    "repeat_count": repeat,
                    "count": bucket["count"],
                    "share_pct": round(bucket["count"] / sample_size * 100, 2) if sample_size else 0,
                    "business_object": objects.most_common(1)[0][0] if objects else pending.get("object", ""),
                    "province_count": len(provinces),
                    "top_provinces": "、".join(name for name, _ in leading),
                    "province_detail": "共%d%s：%s" % (len(provinces), definition.text_param("region_unit", default="个区域"), "；".join(f"%s%d{unit}" % (name, count) for name, count in leading)),
                    "category": categories.most_common(1)[0][0] if categories else "",
                    "stage": _stage(theme, bucket["texts"], marks, bucket["count"]),
                    "example": bucket["example"],
                    "example_province": bucket.get("example_province", ""),
                }
            )
            composition[theme] = [
                {
                    "problem": theme,
                    "level1": level1,
                    "level2": level2,
                    "business_object": obj,
                    "count": count,
                    "example": example,
                    "province": province,
                }
                for (level1, level2, obj), (count, example, province) in sorted(
                    bucket["composition"].items(), key=lambda item: -item[1][0]
                )
            ]
        return {
            "id": definition.id,
            "ranked": ranked,
            "composition": composition,
            "province_totals": dict(state["province_totals"]),
            "province_themes": {province: dict(counter) for province, counter in state["province_themes"].items()},
            "province_examples": {"%s|%s" % key: value for key, value in state["province_examples"].items()},
            "emerging": [
                {
                    "category": category,
                    "category_two": category_two,
                    "business_object": obj,
                    "count": count,
                    "share_pct": round(count / sample_size * 100, 2) if sample_size else 0,
                    "example": example,
                }
                for (category, category_two, obj), (count, example) in sorted(
                    state["emerging"].items(), key=lambda item: -item[1][0]
                )
            ],
            "sample_size": sample_size,
            "label_counts": dict(state["label_counts"]),
            "fallback_labels": sorted(state["fallback"] - {""}),
            "over24_count": state["over24_count"],
        }
