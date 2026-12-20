from __future__ import annotations

from pathlib import Path
from typing import Any

from terminator.analysis.metrics.standalone import history_list
from terminator.config.schema import MetricDefinition


class Module:
    module = "history_compare"
    PREVIEW_WITHOUT_QUERY = True
    PARAM_KEYS = (
        "history_items",
        "history_evidence_source",
        "history_evidence_version",
        "history_match_mode",
        "source_columns",
        "source_sheet",
        "content_field",
        "limit",
        "object_field",
        "phrase_field",
        "province_field",
        "province_scope",
        "source_path",
        "status_labels",
        "theme_field",
        "top_count",
    )

    PARAM_SCHEMA = {
        "history_evidence_source": {"type": "string", "desc": "同方案历史资料",
                                    "formOmit": "由历史资料面板选择"},
        "history_evidence_version": {"type": "integer", "desc": "固定历史资料版本",
                                     "formOmit": "由历史资料面板选择"},
        "history_items": {"type": "object", "desc": "用户选择并映射的历史清单",
                          "formOmit": "由历史清单面板配置"},
        "history_match_mode": {"type": "enum", "options": [history_list.CHANNELS, history_list.EXACT_LABEL],
                               "desc": "历史核对口径", "formOmit": "由历史清单面板选择"},
        "source_path": {"type": "string", "desc": "旧方案历史来源", "formOmit": "仅沿用旧配置，不接受输入路径"},
        "source_sheet": {"type": "string", "desc": "旧清单工作表", "formOmit": "新清单直接选择工作表"},
        "source_columns": {"type": "object", "desc": "旧表头映射", "formOmit": "新清单直接选择列"},
        "phrase_field": {"type": "string", "desc": "旧清单短语列", "formOmit": "新清单直接选择列"},
        "status_labels": {"type": "object", "desc": "旧状态标签", "formOmit": "保留旧方案的标签设置"},
        "province_scope": {"type": "any", "desc": "旧区域设置", "formOmit": "新清单按各行指定的同省范围"},
        "province_field": {"type": "string", "desc": "明细省区字段"},
        "content_field": {"type": "string", "desc": "明细正文全文检索字段"},
        "theme_field": {"type": "string", "desc": "明细主题精确值字段"},
        "object_field": {"type": "string", "desc": "明细对象精确值字段"},
        "top_count": {"type": "integer", "desc": "排行榜最多展示多少条"},
    }

    @staticmethod
    def _trusted_legacy(definition, context):
        raw = definition.text_param("source_path").strip()
        if not raw:
            return True
        if not context.get("profile_path"):
            return False
        configured = Path(raw)
        profile = Path(context["profile_path"]).resolve()
        source = configured.resolve() if configured.is_absolute() or configured.parts[0] == "profiles" else (profile / configured).resolve()
        bundled = Path(__file__).resolve().parents[5] / "profiles" / "_mock_assets"
        bundled_source = (profile.parent.name == "profiles" and source.parent == bundled and
                          source.name == f"{profile.name}_history.xlsx" and profile.name.startswith("mock_"))
        return source.suffix.lower() == ".xlsx" and (source.is_relative_to(profile) or bundled_source)

    def _legacy_rows(self, definition, context):
        if not self._trusted_legacy(definition, context):
            return None, []
        raw = definition.text_param("source_path").strip()
        path = Path(raw)
        if raw and not path.is_absolute() and path.parts[0] != "profiles":
            definition = MetricDefinition(id=definition.id, module=definition.module, inputs=definition.inputs,
                                          params={**definition.params, "source_path": str(Path(context["profile_path"]) / path)})
        return self._rows(definition)

    def _load_rows(self, path: Path, phrase_field: str, *, sheet_name: str) -> list[dict[str, str]]:
        import openpyxl

        book = openpyxl.load_workbook(path, read_only=True, data_only=True)
        try:
            sheet = book[sheet_name] if sheet_name else book.active
            values = list(sheet.iter_rows(values_only=True))
        finally:
            book.close()
        if not values:
            raise ValueError("旧历史清单没有可用表头，请重新选择来源")
        header = [str(value or "").strip() for value in values[0]]
        if phrase_field not in header:
            raise ValueError("旧历史清单缺少已配置的短语列，请重新选择来源")
        rows = []
        for line in values[1:]:
            record = {header[i]: str(value or "").strip() for i, value in enumerate(line) if i < len(header)}
            if record.get(phrase_field):
                rows.append(record)
        return rows

    def _rows(self, definition: MetricDefinition) -> tuple[Path | None, list[dict[str, str]]]:
        params = definition.params
        path = Path(definition.text_param("source_path"))
        if not path.is_file():
            return None, []
        rows = self._load_rows(
            path, str(params.get("phrase_field", "匹配短语")), sheet_name=definition.text_param("source_sheet")
        )

        columns = {
            "year": "年份", "category": "分类", "problem": "问题内容",
            "province": "区域", "resolved": "上期是否已解决",
            **definition.map_param("source_columns"),
        }
        for row in rows:
            row.update({key: row.get(header, "") for key, header in columns.items()})
        return path, rows

    def _clause(self, phrase: str, content_field: str, theme_field: str, object_field: str) -> list[dict[str, Any]]:
        return [
            {"match_phrase": {content_field: phrase}},
            {"term": {theme_field: phrase}},
            {"term": {object_field: phrase}},
        ]

    @staticmethod
    def _province_counts(rows: list[dict[str, Any]]) -> dict[str, int]:
        counts: dict[str, int] = {}
        for row in rows:
            for name in str(row.get("province") or "").split():
                if name:
                    counts[name] = counts.get(name, 0) + 1
        return counts

    @staticmethod
    def _evidence_definition(definition, context):
        from terminator.data import auxiliary_evidence as evidence

        params = definition.params
        if (history_list.match_mode(params) != history_list.EXACT_LABEL or params.get("history_items") is not None
                or params.get("source_path") or params.get("scope", "default") != "default"):
            raise ValueError("版本化历史资料只用于当前方案的精确标签核对，不能另混用内嵌条目或旧路径")
        snapshot = evidence.snapshot_for(definition, context)
        rows = ([{k: v for k, v in row.items() if k != "ref" and v is not None}
                 for row in snapshot.rows] if snapshot is not None else None)
        bound = MetricDefinition(id=definition.id, module=definition.module, inputs=definition.inputs,
                                 params={**params, "history_items": {"rows": rows} if rows is not None else None})
        return bound, snapshot

    def build_query(self, definition: MetricDefinition, context: dict[str, Any]) -> dict[str, Any] | None:
        params = definition.params
        if params.get("history_evidence_source"):
            pinned, _ = self._evidence_definition(definition, context)
            return history_list.exact_query(pinned, context)
        if history_list.match_mode(params) == history_list.EXACT_LABEL:
            return history_list.exact_query(definition, context)
        if "history_items" in params:
            return history_list.query(definition, context)
        _, rows = self._legacy_rows(definition, context)
        if not rows:
            return None
        content_field = str(params.get("content_field", "content"))
        theme_field = str(params.get("theme_field", "topic"))
        object_field = definition.text_param("object_field").strip()
        province_field = str(params.get("province_field", "region"))
        phrase_field = str(params.get("phrase_field", "匹配短语"))
        if not object_field:
            filters = {}
            for index, row in enumerate(rows):
                phrase = row.get(phrase_field, "")
                wildcard = {"wildcard": {content_field: {"value": "*%s*" % phrase, "case_insensitive": True}}}
                key = "h%03d" % index
                filters[key] = wildcard
                filters[key + "_p"] = {"bool": {"filter": [wildcard, {"term": {province_field: row.get("province", "")}}]}}
                filters[key + "_t"] = {"bool": {"filter": [wildcard, {"term": {theme_field: phrase}}]}}
            return {
                "size": 0,
                "track_total_hits": True,
                "query": {"bool": {
                    "filter": [context.get("query") or {"match_all": {}}],
                    "should": [value for value in filters.values() if "wildcard" in value],
                    "minimum_should_match": 1,
                }},
                "aggs": {"history": {"filters": {"filters": filters}}},
            }
        phrases = list(dict.fromkeys(row[phrase_field] for row in rows))
        phrase_filters: dict[str, Any] = {}
        province_filters: dict[str, Any] = {}
        for index, phrase in enumerate(phrases):
            phrase_filters["p%03d" % index] = {"match_phrase": {content_field: phrase}}
        for index, row in enumerate(rows):
            province = row.get("province", "").split()
            if not province:
                continue
            province_filters["r%03d" % index] = {
                "bool": {
                    "filter": [
                        {"match_phrase": {content_field: row.get(phrase_field, "")}},
                        {"term": {province_field: province[0]}},
                    ]
                }
            }
        should = [clause for phrase in phrases for clause in self._clause(phrase, content_field, theme_field, object_field)]
        return {
            "size": 0,
            "track_total_hits": True,
            "query": {"bool": {
                "filter": [context.get("query") or {"match_all": {}}],
                "should": should, "minimum_should_match": 1,
            }},
            "aggs": {
                "history_phrase": {"filters": {"filters": phrase_filters}},
                **({"history_province": {"filters": {"filters": province_filters}}} if province_filters else {}),
                "history_theme": {"terms": {"field": theme_field, "size": max(64, len(phrases)), "include": phrases}},
                "history_object": {"terms": {"field": object_field, "size": max(64, len(phrases)), "include": phrases}},
            },
        }

    def normalize(self, definition: MetricDefinition, response: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        params = definition.params
        if params.get("history_evidence_source"):
            pinned, snapshot = self._evidence_definition(definition, context)
            value = history_list.exact_result(pinned, response)
            value["source_version"] = snapshot.version if snapshot is not None else None
            if snapshot is None:
                value["data_gap"] = "同方案历史资料版本不可用，没有回退到别的版本或其它路径"
            else:
                for row, material in zip(value["exact_label_rows"], snapshot.rows, strict=True):
                    row["evidence_ref"] = material["ref"]
                    row["source_version"] = snapshot.version
            return value
        if history_list.match_mode(params) == history_list.EXACT_LABEL:
            return history_list.exact_result(definition, response)
        if "history_items" in params:
            return history_list.result(definition, response)
        path, rows = self._legacy_rows(definition, context)
        if not rows:
            return history_list.unavailable(
                definition, "empty" if path else "unconnected",
                "已接入空历史清单，没有历史事项可核对" if path else "历史清单未接入，不能判断本期是否重现",
            )
        phrase_field = str(params.get("phrase_field", "匹配短语"))
        phrases = list(dict.fromkeys(row[phrase_field] for row in rows))
        aggs = response.get("aggregations") or {}
        legacy = not definition.text_param("object_field").strip()
        legacy_buckets = (aggs.get("history") or {}).get("buckets") or {}
        phrase_buckets = (aggs.get("history_phrase") or {}).get("buckets") or {}
        province_buckets = (aggs.get("history_province") or {}).get("buckets") or {}
        theme_counts = {str(item.get("key")): int(item.get("doc_count") or 0) for item in (aggs.get("history_theme") or {}).get("buckets") or []}
        object_counts = {str(item.get("key")): int(item.get("doc_count") or 0) for item in (aggs.get("history_object") or {}).get("buckets") or []}
        labels = dict(params.get("status_labels") or {})
        active_label = str(labels.get("active") or "本期仍发生")
        absent_label = str(labels.get("absent") or "本期未出现")
        theme_label = str(labels.get("theme_hit") or "主题命中")
        text_label = str(labels.get("text_hit") or "正文命中")
        object_label = str(labels.get("object_hit") or "业务对象命中")
        limit = int(params.get("limit", 200))
        phrase_index = {phrase: index for index, phrase in enumerate(phrases)}
        items = []
        for index, row in enumerate(rows):
            phrase = row.get(phrase_field, "")
            phrase_count = int(((phrase_buckets.get("p%03d" % phrase_index.get(phrase, -1)) or {}).get("doc_count")) or 0)
            province_count = int(((province_buckets.get("r%03d" % index) or {}).get("doc_count")) or 0)
            theme_count = int(theme_counts.get(phrase, 0))
            object_count = int(object_counts.get(phrase, 0))
            if legacy:
                key = "h%03d" % index
                phrase_count = int(legacy_buckets.get(key, {}).get("doc_count", 0))
                province_count = int(legacy_buckets.get(key + "_p", {}).get("doc_count", 0))
                theme_count = int(legacy_buckets.get(key + "_t", {}).get("doc_count", 0))
            total = phrase_count if legacy else phrase_count + theme_count + object_count
            matched = []
            if phrase_count and not (legacy and theme_count):
                matched.append(text_label)
            if theme_count:
                matched.append(theme_label)
            if object_count:
                matched.append(object_label)
            items.append({
                "year": row.get("year", ""),
                "category": row.get("category", ""),
                "problem": row.get("problem", ""),
                "phrase": phrase,
                "province": row.get("province", ""),
                "history_resolved": row.get("resolved", ""),
                "count": total,
                "phrase_count": phrase_count,
                "province_count": province_count,
                "theme_count": theme_count,
                "object_count": object_count,
                "current_status": active_label if total else absent_label,
                "match_type": "、".join(matched),
            })
        active_rows = sorted(
            (row for row in items if row["count"]),
            key=lambda row: (-row["count"], "" if legacy else row["phrase"]),
        )
        phrase_rows: dict[str, dict[str, Any]] = {}
        for item in items:
            bucket = phrase_rows.setdefault(item["phrase"], {"phrase": item["phrase"], "count": item["count"], "theme_count": item["theme_count"], "phrase_count": item["phrase_count"], "object_count": item["object_count"], "items": 0, "years": []})
            bucket["items"] += 1
            if item["year"] not in bucket["years"]:
                bucket["years"].append(item["year"])
        ordered_phrases = sorted(phrase_rows.values(), key=lambda item: (-item["count"], item["phrase"]))
        unresolved = [item for item in active_rows if item["history_resolved"] == "否"]
        resolved_active = [item for item in active_rows if item["history_resolved"] == "是"]
        hits_total = (response.get("hits") or {}).get("total") or 0
        total_matches = int(hits_total.get("value") if isinstance(hits_total, dict) else hits_total)
        return {
            "id": definition.id,
            "rows": active_rows[:limit],
            "all_rows": items if legacy else sorted(items, key=lambda item: (-item["count"], item["phrase"])),
            "total_items": len(items),
            "active_items": len(active_rows),
            "absent_items": len(items) - len(active_rows),
            "unresolved_active": len(unresolved),
            "resolved_active": len(resolved_active),
            "top_rows": active_rows[: int(params.get("top_count", 10))],
            "top_provinces": "、".join(sorted({row["province"] for row in active_rows if row["province"]})[:12]) if legacy else "、".join(
                name for name, _ in sorted(
                    self._province_counts(active_rows).items(), key=lambda pair: (-pair[1], pair[0])
                )[:8]
            ),
            "total_matches": total_matches,
            "text_active_items": len([item for item in items if item["phrase_count"]]),
            "theme_active_items": len([item for item in items if item["theme_count"]]),
            "object_active_items": len([item for item in items if item["object_count"]]),
            "matched_volume": sum(item["count"] for item in active_rows),
            "phrase_rows": ordered_phrases,
            "available": True,
            "source_state": "legacy",
            "source_path": str(path),
        }
