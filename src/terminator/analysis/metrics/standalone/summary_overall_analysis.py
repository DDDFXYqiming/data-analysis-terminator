from __future__ import annotations

import json
from datetime import date, timedelta
from typing import Any

from terminator.analysis.metrics.standalone._categories import category_counts, category_filters
from terminator.analysis.metrics.standalone.configurable_daily_common import as_bool
from terminator.config.schema import MetricDefinition


def _date_text(value: date | None) -> str:
    return f"{value.month}月{value.day}日" if value else ""


def _terms(field, size, **aggs):
    return {"terms": {"field": field, "size": size}, **({"aggs": aggs} if aggs else {})}


def _pairs(bucket):
    return [(item["key"], item["doc_count"]) for item in bucket["buckets"]]


class Module:
    module = "summary_overall_analysis"
    PARAM_KEYS = (
        "category_field", "data_source_template", "hotspot_fixed_template", "label_field",
        "llm_enabled", "overall_template", "phase_mode", "prompt", "province_field",
        "province_size", "reference_value", "region_template", "source_field", "target_value", "time_field",
    )

    def build_query(self, definition: MetricDefinition, context: dict[str, Any]) -> dict[str, Any]:
        params = definition.params
        source = params.get("source_field", "source")
        time_field = params.get("time_field", "timestamp")
        region = params.get("province_field", "region")
        label = params.get("label_field", "label")
        return {
            "size": 0,
            "track_total_hits": True,
            "query": dict(context.get("query") or {"match_all": {}}),
            "aggs": {
                definition.id: {
                    "filter": {"match_all": {}},
                    "aggs": {
                        **category_filters(params),
                        "daily": {"date_histogram": {
                            "field": time_field, "calendar_interval": "day", "format": "yyyy-MM-dd", "min_doc_count": 1,
                        }},
                        "sources": _terms(source, 10, labels=_terms(label, 5)),
                        "regions": _terms(region, int(params.get("province_size", 50))),
                    },
                }
            },
        }

    @staticmethod
    def _phases(start: date, end: date, mode: str) -> dict:
        days = (end - start).days + 1
        if mode != "thirds" or days < 3:
            return {"全期": (start, end + timedelta(days=1))}
        third = timedelta(days=days // 3)
        return {
            "前期": (start, start + third),
            "中期": (start + third, start + third * 2),
            "后期": (start + third * 2, end + timedelta(days=1)),
        }

    def _breakdown(self, params, context, start, end):
        if not start or not end:
            return {}
        phases = self._phases(start, end, params.get("phase_mode", "thirds"))
        time_field = params.get("time_field", "timestamp")
        intervals = {
            name: {"range": {time_field: {"gte": a.isoformat(), "lt": b.isoformat()}}}
            for name, (a, b) in phases.items()
        }
        body = {
            "size": 0, "query": dict(context.get("query") or {"match_all": {}}),
            "aggs": {
                "phases": {
                    "filters": {"filters": intervals},
                    "aggs": {
                        "labels": _terms(params.get("label_field", "label"), 20),
                        "regions": _terms(params.get("province_field", "region"), int(params.get("province_size", 50))),
                    },
                }
            },
        }
        result = context["es"].search(index=context["es_index"], body=body)
        if result.get("timed_out") or result.get("_shards", {}).get("failed"):
            raise RuntimeError("阶段统计未完整返回")
        return result["aggregations"]["phases"]["buckets"]

    def normalize(self, definition: MetricDefinition, response: dict[str, Any], context: dict[str, Any]) -> dict:
        params = definition.params
        raw = response["aggregations"][definition.id]
        total = raw["doc_count"]
        daily = raw["daily"]["buckets"]
        start = date.fromisoformat(daily[0]["key_as_string"]) if daily else None
        end = date.fromisoformat(daily[-1]["key_as_string"]) if daily else None
        stats = {
            "total": total, "n_days": len(daily),
            "start_date_text": _date_text(start), "end_date_text": _date_text(end),
        }
        for key, count in category_counts(raw).items():
            stats[key] = count
            stats[key + "_pct"] = round(count / total * 100, 1) if total else 0
            stats["avg_daily_" + key] = round(count / len(daily)) if daily else 0
        sources = [
            {
                "name": b["key"], "count": b["doc_count"],
                "pct": round(b["doc_count"] / total * 100, 1) if total else 0,
                "top_labels": _pairs(b["labels"]),
            }
            for b in raw["sources"]["buckets"]
        ]
        phases = self._breakdown(params, context, start, end)
        labels = {k: dict(_pairs(v["labels"])) for k, v in phases.items()}
        trends = [
            {"label": name, **{key: values.get(name, 0) for key, values in labels.items()}}
            for name in {label for values in labels.values() for label in values}
        ]
        trends.sort(key=lambda row: (-sum(row[key] for key in labels), str(row["label"])))
        regions = {
            "overall_top10": _pairs(raw["regions"]),
            "phases_top10": {k: _pairs(v["regions"]) for k, v in phases.items()},
        }
        hotspot = self._hotspot_fixed_values({"trends": trends if "中期" in phases else []})

        def render(key, fields):
            return str(params.get(key) or "").format(**fields)

        text = render("hotspot_fixed_template", hotspot)
        if trends and not context.get("skip_llm") and as_bool(params.get("llm_enabled", False)):
            from terminator.llm_client import get_llm_client

            tpl = str(params.get("prompt") or "按阶段概括主要标签的变化，引用统计值，避免推断原因。\n{payload}")
            prompt = tpl.replace("{fixed_label}", str(hotspot["top_increased_label"]))
            prompt = prompt.replace("{payload}", json.dumps(trends[:10], ensure_ascii=False))
            text += get_llm_client().chat(prompt).strip()
        return {
            "id": definition.id, "stats": stats,
            "overall_text": render("overall_template", stats),
            "data_source_text": render("data_source_template", self._data_source_values({"sources": sources})),
            "hotspot_text": text, "region_text": render("region_template", self._region_values(regions)),
        }

    @staticmethod
    def _data_source_values(ds: dict) -> dict:
        srcs = ds.get("sources", [])
        s1 = srcs[0] if len(srcs) > 0 else {}
        s2 = srcs[1] if len(srcs) > 1 else {}
        def _top(src, i):
            labels = src.get("top_labels", [])
            return labels[i][0] if len(labels) > i else "其他"
        return {
            "source1_name": s1.get("name", ""),
            "source1_count": s1.get("count", 0),
            "source1_pct": s1.get("pct", 0),
            "source2_name": s2.get("name", ""),
            "source2_count": s2.get("count", 0),
            "source2_pct": s2.get("pct", 0),
            "source1_top1": _top(s1, 0),
            "source1_top2": _top(s1, 1),
            "source2_top1": _top(s2, 0),
            "source2_top2": _top(s2, 1),
        }

    @staticmethod
    def _hotspot_fixed_values(hs: dict) -> dict:
        trends = hs.get("trends", [])
        increased = sorted(trends, key=lambda x: x["中期"] - x["前期"], reverse=True)
        top = increased[0] if increased else {}
        return {
            "top_increased_label": top.get("label", ""),
            "early_count": top.get("前期", 0),
            "mid_count": top.get("中期", 0),
        }

    @staticmethod
    def _region_values(reg: dict) -> dict:
        overall_top = reg.get("overall_top10", [])
        early_top = reg.get("phases_top10", {}).get("前期", [])
        late_top = reg.get("phases_top10", {}).get("后期", [])

        def _prov(lst, i):
            return lst[i][0] if len(lst) > i else "其他"

        overall_top3 = {p for p, _ in overall_top[:3]}
        late_dict = {p: c for p, c in late_top}

        decline_candidates = []
        for prov, early_cnt in early_top[:10]:
            if prov in overall_top3:
                continue
            late_cnt = late_dict.get(prov, 0)
            if early_cnt > 0:
                drop_pct = (late_cnt - early_cnt) / early_cnt
                decline_candidates.append((prov, early_cnt, late_cnt, drop_pct))
        decline_candidates.sort(key=lambda x: x[3])

        return {
            "top1": _prov(overall_top, 0),
            "top2": _prov(overall_top, 1),
            "top3": _prov(overall_top, 2),
            "early_top1": _prov(early_top, 0),
            "early_top2": _prov(early_top, 1),
            "early_top3": _prov(early_top, 2),
            "decline_top1": decline_candidates[0][0] if decline_candidates else "其他",
            "decline_top2": decline_candidates[1][0] if len(decline_candidates) > 1 else "其他",
            "decline_top3": decline_candidates[2][0] if len(decline_candidates) > 2 else "其他",
        }
