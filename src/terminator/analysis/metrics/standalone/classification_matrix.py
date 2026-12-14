from __future__ import annotations

from typing import Any

from terminator.analysis.metrics.standalone._record_scan import province_names
from terminator.config.schema import MetricDefinition


class Module:
    module = "classification_matrix"
    PARAM_KEYS = (
        "content_field",
        "agree_map",
        "agreement",
        "all_inner",
        "basis_text",
        "disagree_size",
        "hit_fields",
        "hit_size",
        "inner_field",
        "inner_size",
        "order_field",
        "original_field",
        "outer_field",
        "outer_scope",
        "outer_size",
        "province_field",
        "suggested_field",
    )

    def build_query(self, definition: MetricDefinition, context: dict[str, Any]) -> dict[str, Any]:
        params = definition.params
        outer_field = str(params.get("outer_field", ""))
        inner_field = str(params.get("inner_field", ""))
        inner_aggs: dict[str, Any] = {}
        hit_fields = list(params.get("hit_fields") or [])
        if hit_fields:
            inner_aggs["docs"] = {
                "top_hits": {
                    "size": int(params.get("hit_size", 3)),
                    "_source": {"includes": hit_fields},
                }
            }
        return {
            "size": 0,
            "track_total_hits": True,
            "query": dict(context.get("query") or {"match_all": {}}),
            "aggs": {
                definition.id: {
                    "terms": {"field": outer_field, "size": int(params.get("outer_size", 50))},
                    "aggs": {
                        definition.id + "_inner": {
                            "terms": {"field": inner_field, "size": int(params.get("inner_size", 50))},
                            "aggs": inner_aggs,
                        }
                    },
                }
            },
        }

    def normalize(self, definition: MetricDefinition, response: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        params = definition.params
        total = response.get("hits", {}).get("total", {}).get("value", 0)
        buckets = response.get("aggregations", {}).get(definition.id, {}).get("buckets", [])
        inner_name = definition.id + "_inner"
        rows = []
        outer_totals = []
        for bucket in buckets:
            outer = str(bucket.get("key"))
            outer_count = bucket.get("doc_count", 0)
            inner_buckets = bucket.get(inner_name, {}).get("buckets", [])
            outer_totals.append({
                "outer": outer,
                "count": outer_count,
                "share_pct": round(outer_count / total * 100, 2) if total else 0,
                "inner_count": len(inner_buckets),
            })
            for sub in inner_buckets:
                rows.append({
                    "outer": outer,
                    "inner": str(sub.get("key")),
                    "count": sub.get("doc_count", 0),
                    "share_pct": round(sub.get("doc_count", 0) / outer_count * 100, 2) if outer_count else 0,
                    "outer_share_pct": round(sub.get("doc_count", 0) / outer_count * 100, 2) if outer_count else 0,
                    "global_share_pct": round(sub.get("doc_count", 0) / total * 100, 2) if total else 0,
                })
        outer_totals.sort(key=lambda row: -row["count"])
        inner_totals = {}
        for row in rows:
            inner_totals[row["inner"]] = inner_totals.get(row["inner"], 0) + row["count"]
        for row in rows:
            row["inner_share_pct"] = (
                round(row["count"] / inner_totals[row["inner"]] * 100, 2) if inner_totals.get(row["inner"]) else 0
            )
        counter = {(row["outer"], row["inner"]): row["count"] for row in rows}
        all_outer = [str(value) for value in (params.get("all_outer") or [])] or province_names(context)
        all_inner = [str(value) for value in (params.get("all_inner") or [])]
        if str(params.get("outer_scope") or "") == "present":
            all_outer = [row["outer"] for row in outer_totals]
        zero_rows = []
        matrix_rows = []
        if all_outer and all_inner:
            for outer in all_outer:
                for inner in all_inner:
                    count = counter.get((outer, inner), 0)
                    matrix_rows.append({"outer": outer, "inner": inner, "count": count})
                    if count == 0:
                        zero_rows.append({"outer": outer, "inner": inner, "count": 0})
        zero_by_inner = {}
        for row in zero_rows:
            zero_by_inner.setdefault(str(row["inner"]), []).append(str(row["outer"]))
        coverage_rows = [
            {"key": inner, "count": len(provinces), "provinces": "、".join(provinces)}
            for inner, provinces in zero_by_inner.items()
        ]
        coverage_rows.sort(key=lambda row: -row["count"])
        result: dict[str, Any] = {
            "id": definition.id,
            "rows": rows,
            "outer_rows": outer_totals,
            "matrix_rows": matrix_rows,
            "zero_rows": zero_rows,
            "zero_count": len(zero_rows),
            "zero_pairs": "、".join("%s/%s" % (row["outer"], row["inner"]) for row in zero_rows[:20]),
            "coverage_rows": coverage_rows,
            "coverage_text": "；".join("%s：%s" % (row["key"], row["provinces"]) for row in coverage_rows),
            "total": total,
        }
        if params.get("agreement"):
            agree_map = {str(k): str(v) for k, v in (params.get("agree_map") or {}).items()}
            basis_text = str(params.get("basis_text") or "")
            agree = 0
            disagree_rows = []
            for row in rows:
                expected = agree_map.get(row["outer"], row["outer"])
                if expected == row["inner"]:
                    agree += row["count"]
                else:
                    disagree_rows.append(dict(row, basis=basis_text, suggested=row["inner"], original=row["outer"]))
            disagree_rows.sort(key=lambda row: -row["count"])
            records: list[dict[str, Any]] = []
            if params.get("hit_fields"):
                mine = {(row["outer"], row["inner"]) for row in disagree_rows}
                for bucket in buckets:
                    outer = str(bucket.get("key"))
                    for sub in bucket.get(inner_name, {}).get("buckets", []):
                        pair = (outer, str(sub.get("key")))
                        if pair not in mine:
                            continue
                        for hit in sub.get("docs", {}).get("hits", {}).get("hits", []):
                            source = hit.get("_source") or {}
                            records.append({
                                "province": source.get(str(params.get("province_field", "region"))) or "",
                                "order_num": source.get(str(params.get("order_field", "record_id"))) or "",
                                "original": source.get(str(params.get("original_field", "original_category"))) or outer,
                                "suggested": source.get(str(params.get("suggested_field", "category"))) or str(sub.get("key")),
                                "basis": basis_text,
                                "content": str(source.get(str(params.get("content_field", "content"))) or "")[:80],
                            })
            result.update({
                "records": records,
                "agree_count": agree,
                "disagree_count": max(total - agree, 0),
                "agreement_pct": round(agree / total * 100, 2) if total else 0,
                "disagreement_pct": round(max(total - agree, 0) / total * 100, 2) if total else 0,
                "disagree_rows": disagree_rows[: int(params.get("disagree_size", 50))],
            })
        return result
