from __future__ import annotations


FACT_INPUTS = {
    "topic_coverage": ("sample_size", "ranked[].count", "label_counts", "fallback_labels", "emerging"),
    "topic_hotspots": ("sample_size", "ranked[].count", "province_totals", "province_themes", "province_examples"),
    "topic_assessment": (),
    "top_topics": (),
    "issue_summary": (),
    "subcategory_topics": ("sample_size", "composition"),
}


def column(kind, unit="", *, nullable=False, group=False):
    return {"type": kind, "unit": unit, "nullable": nullable, "group": group}



def composition_fields(schema, row_set):
    """Display contracts are not authorization to relay a column into another metric."""
    if row_set not in schema.get("composableRowSets", ()):
        return {}
    allowed = schema.get("composableColumns", {}).get(row_set) or ()
    return {key: spec for key, spec in schema.get("rowSets", {}).get(row_set, {}).items() if key in allowed}


_UNAVAILABLE = {"incompatible", "error", "failed", "unavailable", "missing_source", "denied"}
EXACT_DURATION_ROWSETS = frozenset({"quality_detail_rows", "duration_distribution_rows"})


def composition_coverage(result, row_set):
    if (not isinstance(result, dict) or result.get("_error") or result.get("errors")
            or result.get("status") in _UNAVAILABLE):
        return "unavailable"
    coverage = result.get("rowset_coverage") or {}
    row_state = coverage.get(row_set)
    if row_state in {"denied", "unavailable"}:
        return "unavailable"
    if (result.get("approximate") or result.get("truncated") or result.get("rows_omitted")
            or result.get("complete") is False or row_set in (result.get("truncatedRowSets") or ())
            or row_state in {"limited", "partial"} or result.get("status") in {"incomplete", "partial"}):
        return "limited"
    exact_duration = row_set in EXACT_DURATION_ROWSETS
    if row_state == "unknown" or (exact_duration and result.get("status") == "unknown"):
        return "unknown"
    # These projections need independent coverage from the exhausted native reader.
    if row_state == "complete" or (not exact_duration and result.get("complete") is True):
        return "complete"
    return "unknown"


def unavailable_duplicate_path(definition, path):
    """Only an explicit legacy reference disabled by the new review mode."""
    from .standalone.similar_review import ONLY, enabled

    if not definition or definition.get("module") != "duplicate_groups" or not enabled(definition):
        return None
    fields = path.split(".")
    key = fields[0]
    if key in {"semantic_group_count", "semantic_reducible", "semantic_covered"}:
        return "当前相似核对没有运行原有语义分组；请保留原模式指标供此引用使用"
    if key in {"similar_rows", "similar_reducible", "similar_province_rows", "similar_province_count"}:
        return "当前相似核对不计算旧口径；请改用 similar_dimension_rows 或保留原指标"
    if definition.get(ONLY) is True and key not in {
        "sample_size", "similar_group_count", "similar_review", "similar_review_summary",
        "similar_partition_rows", "similar_dimension_rows", "similar_pair_samples",
    }:
        return "仅相似不计算这项旧统计；请保留原指标供此引用，或改用已声明的候选相似结果"
    if key in {"theme_rows", "display_theme_rows", "all_theme_rows", "province_rows", "province_top"} and fields[-1] == "meaning":
        return "当前相似核对不生成主题说明；请引用独立人工说明或保留原模式指标"
    return None


def names(params):
    values = []
    for param, default in (("key_name", "key"), ("value_name", "value")):
        name = params.get(param, default)
        if (not isinstance(name, str) or not name.strip() or len(name) > 80 or name != name.strip()
                or any(c in name for c in ".[]\r\n\t") or name in {"__proto__", "prototype", "constructor"}):
            raise ValueError(f"{param} 请使用不含路径符号的列名，长度为 1 至 80")
        values.append(name)
    if values[0] == values[1]:
        raise ValueError(f"value_name 与 key_name 重复：{values[0]}")
    return tuple(values)


def describe(module, params=None, result=None):
    count = column("integer", "条")
    label = column("scalar", group=True)
    share = column("number", "%", nullable=True)
    buckets = {"key": label, "doc_count": count}
    rowsets, scalars, composable = {}, {}, {}
    status = "declared"
    if module == "elapsed_duration_audit" and (params or {}).get("duration_joint_review") is True:
        optional = column("integer", nullable=True)
        rows = {"region":column("string",nullable=True,group=True),"month":column("string",nullable=True,group=True),"observed":count,
                **{k:optional for k in ("text_valid","text_unknown","fragment_count","short_lines","fragment_unmatched",
                                      "fragment_status_known","fragment_status_unknown","start_known","start_unknown","start_minute_matches",
                                      "end_known","end_unknown","end_minute_matches")}}
        return {"status":"declared","scalars":{},"rowSets":{"duration_joint_rows":rows}}
    if module == "duplicate_groups" and (params or {}).get("duplicate_joint_review") is True:
        group_label=column("string",nullable=True,group=True)
        optional=column("integer",nullable=True)
        rows={"exact_joint_province_rows":{"province":group_label,"observed":count,"eligible":count,
              **{k:optional for k in ("cross_month_rows","multiple_order_groups","monthly_leave_one",
                                     "cross_month_unknown","order_unknown","month_unknown")}},
              "exact_joint_theme_rows":{"province":group_label,"theme":group_label,"involved":count,
                                        "fragment_hits":optional,"short_hits":optional}}
        return {"status":"declared","scalars":{},"rowSets":rows}
    if module in {"count_total", "terms_distribution", "filters"}:
        scalars["total"] = count
    if module == "terms_distribution":
        rowsets = {"items": {"key": label, "count": count, "share_pct": share}, "buckets": buckets}
        if params and params.get("anomaly_flag") is not None:
            rowsets["rows"] = {**rowsets["items"], "anomaly": column("string")}
    elif module == "category_concentration" and (params or {}).get("concentration_category_key"):
        n = column("integer", nullable=True)
        v = column("number", nullable=True)
        cat, region = label, column("scalar", nullable=True, group=True)
        rowsets = {"rows": {"level1":cat, "count":count, "top_province":region, "top_province_count":n,
                           "top_share_pct":share, "cr3_provinces":column("string"), "cr3_share_pct":share,
                           "hhi":v, "top_province_lq":v, "lq_province":region, "lq_value":v},
                   "detail_rows":{"level1":cat,"province":label,"count":count,"share_in_level1_pct":share,
                                  "share_in_province_pct":share,"lq":v}}
        scalars = {"total":count,"unallocated":n}
    elif module == "date_histogram":
        rowsets = {"points": {"key": column("string", group=True), "count": count},
                   "buckets": {**buckets, "key": column("integer", "ms", group=True), "key_as_string": column("string")}}
    elif module == "source_detail":
        from .standalone.source_detail import ROWS, SCOPE
        from terminator.data.detail_delivery import fields

        if params:
            try:
                rowsets[ROWS] = {key: column("scalar", nullable=True) for key in fields(params)}
            except ValueError:
                pass
        rowsets[SCOPE] = {"status": column("string"), "matched": column("integer", "条", nullable=True),
                          "returned": count, "reason": column("string")}
    elif module == "entity_geography":
        from .standalone.entity_geography import DETAIL, DETAIL_COUNTS, GRID_COUNTS, mode

        geo_key = column("string", nullable=True, group=True)
        optional = column("integer", nullable=True)
        if mode(params or {}) == "grids":
            rowsets["geo_grid_rows"] = {
                "month": geo_key, "region": geo_key, **dict.fromkeys(GRID_COUNTS, optional),
                "grid_coverage_pct": share, "state": label, "state_label": label,
            }
            composable["geo_grid_rows"] = ["month", "region", *GRID_COUNTS, "grid_coverage_pct"]
        else:
            rowsets["geo_detail_rows"] = {
                **dict.fromkeys(DETAIL, geo_key), **dict.fromkeys(DETAIL_COUNTS, optional),
                "region_pct": share, "path_pct": share,
            }
        scalars["total"] = count
    elif module == "elapsed_duration_audit":
        measures = {key: count for key in ("total", "valid", "overdue", "within_limit", "excluded", "denominator")}
        measures["overdue_pct"] = share
        scalars = {f"duration_totals.{key}": value for key, value in measures.items()}
        unknown_label = column("string", nullable=True, group=True)
        weekday = column("integer", nullable=True, group=True)
        rowsets = {f"{axis}_rows": {"key": weekday if axis == "weekday" else unknown_label, "label": label, **measures}
                   for axis in ("month", "region", "category", "weekday", "day_type", "slot", "flag")}
        rowsets["cross_rows"] = {**dict.fromkeys(("month", "region", "category", "slot"), unknown_label),
                                 "weekday": weekday, "weekday_label": label, **measures}
        rowsets.update({name: {"reason_code": label, "reason": label, "count": count}
                        for name in ("exclusion_rows", "time_quality_rows")})
        if params and params.get("duration_topic_field"):
            from .standalone.duration_review import COMPARE_FIELDS, COUNT_FIELDS, GROUP_FIELDS

            counts = {**{key: count for key in COUNT_FIELDS}, "inversion_pct": share}
            pair = {**counts, **{f"retained_{key}": value for key, value in counts.items()},
                    **dict.fromkeys(COMPARE_FIELDS, count)}
            group = dict.fromkeys(GROUP_FIELDS, unknown_label)
            scalars.update({f"inversion_totals.{key}": value for key, value in {**pair, "evidence_omitted": count}.items()})
            rowsets["inversion_rows"] = {**group, **pair}
            rowsets["inversion_rule_rows"] = {
                "topic_field": label, "exclude_field": unknown_label, "exclude_values": unknown_label,
                "evidence_omitted": count,
            }
            rowsets["inversion_evidence"] = {
                **group, **dict.fromkeys(("evidence_key", "started_at", "ended_at"), column("string")),
                "excluded": column("boolean"),
            }
        if params and isinstance(params.get("duration_quality_axes"), list):
            from .standalone.duration_quality_cube import AXIS_FIELDS, COUNTS, OPTIONAL_COUNTS, VALUES

            dims = {key: column("scalar", nullable=True, group=True)
                    for key in AXIS_FIELDS[:len(params["duration_quality_axes"])]}
            totals = {**dict.fromkeys(COUNTS, count),
                      **dict.fromkeys(OPTIONAL_COUNTS, column("integer", "条", nullable=True)),
                      **{key: share if key.endswith("_pct") else column("number", nullable=True) for key in VALUES}}
            rowsets["quality_detail_rows"] = {**dims, **totals}
            if dims:
                composable["quality_detail_rows"] = [*dims, *totals]
            rowsets["quality_summary_rows"] = totals
            from .standalone.duration_quality_cube import LOW_MODE, LOW_SUMMARY, MISSING, MISSING_COUNTS

            if params.get(LOW_MODE) in ("full", "sample"):
                evidence = ("quality_low_score_sample_rows" if params.get(LOW_MODE) == "sample"
                            else "quality_low_score_rows")
                rowsets[evidence] = {
                    "month": unknown_label, "score": column("number"), "at_upper_bound": column("boolean"),
                }
                rowsets["quality_low_score_summary"] = {
                    **dict.fromkeys(LOW_SUMMARY, count), "low_upper_inclusive": column("number"),
                    "status": label, "note": label,
                }
            if params.get(MISSING) is True:
                rowsets["quality_region_missing_rows"] = {
                    "region": unknown_label, "role": label, "field": unknown_label, "state": label,
                    **dict.fromkeys(MISSING_COUNTS, column("integer", "条", nullable=True)),
                }
        if params and isinstance(params.get("duration_distribution_edges"), list):
            from .standalone.duration_distribution import ROW_COUNTS, SUMMARY_COUNTS

            nullable_count = column("integer", "条", nullable=True)
            rowsets["duration_distribution_rows"] = {
                "bucket_order": column("integer", group=True), "kind": label, "bucket": label, "unit": label,
                **dict.fromkeys(("lower_exclusive", "upper_inclusive"), column("number", nullable=True)),
                **dict.fromkeys(ROW_COUNTS, count), "count": nullable_count, "overdue": nullable_count,
                "all_pct": share, "valid_pct": share,
            }
            rowsets["duration_distribution_summary_rows"] = {
                **dict.fromkeys(SUMMARY_COUNTS, count), "zero": nullable_count, "overdue": nullable_count,
                "status": label, "status_label": label,
            }
    elif module == "history_compare" and (params or {}).get("history_match_mode") == "exact_label":
        nullable_count = column("integer", "条", nullable=True)
        rowsets["exact_label_rows"] = {
            "history_row": column("integer"), "year": label, "category": label, "problem": label,
            "phrase": label, "province": label, "history_resolved": label,
            "national_count": count, "regional_count": count, "match_state": label,
        }
        scalars = {
            f"exact_label_totals.{key}": nullable_count for key in
            ("history_rows", "unique_national_count", "unique_regional_count")
        }
        scalars["source_state"] = label
        scalars["data_gap"] = label
        if params.get("history_evidence_source"):
            scalars["source_version"] = column("integer", nullable=True)
            rowsets["exact_label_rows"].update(evidence_ref=column("string"), source_version=column("integer"))
    elif module == "auxiliary_evidence":
        from .standalone.auxiliary_evidence import declared

        if fields := declared(params):
            rowsets["rows"] = fields
            scalars = {"source_version": column("integer", nullable=True), "note": column("string")}
            if params.get("evidence_mode") == "personnel":
                composable["rows"] = ["period", "region", "people"]
            if params.get("evidence_mode") == "feedback":
                rowsets["receipt_rows"] = {
                    "period": column("string", group=True), "region": column("string", group=True),
                    **dict.fromkeys(("feedback_count", "receipts", "pending"), count),
                    "source_version": column("integer")
                }
                composable["receipt_rows"] = ["period", "region", "feedback_count", "receipts", "pending"]
    elif module == "period_decomposition" and (params or {}).get("adjacent_periods") is True:
        from .standalone.adjacent_periods import ROWS, SUMMARY, declared

        rows, summary, permitted = declared(params)
        rowsets = {ROWS:rows, SUMMARY:summary}
        composable[ROWS] = permitted
    elif module == "expected_group_coverage":
        from .standalone.expected_group_coverage import COUNTS, KEYS

        nullable_count = column("integer", "条", nullable=True)
        rowsets["rows"] = {**dict.fromkeys(KEYS, column("scalar", nullable=True, group=True)),
                           "observed_count": nullable_count, "confirmed_count": nullable_count,
                           "declared_count": column("number", "条", nullable=True), "receipt_rows": count,
                           "state": label, "state_label": label}
        rowsets["summaryRows"] = {**dict.fromkeys(COUNTS, count),
                                  **dict.fromkeys(("confirmed_subtotal", "confirmed_total"), nullable_count),
                                  "source_version": column("integer", nullable=True)}
    elif module == "duplicate_groups" and params and params.get("duplicate_intake_audit") is True:
        from .standalone.duplicate_intake import (
            COUNTS, COVERAGE_FIELDS, GROUP_RESULT, GROUP_ROWS, ID_COUNTS, PERIOD_COUNTS, SUMMARY_COUNTS,
        )

        coverage = dict.fromkeys(COVERAGE_FIELDS, label)
        measures = {**dict.fromkeys(COUNTS, count), **dict.fromkeys(PERIOD_COUNTS, column("integer", "条", nullable=True)),
                    **coverage,
                    "received_sheets": column("integer", "张", nullable=True), "receipt_status": label, "receipt_note": label}
        rowsets = {
            "intake_month_rows": {"month": column("string", nullable=True, group=True), "period_state": label, **measures},
            "intake_summary_rows": {**measures, **dict.fromkeys(SUMMARY_COUNTS, count), "status": label, "status_label": label},
        }
        if params.get(GROUP_ROWS) is True:
            rowsets[GROUP_RESULT] = {
                "month": column("string", nullable=True, group=True),
                "group_id": column("string", nullable=True, group=True),
                **dict.fromkeys((*ID_COUNTS, "distinct_ids", "id_excess"), count),
                **coverage,
            }
    elif module == "duplicate_groups" and params and params.get("duplicate_exact_diagnostics") is True:
        from .standalone.duplicate_exact import DIAG_COUNTS, DIAG_GROUPS, DIAG_LAYERS, DIAG_SUMMARY, EXCLUSIONS

        counts = dict.fromkeys(DIAG_COUNTS, count)
        scalars = {f"exact_totals.{key}": value for key, value in counts.items()}
        rowsets = {
            DIAG_SUMMARY: {**counts, **dict.fromkeys(("displayed_groups", "omitted_groups", "minimum_repeats",
                                                     "min_chars", "display_limit"), count),
                           **dict.fromkeys(("key_mode", "window", "blank_policy"), label)},
            EXCLUSIONS: {"reason": column("string", group=True), "count": count},
            DIAG_GROUPS: {"group_id": label, "month": column("string", nullable=True),
                          **dict.fromkeys(("involved_rows", "leave_one_excess", "distinct_orders",
                                           "region_count", "distinct_months"), count)},
            DIAG_LAYERS: {"axis": column("string", group=True), "bucket": column("string", nullable=True, group=True), **counts},
        }
    elif module == "duplicate_groups":
        scalars = {"group_count": count, "sample_size": count, "exact_reducible": count,
                   "similar_group_count": count}
        scalars.update({f"exact_totals.{key}": count for key in (
            "all_rows", "eligible_rows", "excluded_rows", "groups", "involved_rows", "leave_one_excess",
        )})
        rowsets = {
            "exact_rows": {"province": column("string", nullable=True, group=True), "grid": label, "month": label,
                           "count": count, "order_count": count, "time_count": count, "reducible": count},
            "exact_exclusion_rows": {"reason": label, "count": count},
            "province_summary_rows": {"province": label, "group_count": count, "count": count,
                                      "reducible": count, "total": count, "share_pct": share},
        }
        nullable_count = column("integer", "条", nullable=True)
        nullable_text = column("string", nullable=True)
        rowsets["province_overview_rows"] = {
            "province": label,
            "province_total_rows": count, "province_eligible_rows": count,
            "province_group_count": column("integer", "组", nullable=True),
            "province_duplicate_rows": nullable_count, "province_excess_rows": nullable_count,
            "province_share_pct": share, "top_theme": nullable_text, "top_theme_rows": nullable_count,
            "top_theme_share_pct": share, "top_theme_province_share_pct": share,
            "top_theme_meaning": nullable_text, "top_theme_evidence": nullable_text,
            "status": label, "status_label": label,
        }
        from .standalone.duplicate_exact import ATTRIBUTION

        if params and params.get(ATTRIBUTION) is True:
            dims = {key: column("string", nullable=True, group=True) for key in ("province", "month", "theme", "state")}
            rowsets["exact_attribution_rows"] = {**dims, "involved_rows": count}
            composable["exact_attribution_rows"] = [*dims, "involved_rows"]
            rowsets["exact_attribution_groups"] = {
                **{key: nullable_text for key in ("group_id", "province", "month", "group_theme")},
                **dict.fromkeys(("involved_rows", "leave_one_excess", "distinct_created", "distinct_months",
                                 "distinct_orders"), count),
            }
            scalars["exact_attribution_group_omitted"] = count
            rowsets["province_overview_rows"].update(unmatched_duplicate_rows=nullable_count, unmatched_duplicate_pct=share)
        from .standalone.similar_review import (
            BUDGETED, BUDGET_FIELDS, COUNTS, GROUP, MODE, ONLY, SPILL, SPILL_FIELDS, SUMMARY, SUMMARY_COUNTS, SUMMARY_KEYS, enabled,
        )

        if params and enabled(params):
            number = column("number")
            scalars["similar_group_count"] = nullable_count
            fields = {**dict.fromkeys(COUNTS, count), "source_version": nullable_count, "threshold": number}
            if params.get(BUDGETED):
                fields.update(dict.fromkeys(BUDGET_FIELDS, column("integer")))
            if params.get(SPILL):
                fields.update(dict.fromkeys(SPILL_FIELDS, column("integer")))
                fields["dimension_rows_total"] = column("integer", nullable=True)
            scalars.update({f"similar_review.{key}": value for key, value in fields.items()})
            audit = {"distance_unit": label, "denominator_unit": label, "normalization": label,
                     "casefold": column("boolean")}
            scalars.update({f"similar_review.{key}": value for key, value in audit.items()})
            rowsets["similar_review_summary"] = {**fields, **audit, **dict.fromkeys(("status", "window", "note"), label)}
            group = column("string", nullable=True, group=True)
            samples = {**dict.fromkeys(GROUP, group), "similarity": number}
            if params.get(BUDGETED):
                rowsets["similar_partition_rows"] = {
                    **dict.fromkeys(GROUP, group), "window": label, "status": label,
                    **dict.fromkeys(SUMMARY_COUNTS, nullable_count),
                    "max_similarity": column("number", nullable=True),
                }
            if params.get(MODE):
                rowsets["similar_evidence_rows"] = {
                    **samples, **dict.fromkeys(("source_version", "anchor_row", "candidate_row"), count),
                }
            else:
                rowsets["similar_pair_samples"] = samples
            if params.get(SUMMARY):
                rowsets["similar_dimension_rows"] = {
                    **dict.fromkeys(SUMMARY_KEYS, group), "window": label,
                    **dict.fromkeys(SUMMARY_COUNTS, count),
                    "max_similarity": column("number", nullable=True),
                }
                if params.get(BUDGETED):
                    composable["similar_dimension_rows"] = [*SUMMARY_KEYS, "window", *SUMMARY_COUNTS, "max_similarity"]
        # Keep the type so a saved formula survives a mode switch. The formal
        # preflight checks availability separately, and previews return null.
        scalars.update(dict.fromkeys((
            "semantic_group_count", "semantic_reducible", "semantic_covered",
            "similar_reducible", "similar_province_count",
        ), nullable_count if params and enabled(params) else count))
        if params and params.get(ONLY) is True:
            scalars = {key: value for key, value in scalars.items() if key == "sample_size" or key.startswith("similar_")
                       and key not in {"similar_reducible", "similar_province_count"}}
            rowsets = {key: value for key, value in rowsets.items() if key.startswith("similar_")}
            composable = {key: value for key, value in composable.items() if key in rowsets}
        status = "dynamic"
    elif module == "topic_facts" and params and params.get("topic_text_review") is True:
        from .standalone.topic_text_review import (
            AXES, COUNTS, MEMBERS, MEMBER_BUDGET_FIELDS, MEMBER_GROUPS, MEMBER_MEASURES, MEMBER_SCOPES, MEMBER_WIDE,
            MEMBER_WORDS, TERM_MEASURES, WORDS, word_slots,
        )

        axes = params.get("topic_review_axes", ["region", "theme"])
        if not isinstance(axes, list) or any(not isinstance(key, str) or key not in AXES for key in axes):
            return {"status": "unknown", "scalars": {}, "rowSets": {}}
        dims = dict.fromkeys(axes, column("string", nullable=True, group=True))
        if params.get(MEMBERS) is True:
            groups = {"record_scope": column("string", group=True), **dims}
            amounts = {key: column("integer", "" if key == "label_rank" else "条", nullable=True)
                       for key in MEMBER_MEASURES}
            terms = {key: column("number" if key == "hit_pct" else "integer",
                                 "%" if key == "hit_pct" else "次" if key == "overlap_occurrences" else "条",
                                 nullable=True) for key in TERM_MEASURES}
            base = {**groups, **amounts, "status": column("string")}
            word_shape = {"word_slot": column("integer", group=True), **terms}
            wide = {f"word_{slot}_{key}": spec for slot in word_slots(params.get("topic_review_words"))
                    for key, spec in terms.items()}
            rowsets = {
                MEMBER_GROUPS: base, MEMBER_WORDS: {**base, **word_shape}, MEMBER_WIDE: {**base, **wide},
                MEMBER_SCOPES: {**dict.fromkeys(("input_rows", "eligible_rows", "unknown_rows"), count),
                                "member_rows": column("integer", "条", nullable=True),
                                **dict.fromkeys(MEMBER_BUDGET_FIELDS, column("integer")),
                                **dict.fromkeys(("status", "window", "note"), label)},
            }
            for name, extra in ((MEMBER_GROUPS, ()), (MEMBER_WORDS, word_shape), (MEMBER_WIDE, wide)):
                composable[name] = [*groups, *amounts, *extra]
        else:
            counts = dict.fromkeys(COUNTS, column("integer", "条", nullable=True))
            rowsets = {
                "text_review_group_rows": {**dims, **counts},
                "text_review_word_rows": {**dims, **dict.fromkeys(WORDS, column("integer", nullable=True))},
                "text_review_summary_rows": {**counts, **dict.fromkeys(("short_max", "word_count", "duplicate_words"), count),
                                             "exact_configured": column("boolean"), "status": label, "note": label},
            }
    elif module == "topic_coverage":
        scalars = {"sample_size": count, "covered_count": count, "display_covered_count": count,
                   "display_top_n": column("integer"), "label_coverage.sample_size": count,
                   "label_coverage.matched_count": count, "label_coverage.matched_pct": share,
                   "label_coverage.missing_count": count}
        coverage = {"name": label, "count": count, "share_pct": share}
        rowsets = {"top_coverage": coverage, "label_coverage.rows": {**coverage, "state": column("string")},
                   "emerging": {"category": label, "category_two": label, "business_object": label,
                                "count": count, "share_pct": share, "example": column("string"),
                                "merge_hint": column("string")}}
    elif module == "filters":
        status = "dynamic"
    elif module == "action_plan" and params and "governance_actions" in params:
        from .standalone.governance_actions import (
            ACTION_COUNTS, BREAKDOWN, BUCKETS, DETAIL_COUNTS, DETAIL_SUMMARY, PRIORITY, PRIORITY_COUNTS, SUMMARY_COUNTS,
        )

        optional_count = column("integer", nullable=True)
        number = column("number", nullable=True)
        rows = {**dict.fromkeys(("key", "label", "evidence", "hypothesis", "verification", "next_metric"), label),
                **dict.fromkeys(ACTION_COUNTS, count), "priority": optional_count,
                "window_difference": optional_count,
                "coverage_pct": share, "scenario_pct": share, "scenario_reduction": number,
                "receipt_count": optional_count, "actual_reduction": number}
        if params.get(PRIORITY) == "first":
            rows.update(dict.fromkeys((*PRIORITY_COUNTS, "whole_extra", "window_extra",
                                       "excluded_whole_keys", "excluded_window_keys"), optional_count))
            rows["assignment_state"] = label
        summary = {**dict.fromkeys(SUMMARY_COUNTS, count), "coverage_pct": share, "receipt_count": optional_count,
                   "actual_reduction": number, "receipt_state": label}
        rowsets = {"rows": rows, "summaryRows": summary,
                   "overlapRows": {**dict.fromkeys(("left", "right", "left_label", "right_label"), label),
                                   "covered": count}}
        if params.get(BREAKDOWN) is True:
            proved = {**dict.fromkeys((*DETAIL_COUNTS, *ACTION_COUNTS, *PRIORITY_COUNTS, "receipt_count",
                                      "window_difference"), column("integer", "条", nullable=True)),
                      **dict.fromkeys(("whole_groups", "window_groups"), column("integer", "组", nullable=True)),
                      "coverage_pct": share, "assigned_pct": share, "scenario_pct": share,
                      "scenario_reduction": column("number", "条", nullable=True),
                      "actual_reduction": column("number", "条", nullable=True)}
            rows.update(proved, scenario_basis=label)
            summary.update(dict.fromkeys(DETAIL_SUMMARY, column("integer", "条", nullable=True)),
                           identity_mode=label, assignment_state=label)
            rowsets[BUCKETS] = {**{k: {**value, "group": False} for k, value in rows.items()},
                                "key": column("string", group=True)}
            composable[BUCKETS] = ["key", *proved]
        scalars = {**summary, "row_count": count}
    elif module == "directional_contribution" and params and "window_keys" in params:
        from .standalone.contribution_windows import ANOMALY_COLUMNS, ANOMALY_COUNTS, ANOMALY_PARAMS, COMPARED, TOTALS, ROW_COLUMNS

        number = column("number", nullable=True)
        keys = params["window_keys"]
        if not isinstance(keys, list) or any(not isinstance(key, str) or key in ROW_COLUMNS for key in keys):
            return {"status": "unknown", "scalars": {}, "rowSets": {}}
        rowsets["rows"] = {**{key: column("scalar", nullable=True, group=True) for key in keys},
                           **dict.fromkeys(("before", "after", "delta"), number),
                           **dict.fromkeys(("growth_pct", "increase_pct", "decrease_pct"), share),
                           **dict.fromkeys(("before_state", "after_state", "state", "state_label"), label)}
        scalars = {**dict.fromkeys((*COMPARED, *TOTALS), number),
                   **dict.fromkeys(("comparable_group_count", "incomparable_group_count", "group_count"), count)}
        if any(key in params for key in ANOMALY_PARAMS):
            if set(keys) & set(ANOMALY_COLUMNS):
                return {"status": "unknown", "scalars": {}, "rowSets": {}}
            rowsets["rows"].update(dict.fromkeys(ANOMALY_COLUMNS, label))
            rowsets["anomalyRows"] = dict(rowsets["rows"])
            scalars.update(dict.fromkeys(ANOMALY_COUNTS, count))
            scalars.update(anomaly_min_pct=column("number", "%"), anomaly_min_delta=column("number"))
        rowsets["summaryRows"] = dict(scalars)
        scalars["rows_omitted"] = count
    elif module == "metric_formula":
        scalars["value"] = column("number",nullable=True)
        rowsets["rows"] = {"expression":column("string"),"shown":column("scalar",nullable=True),"state":column("string")}
    elif module == "row_formula" and params and "formula_result_rows" in params:
        from .standalone.formulas import FORMULA_STATE, FORMULA_VALUE, saved_formula

        try:
            _, grain, unit, _, _ = saved_formula(params)
        except ValueError:
            return {"status": "unknown", "scalars": {}, "rowSets": {}}
        rowsets["rows"] = {**{key: column("scalar", nullable=True, group=True) for key in grain},
                           FORMULA_VALUE: column("number", unit, nullable=True), FORMULA_STATE: column("string")}
        composable["rows"] = [*grain, FORMULA_VALUE]
    elif module in {"row_formula", "case_calculation"}:
        value = column("string" if module=="case_calculation" and (params or {}).get("case_kind","text")=="text" else "number",nullable=True)
        scalars = {"total":column("number",nullable=True),"valid":count,"excluded":count}
        rowsets["rows"] = {"key":column("scalar",nullable=True,group=True),"group":label,"value":value,"records":count,"state":column("string")}
        rowsets["groupRows"] = {"group":label,"value":value,"records":count}
        if module == "case_calculation":
            rowsets["branchRows"] = {"branch":column("string",group=True),"expression":column("string"),"records":count}
        status = "dynamic"
    elif module == "scope_share":
        number = column("number",nullable=True)
        rowsets["rows"] = {"parent": column("scalar",nullable=True,group=True),"key": column("scalar",nullable=True,group=True),
                          "numerator":number,"denominator":number,"pct":share,"basis":column("string"),"state":column("string")}
        scalars = {"allTotal":number,"selectedTotal":number,"groups":count,"listed":count}
        if (params or {}).get("share_group_top_n") is not None:
            head = {"parent": rowsets["rows"]["parent"], "head_amount": number, "all_amount": number,
                    "hit_amount": number, "all_pct": share, "hit_pct": share}
            rowsets["headRows"] = {**head, "top_n": column("integer"), "head_items": column("integer", "项")}
            rowsets["headItems"] = {**head, "key": rowsets["rows"]["key"], "rank": column("integer")}
    elif module == "archive_rollforward_series":
        rowsets["groupRows"] = {"group":column("string",group=True),"scopeType":column("string"),
                              "base":column("integer",nullable=True),"converted":column("integer",nullable=True),
                              "pct":share,"state":column("string")}
        scalars["history_note"] = column("string")
    elif module == "object_conversion":
        rowsets["rows"] = {"group":column("scalar",nullable=True,group=True),"scopeType":column("string"),
                          "base":count,"converted":count,"only_conversion":count,"excluded":count,"pct":share,"state":column("string")}
        rowsets["groupRows"] = (
            {**rowsets["rows"], **{name:column("integer",nullable=True)
               for name in ("base","converted","only_conversion","excluded")}}
            if (params or {}).get("conversion_month_field") else rowsets["rows"]
        )
        scalars = {"baseObjects":count,"convertedObjects":count,"rate":share,"onlyConversion":count,"excluded":count}
        if (params or {}).get("conversion_month_field"):
            scalars.update({f"monthLabel{tail}":column("string")
                            for tail in ("","Short","Spaced","Iso","Slash","Dot")})
    elif module == "within_group_rank":
        ranking = {"group": column("scalar", nullable=True, group=True), "key": label,
                   "rank": column("integer"), "value": column("number")}
        rowsets = {"rows": ranking, "ranking": ranking}
        scalars = {"ranked": count, "listed": count}
        if (params or {}).get("rank_result_adjacent") is True:
            groups = [key for key in params.get("rank_result_groups", []) if key != params.get("rank_result_period_key")]
            key_columns = {"key": label, **{f"group{i}": label for i in range(1, len(groups) + 1)}}
            changes = {**key_columns, "period": column("string", group=True),
                       "previous_period": column("string", nullable=True), "previous_value": column("number", nullable=True),
                       "current_value": column("number", nullable=True), "delta": column("number", nullable=True),
                       "change_pct": share, "state": column("string")}
            rowsets = {"rows": changes, "adjacent_month_rows": changes,
                       "growth_month_rows": {**key_columns, "growth_months": column("string",nullable=True),
                                             "growth_count": column("integer",nullable=True), "comparable_months": count}}
            scalars = {}
    elif module == "rank_movement":
        rowsets["rows"] = {"group": column("scalar", nullable=True, group=True), "key": label,
                         "current_rank": column("integer", nullable=True), "previous_rank": column("integer", nullable=True),
                         "rank_change": column("integer", nullable=True), "movement": column("string"),
                         "current_value": column("number", nullable=True), "previous_value": column("number", nullable=True)}
        scalars["total"] = count
    elif module == "result_projection" and params is not None:
        if "projection_columns" in params:
            from .standalone.result_projection import declared_columns

            selected = declared_columns(params)
            shape = {"status":"declared", "scalars":{}, "rowSets":{"rows":selected},
                     "composableRowSets":["rows"], "composableColumns":{"rows":list(selected)}}
            if result is not None:
                shape["compositionCoverage"] = {"rows":composition_coverage(result, "rows")}
            return shape
        key, value = names(params)
        rowsets["rows"] = {key: column("scalar", nullable=True, group=True), value: column("number", nullable=True)}
    elif module == "result_key_join" and params is not None:
        from .standalone.result_key_join import declared_output

        rowsets["rows"] = declared_output(params, result)
        composable["rows"] = list(rowsets["rows"])
    elif module == "aggregate" and params and params.get("measures"):
        if not all(isinstance(x, dict) and isinstance(x.get("key"), str) for x in
                   [*(params.get("dimensions") or []), *params["measures"]]):
            return {"status": "unknown", "scalars": {}, "rowSets": {}}
        dims = {d["key"]: column("scalar", nullable=True, group=True) for d in (params.get("dimensions") or [])}
        measures = {m["key"]: column("number", m.get("unit", ""), nullable=True) for m in params["measures"]}
        if dims:
            rowsets["items"] = {**dims, **measures}
            if not params.get("limit"):
                composable["items"] = [*dims, *measures]
        else:
            scalars = {"values." + key: spec for key, spec in measures.items()}
    elif module == "source_cleaning":
        if not params:
            status = "dynamic"
        else:
            from .standalone.source_cleaning import output_key

            named = output_key(params.get("clean_column"))
            value = column("scalar", nullable=True, group=True)
            derived = {named: value} if params.get("clean_active", True) else {}
            evidence = {"original":value, "sourceRow":count, "changed":column("boolean"), **derived}
            rowsets = {"rows":evidence, "groupRows":{**(derived or {"original":value}),"count":count},
                       "auditRows":{**evidence,"rule":column("string")}}
            scalars = dict.fromkeys(("totalRows","changedRows","trimHits","aliasHits","fillHits"),count)
    elif module == "explicit_distinct":
        scalars = {**dict.fromkeys(("distinct", "validRows", "skippedRows"), count),
                   "capacity": column("integer", nullable=True), "mode": label}
        rowsets["rows"] = {**scalars, "sampled": column("boolean"), "engine": label}
    elif module == "column_quality" and params and any(key in params for key in (
            "quality_score_field", "quality_score_topic_field", "quality_score_cutoff")):
        from .standalone.score_topics import COUNT_KEYS

        basis = {**dict.fromkeys(COUNT_KEYS, count), "low_pct": share}
        scalars = {**basis, "sourceVersion": column("integer", nullable=True), "scoreCutoff": column("number")}
        topic = column("string", nullable=True, group=True)
        rowsets["scoreSummary"] = dict(scalars)
        rowsets["scoreGroups"] = {"topic": topic, "topicLabel": label, **basis}
        evidence = {"topic": topic, "sourceRow": count, "state": label, "reason": label}
        rowsets["scoreEvidence"] = evidence
        rowsets["scoreExceptionRows"] = dict(evidence)
    elif module == "column_quality":
        scalars = dict.fromkeys(("total", "affectedRows", "uncertainRows"), count)
        rowsets = {"rows": {"field": label, **dict.fromkeys(("total", "blank", "format_error", "out_of_range",
                                                          "unknown", "valid"), count)},
                   "auditRows": {"field": label, "row": count, "reason": label}}
    elif module == "latest_key_rows":
        status = "dynamic"
        amount = column("number", nullable=True)
        scalars = {**dict.fromkeys(("beforeRows", "keptRows", "excludedRows", "ambiguousGroups"), count),
                   **dict.fromkeys(("beforeAmount", "keptAmount", "excludedAmount"), amount)}
        rowsets = {"summaryRows": scalars,
                   "auditRows": {"key": label, "reason": label, "affected": count, "positions": column("string")}}
    elif module == "classification_review":
        from .standalone.classification_review import SUMMARY

        optional_count = column("integer", nullable=True)
        optional_label = column("string", nullable=True, group=True)
        scalars = dict.fromkeys(("totalRows", "mainVersion", "auxVersion", "requestedAuxVersion", *SUMMARY), optional_count)
        rowsets["summaryRows"] = {key: spec for key, spec in scalars.items() if key != "requestedAuxVersion"}
        categories = {key: optional_label for key in ("period", "original", "suggested")}
        rowsets["flowRows"] = {**categories, "count": count}
        rowsets["reviewRows"] = {**categories, "sourceRow": count, "reason": label, "state": label,
                                "dictionaryRows": column("string")}
        rowsets["candidateRows"] = dict(rowsets["reviewRows"])
    elif module == "lookup_reconcile" and params and "lookup_population_field" in params:
        from .standalone.linked_population import SUMMARY_COUNTS

        amount = column("integer", nullable=True)
        fields = params.get("lookup_left_keys") or []
        if isinstance(fields, str):
            fields = [item for item in fields.replace("，", ",").split(",") if item.strip()]
        numkeys = min(4, len(fields)) if isinstance(fields, list) else 0
        rowsets["rateRows"] = {**{f"key{i+1}": label for i in range(numkeys)},
            "group": label, "numerator": count, "denominator": amount, "per": amount,
            "rate": column("number", nullable=True), "state": label, "stateLabel": label,
            "auxiliaryLabel": column("string", nullable=True)}
        scalars = {**dict.fromkeys(SUMMARY_COUNTS, count),
                   **dict.fromkeys(("mainVersion", "auxVersion", "per"), amount)}
        rowsets["summaryRows"] = dict(scalars)
    elif module in {"source_key_audit", "lookup_reconcile"}:
        num = column("number", nullable=True)
        rowsets["auditRows"] = {"category": label, "key": column("string", nullable=True, group=True),
                                 "affected": count, "positions": column("string")}
        if module == "source_key_audit":
            scalars = dict.fromkeys(("completeRows", "missingRows", "duplicateGroups", "duplicateRows", "uniqueKeys"), count)
            rowsets["rows"] = {"source": label, "version": count, **scalars, "status": label}
        else:
            status = "dynamic"
            rowsets["auditRows"]["amount"] = num
            rowsets["groupRows"] = {"group": column("string", nullable=True, group=True), "rows": count, "amount": num}
            scalars = {**dict.fromkeys(("mainRows", "matchingRows", "emptyKeys", "orphanRows", "unusedDictionaryKeys",
                                      "mainUniqueKeys", "matchingUniqueKeys", "resultRows"), count),
                       "matchingPct": share, "resultAmount": num, "mainAmount": num, "matchingAmount": num}
    elif module in {"result_projection", "result_key_join", "aggregate", "pivot_matrix"}:
        status = "dynamic"
    elif module != "count_total":
        status = "unknown"
    shape = {"status": status, "scalars": scalars, "rowSets": rowsets}
    if composable:
        shape["composableRowSets"] = list(composable)
        shape["composableColumns"] = composable
        if result is not None:
            shape["compositionCoverage"] = {key: composition_coverage(result, key) for key in composable}
    if module in FACT_INPUTS and FACT_INPUTS[module]:
        shape["requires"] = {"facts": {"module": "topic_facts", "paths": list(FACT_INPUTS[module])}}
    return shape


def check_facts(item, definitions):
    if item["module"] not in FACT_INPUTS:
        return
    sid = (item.get("inputs") or {}).get("facts")
    prefix = f"指标 {item.get('id')} 的 inputs.facts"
    if not sid:
        raise ValueError(f"{prefix} 缺少上游，请选择 topic_facts")
    if not isinstance(sid, str) or sid not in definitions:
        raise ValueError(f"{prefix} → {sid} 不存在")
    if definitions[sid].get("module") == "topic_facts" and definitions[sid].get("topic_text_review") is True:
        raise ValueError(f"{prefix} → {sid} 是脱敏文本复核，请新建独立指标并保留原主题事实")
    if definitions[sid].get("module") != "topic_facts":
        paths = "、".join(FACT_INPUTS[item["module"]]) or "主题统计"
        raise ValueError(f"{prefix} → {sid} 需要 topic_facts，缺少 {paths}")


def validate_links(items, definitions):
    from .standalone.result_key_join import check_binding as check_join
    from .standalone.auxiliary_evidence import binding as check_evidence
    from .standalone.result_projection import check_binding
    from .standalone.group_ranking import check_ranking_links, check_result_rank_binding
    from .standalone.formulas import check_formula_links, check_saved_formula_binding
    from .standalone.contribution_windows import check_bindings as check_window_bindings
    from .standalone.category_concentration import check_exact_binding
    from .standalone.adjacent_periods import check_binding as check_adjacent

    for item in items:
        if any(definitions.get(dep, {}).get("module") == "source_detail"
               for dep in (item.get("inputs") or {}).values()):
            raise ValueError("工作簿原始明细不可绑定为分析或模型输入")
        if item["module"] == "period_decomposition":
            check_adjacent(item, definitions)
        if item["module"] == "directional_contribution":
            check_window_bindings(item, definitions)
        if item["module"] == "row_formula":
            check_saved_formula_binding(item, definitions)
        if item["module"] == "metric_formula":
            check_formula_links(item,definitions)
        if item["module"] == "within_group_rank":
            check_result_rank_binding(item, definitions)
        if item["module"] == "category_concentration":
            check_exact_binding(item, definitions)
        if item["module"] == "rank_movement":
            check_ranking_links(item,definitions)
        if item["module"] == "auxiliary_evidence":
            check_evidence(item, definitions)
        if item["module"] == "result_key_join":
            check_join(item, definitions)
        if item["module"] == "result_projection":
            check_binding(item, definitions)
        if item["module"] == "topic_coverage":
            check_facts(item, definitions)
        elif item["module"] in FACT_INPUTS:
            source = (item.get("inputs") or {}).get("facts")
            if isinstance(source, str) and definitions.get(source, {}).get("topic_text_review") is True:
                check_facts(item, definitions)
