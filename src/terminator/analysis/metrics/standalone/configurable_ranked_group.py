from __future__ import annotations

from terminator.logger import get_logger
from typing import Any

from terminator.config.schema import MetricDefinition
from terminator.analysis.metrics.standalone import configurable_daily_common as common

logger = get_logger()


class Module:

    module = "configurable_ranked_group"
    PARAM_KEYS = (
        "appeal_field",
        "brief_appeal_max_chars",
        "brief_summary_max_chars",
        "category_field",
        "content_field",
        "cumulative_start_date",
        "date_field",
        "end_date",
        "fetch_size",
        "group",
        "growth_negative_template",
        "growth_no_data_text",
        "growth_positive_template",
        "growth_zero_text",
        "label_aliases",
        "label_field",
        "llm_enrich",
        "output_key",
        "phone_field",
        "province_field",
        "province_growth",
        "query_end_date",
        "quote_limit",
        "quote_template",
        "quote_text_replacements",
        "report_date",
        "row_groups",
        "row_llm",
        "source_fields",
        "summary_field",
        "text_replacements",
        "window_days",
    )

    def build_query(self, definition: MetricDefinition, context: dict[str, Any]) -> dict[str, Any]:
        return common.build_source_query(definition.params, context)

    def normalize(self, definition: MetricDefinition, response: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        params = dict(definition.params)
        group = dict(params.get("group") or {})
        output_key = str(group.get("output_key") or params.get("output_key") or "rows")
        records = common.records_from_response(response, params)

        fetch_size = int(params.get("fetch_size", 10000))
        if len(records) >= fetch_size:
            logger.info("Records may be truncated (%s >= %s), using scroll API", len(records), fetch_size)
            es, index = context["es"], context["es_index"]
            query_body = self.build_query(definition, context)
            query_body.pop("__standalone__", None)
            all_hits = common.scroll_fetch_all(es, index, query_body)
            records = common.records_from_hits(all_hits, params)

        if not records:
            result = common.empty_daily_result(definition.id, params)
            result.update({"output_key": output_key, "rows": [], output_key: []})
            return result

        windows = common.resolve_windows(records, params, context)
        buckets = common.group_buckets(windows, group)
        rows = common.build_ranked_rows(group, buckets, params)
        if not context.get("skip_llm") and common.as_bool(params.get("llm_enrich", False)) and common.as_bool(group.get("llm_enrich", True)):
            common.enrich_rows(rows, group, buckets["current"], params)

        result = common.daily_meta(definition.id, params, records, windows)
        result.update({
            "output_key": output_key,
            "rows": rows,
            "rows_by_output": {output_key: rows},
            output_key: rows,
            "group": group,
            "group_count": len(buckets["current"]),
            "group_cumulative_count": len(buckets["cumulative"]),
        })
        return result

