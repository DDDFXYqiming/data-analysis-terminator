from __future__ import annotations

import json
from statistics import fmean, pstdev
from typing import Any

from terminator.analysis.metrics.standalone._categories import category_counts, category_filters
from terminator.analysis.metrics.standalone.configurable_daily_common import as_bool
from terminator.config.schema import MetricDefinition


class Module:
    module = "anomaly_province"
    PARAM_KEYS = (
        "allowed_regions", "anomaly_z", "category_field", "label_field", "llm_enabled",
        "prompt", "province_field", "province_size", "reference_prompt", "reference_value",
        "target_value",
    )

    def build_query(self, definition: MetricDefinition, context: dict[str, Any]) -> dict[str, Any]:
        params = definition.params
        terms = {"field": params.get("province_field", "region"), "size": int(params.get("province_size", 50))}
        if params.get("allowed_regions"):
            terms["include"] = params["allowed_regions"]
        labels = as_bool(params.get("llm_enabled", False)) and not context.get("skip_llm")
        return {
            "size": 0,
            "query": dict(context.get("query") or {"match_all": {}}),
            "aggs": {definition.id: {"terms": terms, "aggs": category_filters(params, labels)}},
        }

    def normalize(self, definition: MetricDefinition, response: dict[str, Any], context: dict[str, Any]) -> dict:
        buckets = response.get("aggregations", {}).get(definition.id, {}).get("buckets", [])
        rows = []
        labels = {}
        for bucket in buckets:
            total = bucket["doc_count"]
            counts = category_counts(bucket)
            rows.append({
                "province": bucket["key"], "total": total, **counts,
                "target_rate": round(counts["target"] / total * 100, 2) if total else 0.0,
            })
            for group in counts:
                items = bucket.get(group, {}).get("labels", {}).get("buckets", [])
                labels[bucket["key"], group] = {item["key"]: item["doc_count"] for item in items}
        rows.sort(key=lambda row: -row["total"])
        rates = [row["target_rate"] for row in rows]
        mean = fmean(rates) if rates else 0.0
        std = pstdev(rates) if rates else 0.0
        limit = float(definition.params.get("anomaly_z", 1.5))
        anomalies = []
        for row in rows:
            z = (row["target_rate"] - mean) / std if std else 0.0
            if std and abs(z) >= limit:
                anomalies.append({**row, "z_score": round(z, 2), "anomaly": "高于均值" if z > 0 else "低于均值"})
        anomalies.sort(key=lambda row: -abs(row["z_score"]))
        result = {
            "id": definition.id, "rows": rows, "anomalies": anomalies, "avg_rate": round(mean, 2),
            "province_count": len(rows), "llm_analysis": "", "reference_analysis": "",
        }
        params = definition.params
        if context.get("skip_llm") or not as_bool(params.get("llm_enabled", False)):
            return result
        from terminator.llm_client import get_llm_client

        reference = sorted((row for row in rows if row["reference"]), key=lambda row: -row["reference"])
        for group, data, prompt_key, key, default in (
            ("target", anomalies[:5], "prompt", "llm_analysis", "依据占比、Z 值和标签分布描述异常组，区分高低方向。"),
            ("reference", reference[:3], "reference_prompt", "reference_analysis", "概括对照类别集中在哪些组和标签。"),
        ):
            if not data:
                continue
            payload = [{**row, "labels": labels[row["province"], group]} for row in data]
            template = str(params.get(prompt_key) or (default + "只引用已提供的数据。\n{payload}"))
            prompt = template.replace("{payload}", json.dumps(payload, ensure_ascii=False))
            result[key] = get_llm_client().chat(prompt).strip()
        return result
