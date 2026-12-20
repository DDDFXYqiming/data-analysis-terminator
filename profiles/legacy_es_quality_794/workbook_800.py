"""Opt-in #800 workbook recipe for a fresh copy of the public #794 synthetic profile."""
from __future__ import annotations

import argparse
import csv
import json
from copy import deepcopy
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
PROFILE = "legacy_es_quality_794"
# Hand-count beforehand from the authored synthetic source. This is not the
# configured result, generated file or proof of any private production baseline.
EXPECTED_CHECKS = {
    "一月": 4, "北区": 7, "一月北区": 3, "设施": 8, "含兜底的全部主题": 10,
    "扣除命中后的余量": 5, "北区设施": 5, "设备主题命中": 5, "北区设备": 6,
    "全期精确重复组数": 2, "全期精确组内量": 5, "逐条主题回算涉及量": 5,
    "全期精确留一": 3, "逐月精确留一合计": 1, "末观察月净增": -1, "有效时点归时段量": 9,
}


def cols(*keys):
    return [{"key": key, "label": name} for key, name in keys]


def aggregate(id_, dimensions, key="count"):
    return {"id": id_, "title": id_, "module": "aggregate",
            "dimensions": [{"key": name, "field": field} for name, field in dimensions],
            "measures": [{"key": key, "op": "count", "unit": "条"}]}


def stage(target, base=HERE, versions=None):
    """Return no-data config. No local profile, evidence or ES index is mutated."""
    metric_doc, render, report = [yaml.safe_load((base / f"{part}.yaml").read_text())
                                  for part in ("metrics", "render", "report")]
    metrics = metric_doc["metrics"]
    definitions = {m["id"]: m for m in metrics}
    ledgers = render["ledgers"]
    section = "cross_delivery"
    proof = []
    render["ledger_business_directory"] = True
    render["ledger_filename"] = "同方案旧ES工作簿.xlsx"
    report["title"] = "同一份旧ES合成工作簿"
    report["outputs"] = {"markdown": [{"key": "markdown", "filename": "同方案旧ES正文.md"}],
                         "docx": [{"key": "docx", "filename": "同方案旧ES正文.docx"}]}
    report["chapters"][0]["sections"].append({"id": section, "title": "交付窗口、勾稽与来源", "renderer": "table_section", "metrics": []})
    # Keep the prior #794 ledgers; they are different, genuine rowsets.
    # Keep only representative prior Word tables plus new evidence blocks.
    prior = render["content_templates"]["sections"]["cube"]["blocks"]
    render["content_templates"]["sections"]["cube"]["blocks"] = [
        block for block in prior if block.get("rows") in ("quality_summary_rows", "exact_attribution_groups")]
    render["content_templates"]["sections"][section] = {"blocks": proof}

    def add(definition):
        metrics.append(definition)
        return definition["id"]

    def sheet(id_, title, metric, rows, columns, note, order=None, hidden=False, word=False, **options):
        block = {"sheet_name": title, "rows": rows, "columns": columns, "limit_unbounded": True,
                 "business_directory": {"group": "交付核对" if order else "同方案事实", "note": note, "hidden": hidden},
                 **options}
        if order:
            block["business_directory"]["order"] = order
        ledgers[id_] = {"metric": metric, "sheets": [block]}
        if word:
            proof.append({"type": "table", "title": title, "metric": metric, "rows": rows,
                          "columns": columns, "strict_row_source": True})
        return block

    count = ("count", "记录量")
    region = ("region", "地区")
    month = ("month", "账期")
    quality = deepcopy(definitions["quality"])
    for k in tuple(quality):
        if k.startswith(("duration_quality_low_detail", "duration_quality_region_missing",
                         "duration_quality_missing_fields", "duration_distribution_")):
            del quality[k]
    quality_columns = cols(count, ("matched", "命中量"), ("matched_pct", "命中率（%）"),
        ("timely", "及时量"), ("timely_pct", "及时率（%）"), ("resolved", "已解决量"), ("resolved_pct", "解决标记率（%）"),
        ("valid_score", "有效评分数"), ("mean_score", "均分"), ("completed", "完成状态量"),
        ("valid_duration", "有效时长数"), ("mean_hours", "平均小时"), ("overdue", "超24小时量"),
        ("overdue_pct", "超24小时占比（%）"), ("time_reversed", "时间倒挂量"), ("time_equal", "起止相同量"))
    for id_, title, dimensions in (
        ("q_month", "分月质量", (("@month", "月份"),)), ("q_region", "分区质量", (("region", "地区"),)),
        ("q_region_month", "地区分月质量", (("region", "地区"), ("@month", "月份"))),
        ("q_category", "分类质量", (("geo_category", "一级分类"),)),
        ("q_category_month", "分类分月质量", (("geo_category", "一级分类"), ("@month", "月份"))),
        ("q_region_category", "地区分类质量", (("region", "地区"), ("geo_category", "一级分类"))),
        ("q_region_theme", "地区主题命中", (("region", "地区"), ("theme", "主题"))),
        ("q_clock", "按时段核对", (("@slot", "时段"),)),
    ):
        add({**quality, "id": id_, "title": title, "duration_quality_axes": [axis for axis, _ in dimensions]})
        extras = {"row_filter": {"key": "axis1", "op": "contains", "value": "–"}} if id_ == "q_clock" else {}
        sheet(id_, title, id_, "quality_detail_rows", cols(*[(f"axis{i}", label) for i, (_, label) in enumerate(dimensions, 1)]) + quality_columns,
              "只按各组选定分母，空分母留白；时段从可解析创建时点取值。",
              order=2 if id_ == "q_month" else None, word=(id_ == "q_month"),
              reconciliation_id=id_, **({"worksheet_intro": {"title": "合成月度质量",
                    "notes": ["说明：按已录事项账期", "比率分别使用声明的有效分母"]}} if id_ == "q_month" else {}), **extras)

    # One upstream semantic reading, projected at eight request-defined
    # grains. None of these are copies of the same rowset under other names.
    duration_quality = cols(
        count, ("valid_duration", "有效时长数"), ("overdue", "超24小时"), ("overdue_pct", "超24小时率（%）"),
        ("low_score", "低评分数"), ("valid_score", "有效评分数"), ("timely_pct", "及时率（%）"),
        ("resolved_pct", "解决标记率（%）"), ("mean_hours", "平均小时"), ("mean_score", "均分"))
    category_axis=("geo_category","一级分类")
    region_axis=("region","地区")
    month_axis=("@month","月份")
    clock_axis=("@slot","时段")
    theme_axis=("theme","主题")
    for id_, title, dimensions in (
        ("q_region_category_month_slot","地区分类月份时段质量",(region_axis,category_axis,month_axis,clock_axis)),
        ("q_region_category_month_slot_theme","地区分类月份时段主题质量",(region_axis,category_axis,month_axis,clock_axis,theme_axis)),
        ("q_theme_slot","主题分时质量",(theme_axis,clock_axis)),
        ("q_category_slot","分类分时质量",(category_axis,clock_axis)),
        ("q_weekday","星期质量",(("@weekday","星期"),)),
        ("q_day","逐日质量",(("@day","提单日"),)),
        ("q_region_category_month","地区分类月质量",(region_axis,category_axis,month_axis)),
        ("q_theme","主题时长质量",(theme_axis,)),
    ):
        add({**quality, "id":id_, "title":title, "duration_quality_axes":[field for field,_ in dimensions]})
        sheet(id_,title,id_,"quality_detail_rows",
              cols(*[(f"axis{i}",label) for i,(_,label) in enumerate(dimensions,1)]) + duration_quality,
              "按真实分组统计，质量、评分和有效时长使用各自分母，未配置或缺失不记为零。")

    add({"id":"national_theme_share", "title":"主题占全部授权事项", "module":"scope_share",
         "share_key_field":"theme", "share_basis":"share_all"})
    sheet("national_theme_share","主题全量与份额","national_theme_share","rows",
          cols(("key","主题"),("numerator","记录量"),("pct","占全量（%）")),
          "分母是同一完整授权范围的总事项；不声称为带排行／月宽表、文本或人工释义的原目标全表。")
    add({"id":"region_theme_share", "title":"地区主题区内份额", "module":"scope_share",
         "share_key_field":"theme", "share_parent_field":"region", "share_basis":"share_parent"})
    sheet("region_theme_share","地区主题量与区内份额","region_theme_share","rows",
          cols(("parent","地区"),("key","主题"),("numerator","记录量"),("pct","区内占比（%）")),
          "同地区完整观察量做分母；文字相关度量只从同粒度授权源另行核对。")
    add({**quality,"id":"q_month_category_slot","title":"月份分类时段数量",
         "duration_quality_axes":["@month","geo_category","@slot"]})
    sheet("month_category_slot","月份分类时段数量","q_month_category_slot","quality_detail_rows",
          cols(("axis1","月份"),("axis2","一级分类"),("axis3","时段"),("count","单量")),
          "保留时段未知行；占该月该类的分母是否含未知时段，需原业务定义确认。")
    sheet("repeat_overview","地区精确重复概览","attributed_repeat","province_overview_rows",
          cols(("province","地区"),("province_group_count","重复组"),("province_duplicate_rows","重复单量"),
               ("province_share_pct","占本区（%）"),("province_excess_rows","理论留一余量"),
               ("top_theme","首位主题"),("top_theme_rows","首位重复单量"),
               ("top_theme_province_share_pct","占本区全部（%）"),("unmatched_duplicate_rows","未命中重复量")),
          "全期授权省份和网格精确组；两个比例各绑本区全量，不把余量和涉及行相加。尚未确认占全部重复的业务分母。")
    # Keep the main quality ledger and reuse its already-computed totals rather
    # than clone a second one-row table with the same facts.
    quality_total_block=ledgers["full_quality"]["sheets"][1]
    quality_total_block["columns"]=[*quality_total_block["columns"], *cols(
        ("timely_pct","及时率（%）"),("resolved_pct","解决标记率（%）"),("mean_hours","平均小时"))]

    totals = add(aggregate("all_month_events", {"month": "period"}.items()))
    add({"id": "independent_control", "module": "count_total", "title": "独立记录总量"})
    by_month = sheet("checks", "年度月量", totals, "items", cols(month, count),
          "按事实账期；不是报告目标日期，不补观察不到的月份。", order=3, reconciliation_id="by_month")
    sheet("region_source", "地区月事实", "geo_facts", "items", cols(("fact_rows", "事实行"), month, region),
          "保留同样的写入和值，隐藏不改公式。", hidden=True, page_rows=2, reconciliation_id="region_source")
    for ledger, id_ in (("repeat_scope", "exact_full"), ("intake_check", "intake")):
        ledgers[ledger]["sheets"][0].update(reconciliation_id=id_, limit_unbounded=True)
    ledgers["repeat_scope"]["sheets"][1].update(reconciliation_id="attribution", limit_unbounded=True)
    # Materialize the month-specific policy separately rather than sum global
    # members as if the month-local exact groups were the same groups.
    monthly = add({**definitions["attributed_repeat"], "id": "repeat_month", "title": "逐月精确重复", "duplicate_window": "per_month"})
    sheet("repeat_month", "逐月精确组", monthly, "exact_attribution_groups",
          cols(month, ("province", "地区"), ("involved_rows", "组内事项"), ("leave_one_excess", "月内留一")),
          "逐月独立聚组；跨月组不与这张表的余量相加。", reconciliation_id="repeat_month")
    sheet("candidates_dimension", "地区主题相似候选", "review_candidates", "similar_dimension_rows",
          cols(("province", "地区"), ("theme", "主题"), month, ("candidate_pairs", "候选对"), ("max_similarity", "最高相似度")),
          "全期和各月分别看；候选不是核减量。")

    add({"id": "category_month_change", "title": "一级二级月份相邻变化", "module": "within_group_rank",
         "inputs": {"source": "category_facts"}, "rank_result_rows": "items", "rank_result_groups": ["month", "parent"],
         "rank_result_object": "child", "rank_result_value": "occurrences", "rank_result_period_key": "month",
         "rank_result_adjacent": True, "rank_result_growth_threshold": 30})
    sheet("category_month_change", "一级二级相邻月", "category_month_change", "adjacent_month_rows",
          cols(("period", "月份"), ("group1", "一级"), ("key", "二级"), ("previous_value", "上月"),
               ("current_value", "本月"), ("change_pct", "环比（%）"), ("delta", "增减量"), ("state", "核对状态")),
          "同一个完整账期域，跳过标签显示顺序；不跨缺失月份拼环比。")
    sheet("category_growth_months", "分类严格阈上月份", "category_month_change", "growth_month_rows",
          cols(("group1", "一级"), ("key", "二级"), ("growth_months", "增长严格超过样例阈值的月份"),
               ("growth_count", "阈上月份数"), ("comparable_months", "可比较月数")), "没有可比较月，阈上月份与计数留空。")
    geo_category = add(aggregate("geo_category_facts", {"category": "geo_category", "region": "region"}.items()))
    add({"id": "category_concentration", "title": "完整类别地区集中度", "module": "category_concentration",
         "inputs": {"source": geo_category}, "concentration_category_key": "category",
         "concentration_region_key": "region", "concentration_count_key": "count"})
    sheet("concentration", "完整类别地区集中度", "category_concentration", "rows",
          cols(("level1", "一级"), ("top_province", "首位区"), ("top_province_count", "首位量"),
               ("top_share_pct", "首位占比（%）"), ("cr3_provinces", "前三地区"), ("cr3_share_pct", "CR3（%）"),
               ("hhi", "HHI"), ("top_province_lq", "首位区区位商"),
               ("lq_province", "区位商最高地区"), ("lq_value", "最高区位商")),
          "分母是完整类别地区上游，不从显示榜估算；首位数量与区位商榜首各自计算。")
    sheet("concentration_details", "类别地区双口径", "category_concentration", "detail_rows",
          cols(("level1", "一级"), ("province", "地区"), count, ("share_in_level1_pct", "占全国该类（%）"),
               ("share_in_province_pct", "占本区（%）"), ("lq", "区位商")), "以同一完整类别×地区计数为权威基础。")

    add({**definitions["attributed_repeat"], "id": "repeat_joint", "title": "重复组联合信号",
         "duplicate_joint_review": True, "duplicate_joint_fragment": "设备", "duplicate_joint_short_max": 5,
         "duplicate_joint_public_regions": ["北", "南"], "duplicate_joint_public_themes": ["设备", "其他"]})
    sheet("repeat_joint_group", "跨月组与逐月留一", "repeat_joint", "exact_joint_province_rows",
          cols(("province", "地区"), ("observed", "已观察"), ("eligible", "精确候选行"),
               ("cross_month_rows", "跨月组内单量"), ("multiple_order_groups", "多记录号组数"),
               ("monthly_leave_one", "逐月分别可减"), ("month_unknown", "没有实际账期的重复成员")),
          "只用同一范围的确切组成员；显示数量不是实际核减。")
    sheet("repeat_joint_text", "重复主题正文信号", "repeat_joint", "exact_joint_theme_rows",
          cols(("province", "地区"), ("theme", "主题"), ("involved", "重复单量"),
               ("fragment_hits", "含指定子串"), ("short_hits", "文字不超样例阈值")),
          "不把别的主题的相似文本或聚合占比拼成组内命中。")
    add({"id": "clock_joint", "title": "当前事实同条时间与文本信号", "module": "elapsed_duration_audit",
         "duration_start_field": "created_time", "duration_end_field": "closed", "duration_month_field": "period",
         "duration_region_field": "region", "duration_timezone": "UTC",
         "duration_joint_review": True, "duration_joint_time_condition": "minute_equals_period_month",
         "duration_joint_content_field": "candidate_text", "duration_joint_fragment": "设备", "duration_joint_short_max": 5,
         "duration_joint_unmatched_field": "matched", "duration_joint_unmatched_values": ["false"],
         "duration_joint_matched_values": ["true"], "duration_joint_public_regions": ["北", "南"]})
    sheet("clock_joint", "同条时间与文本信号", "clock_joint", "duration_joint_rows",
          cols(region, month, ("observed", "本范围记录量"), ("fragment_count", "含指定子串"),
               ("fragment_unmatched", "其中明确未命中"), ("fragment_status_unknown", "含词但命中状态未知"),
               ("short_lines", "短文本"), ("start_known", "开始可比较"), ("start_minute_matches", "创建分钟等于月号"),
               ("end_known", "结束可比较"), ("end_minute_matches", "完成分钟等于月号"),
               ("start_unknown", "开始未知"), ("end_unknown", "完成未知")),
          "使用此样例明确选定的独立账期和 UTC，不是平台默认的业务异常判断。")

    def item(table, column=None, where=None, *, sign="add"):
        value = {"table": table, "kind": "sum" if column else "rows", "sign": sign}
        if column:
            value["column"] = column
        if where:
            value["where"] = [{"column": k, "value": v} for k, v in where.items()]
        return value

    rules = {
        "一月": [item("q_month", "count", {"axis1": "2026-01"})],
        "北区": [item("q_region", "count", {"axis1": "北"})],
        "一月北区": [item("region_source", "fact_rows", {"month": "2026-01", "region": "北"})],
        "设施": [item("q_category", "count", {"axis1": "设施"})],
        "含兜底的全部主题": [item("q_region_theme", "count")],
        "扣除命中后的余量": [item("q_region_theme", "count"), item("q_region_theme", "matched", sign="subtract")],
        "北区设施": [item("q_region_category", "count", {"axis1": "北", "axis2": "设施"})],
        "设备主题命中": [item("q_region_theme", "matched", {"axis2": "设备"})],
        "北区设备": [item("q_region_theme", "count", {"axis1": "北", "axis2": "设备"})],
        "全期精确重复组数": [item("exact_full")],
        "全期精确组内量": [item("exact_full", "involved_rows")],
        "逐条主题回算涉及量": [item("attribution", "involved_rows")],
        "全期精确留一": [item("exact_full", "leave_one_excess")],
        "逐月精确留一合计": [item("repeat_month", "leave_one_excess")],
        "末观察月净增": [item("by_month", "count", {"month": "2026-04"}),
                           item("by_month", "count", {"month": "2026-03"}, sign="subtract")],
        "有效时点归时段量": [item("q_clock", "count")],
    }
    by_month["reconciliation"] = [
        {"label": label, "control": {"kind": "fixed", "value": EXPECTED_CHECKS[label]},
         "actual": {"kind": "combine", "terms": terms}} for label, terms in rules.items()]
    by_month["reconciliation"][4]["control"] = {"kind": "metric", "metric": "independent_control"}
    if versions is not None:
        if versions.keys() != {"personnel", "feedback", "classification", "history", "review"}:
            raise ValueError("Bind exactly the five explicitly authorized synthetic source versions")
        from terminator.data.auxiliary_evidence import source_ref

        def source(id_, mode, **params):
            selected = versions[mode]
            ref = {"evidence_source": selected["id"], "evidence_version": selected["version"]}
            source_ref(selected["id"], selected["version"])
            return add({"id": id_, "module": "auxiliary_evidence", "title": id_, "evidence_mode": mode, **ref, **params})

        staff = source("staff_evidence", "personnel")
        add({"id": "region_staff", "module": "result_key_join", "title": "同口径人员分母",
             "inputs": {"left": "geo_facts", "right": staff}, "join_keys": ["month", "region"], "join_left_rows": "items",
             "join_left_keys": ["month", "region"], "join_left_columns": ["fact_rows=fact_rows"], "join_right_rows": "rows",
             "join_right_keys": ["period", "region"], "join_right_columns": ["people=people"]})
        sheet("staff", "地区月人员分母", "region_staff", "rows",
              cols(month, region, ("fact_rows", "事实行"), ("people", "人数")), "提供人数0不是可除分母；未登记人数为空。", order=5, word=True)
        sheet("staff_ver", "人员授权版本", staff, "rows",
              cols(("period", "账期"), region, ("people", "人数"), ("source_version", "版本")), "只读本方案绑定版本。")
        feedback = source("feedback_evidence", "feedback")
        sheet("feedback", "独立回执原状态", feedback, "rows",
              cols(("period", "账期"), region, ("state", "回执状态"), ("feedback", "脱敏反馈"),
                   ("reply", "脱敏答复"), ("source_version", "版本")), "只展示原状态，不进入模型或核减。", word=True)
        add({"id": "feedback_join", "module": "result_key_join", "title": "完整回执和事实",
             "inputs": {"left": "geo_facts", "right": feedback}, "join_keys": ["month", "region"],
             "join_left_rows": "items", "join_left_keys": ["month", "region"], "join_left_columns": ["fact_rows=fact_rows"],
             "join_right_rows": "receipt_rows", "join_right_keys": ["period", "region"],
             "join_right_columns": ["feedback_count=feedback_count", "receipts=receipts", "pending=pending"]})
        sheet("feedback_join", "地区月反馈计数", "feedback_join", "rows",
              cols(month, region, ("fact_rows", "事实行"), ("feedback_count", "显式反馈数"),
                   ("receipts", "回执"), ("pending", "待回复")), "显式无反馈0，未报或未授权为空。", order=4)
        category = source("category_evidence", "classification", inputs={"facts": "category_facts"},
                          evidence_fact_rows="items", evidence_fact_period="month", evidence_fact_parent="parent",
                          evidence_fact_child="child", evidence_fact_value="occurrences")
        sheet("category", "本期分类字典", category, "rows",
              cols(("period", "账期"), ("parent", "一级"), ("child", "二级"),
                   ("definition", "标准定义"), ("aliases", "来源别名"), ("fact_value", "本期量"),
                   ("evidence_state", "对照状态"), ("source_version", "版本")), "期＋父键＋子键不同不能合并。", order=6, word=True)
        selected = versions["history"]
        source_ref(selected["id"], selected["version"])
        add({"id": "history_evidence", "module": "history_compare", "title": "同标签历史",
             "history_match_mode": "exact_label", "history_evidence_source": selected["id"],
             "history_evidence_version": selected["version"], "theme_field": "theme", "province_field": "region"})
        sheet("history", "历史精确标签", "history_evidence", "exact_label_rows",
              cols(("evidence_ref", "历史键"), ("year", "原期"), ("category", "原分类"), ("problem", "历史问题"),
                   ("phrase", "匹配标签"), ("province", "原区"), ("history_resolved", "原状态"),
                   ("national_count", "全国同标签"), ("regional_count", "原区同标签"),
                   ("source_version", "版本")), "各历史行不能相加做全国总量，也不据此认定复发。", word=True)
        add(aggregate("review_facts", {"period": "period", "kind": "city", "ref": "geo_category"}.items()))
        review = source("manual_evidence", "review", inputs={"facts": "review_facts"}, evidence_fact_rows="items",
                        evidence_fact_period="period", evidence_fact_kind="kind", evidence_fact_ref="ref", evidence_fact_value="count")
        sheet("review", "人工复核与当前事实", review, "rows",
              cols(("period", "账期"), ("kind", "证据类"), ("ref", "证据对象"), ("owner", "责任岗"),
                   ("advice", "人工建议"), ("verify", "复核动作"), ("indicator", "观察指标"),
                   ("fact_value", "本期事实"), ("evidence_state", "核对状态"), ("source_version", "版本")),
              "按账期＋证据类＋稳定对象复核；人工文字不是数值，无资料的事实也不丢。", word=True)
    # Evidence is deliberately absent until explicitly bound to actual saved
    # versions in this profile; do not carry source IDs across profiles.
    target.mkdir(parents=True, exist_ok=False)
    for part, data in (("metrics", metric_doc), ("render", render), ("report", report)):
        (target / f"{part}.yaml").write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False))
    (target / "data.yaml").write_bytes((base / "data.yaml").read_bytes())


def evidence(target):
    from seed import write_evidence_fixtures

    target.mkdir(parents=True, exist_ok=False)
    write_evidence_fixtures(target)
    extras = {
        "personnel": (("period", "region", "people"), (
            ("2026-02", "北", 0), ("2026-02", "南", 7), ("2026-03", "北", 8))),
        "history": (("ref", "phrase", "province", "year", "category", "problem", "resolved"), (
            ("H-N", "设备", "北", "2025-03", "合成旧类", "历史设备甲", "待核"),
            ("H-S", "设备", "南", "2025-04", "合成旧类", "历史设备乙", "曾回执"))),
        "review": (("period", "kind", "ref", "owner", "advice", "verify", "indicator"), (
            ("2026-03", "C01", "设施", "核对岗", "先核业务范围", "核原期", "事项量"),
            ("2026-03", "C01", "只有人工记录", "核对岗", "仍待来源", "待接入", "事项量"))),
    }
    for key, (header, values) in extras.items():
        with (target / f"{key}.csv").open("x", encoding="utf-8-sig", newline="") as output:
            writer = csv.writer(output)
            writer.writerow(header)
            writer.writerows(values)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--stage", type=Path, help="new private profiles/legacy_es_quality_794 directory")
    mode.add_argument("--evidence", type=Path, help="new directory for the five authored synthetic auxiliary tables")
    parser.add_argument("--versions", type=Path, help="JSON mapping of the five evidence modes to registered {id, version}; no file paths or secrets")
    args = parser.parse_args()
    if args.stage:
        versions = json.loads(args.versions.read_text()) if args.versions else None
        stage(args.stage, versions=versions)
    else:
        evidence(args.evidence)
