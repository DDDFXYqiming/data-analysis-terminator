import { useEffect, useMemo, useState } from "react";
import { Button, Input, InputNumber, Modal, Select, Switch, Tooltip, message } from "antd";
import { ApiError, createMetric, fetchLinkedSources, fetchLedgers, fetchProfile, humanError, previewMetric, previewSummaryInputs, saveProfile, type LinkedSources, type MetricRevisionReceipt } from "../api";
import { classifyRunError } from "../runError";
import { matchesFieldType } from "../fieldTypes";
import type { PoolField } from "../useProfile";
import type { MetricPreviewResult, ModuleSchema } from "../types";

import { HistoryListFields, HistoryListTrial, type HistorySource } from "./HistoryListFields";
import { NestedMetricFields, nestedMetricProblem } from "./NestedMetricFields";
import { ClassificationReviewTrial } from "./ClassificationReviewTrial";
import { ScoreTopicTrial } from "./ScoreTopicTrial";
import { LLMPreviewScope } from "./LLMPreviewScope";
import { ChapterSummaryInputs, ChapterSummaryInputsPreview, type SummaryInputsResult, type SummaryPicks, type SummarySources } from "./ChapterSummaryInputs";
import { NumberDisplayFields } from "./NumberDisplayFields";
import { SavedAggregateFields } from "./SavedAggregateFields";
import { displayRuleProblem, type DisplayPolicy, type NumberDisplay } from "../numberDisplay";
import { metricDelta, savedAggregate, seedMetric, type MetricUse } from "../metricEdit";
import { AggregateFields, aggregateParams } from "./AggregateFields";
import { AdjacentPeriodFields, adjacentInputs, adjacentParams } from "./AdjacentPeriodFields";
import { aliasOf, formModule, moduleRestriction, omittedFormParams, sourceRestriction, requiredParam, usableModule } from "../catalogInfo";

const creatableMetric = (schema: ModuleSchema) => schema.name === "period_decomposition" || usableModule(schema);

function fieldGroup(param: Param, moduleName: string): "required" | "common" | "advanced" {
  if (requiredParam(param)) return "required";
  if (moduleName === "classification_review" || param.key.startsWith("quality_score_")) return "common";
  if (moduleName === "history_compare" && ["province_field", "content_field", "theme_field", "object_field"].includes(param.key)) return "common";
  if (moduleName === "elapsed_duration_audit" && param.key !== "duration_timezone") return "common";
  if (moduleName === "topic_facts" && (param.key.startsWith("topic_review_") ||
      ["topic_text_review", "content_field", "province_field", "theme_field",
       "category_field", "category_two_field"].includes(param.key))) return "common";
  if (moduleName === "duplicate_groups" && (param.key.startsWith("duplicate_") ||
      ["content_field", "grid_field", "province_field", "theme_field", "record_field", "time_field", "min_chars", "scope", "similarity_threshold"].includes(param.key))) return "common";
  if (["size", "sub_agg", "calendar_interval", "top_n", "top_size", "display_top_n", "emerging_top_n", "emerge_min", "calendar_group_field", "calendar_measure", "calendar_value_field",
    "calendar_timezone", "calendar_as_of", "calendar_gaps", "calendar_reset", "shown_start", "shown_end",
    "reverse_display", "window_periods", "min_periods", "include_current", "rank_group_field", "rank_measure", "rank_value_field",
    "rank_direction", "rank_ties", "rank_boundary", "rank_limit", "rank_time_field", "rank_start", "rank_end",
    "current_board_only", "movement_limit", "pivot_row_grain", "pivot_column_grain", "pivot_include_count", "pivot_value_field",
    "pivot_distinct_field", "pivot_hit_field", "pivot_eligible_field", "pivot_row_total", "pivot_column_total", "pivot_grand_total",
    "share_parent_field", "share_amount_field", "share_basis", "share_filter_field", "share_filter_values", "share_top_n",
    "conversion_group_field", "base_op", "base_value", "conversion_op", "conversion_value",
    "audit_source", "lookup_mode", "lookup_collision", "lookup_prefix", "lookup_group_column", "lookup_filter_column",
    "lookup_filter_value", "lookup_amount_field", "lookup_limit", "revision_mode", "revision_keys", "revision_time",
    "revision_version", "revision_amount", "revision_limit", "quality_source", "distinct_mode", "distinct_capacity", "clean_source", "clean_active", "clean_trim",
    "clean_aliases", "clean_fill", "clean_limit"].includes(param.key)) return "common";
  return "advanced";
}

function paramProblem(param: Param, value: unknown): string {
  if (value === undefined || value === null || value === "") return "";
  if (param.key === "sub_agg" && param.type === "object") {
    const group = value as { field?: string; size?: number };
    if (!group.field) return "请选择每个时间段内的分类字段";
    if (!Number.isInteger(group.size) || !group.size || group.size < 1 || group.size > 1000) return "分类数量应为 1 至 1000 的整数";
  }
  if (typeof value === "number" && !Number.isFinite(value)) return "请填写数字";
  if (param.key === "duration_limit_hours" && (typeof value !== "number" || value < 0 || value > 876000)) return "阈值应为 0–876000 小时";
  if (param.key === "duration_slot_hours" && (typeof value !== "number" || ![1,2,3,4,6,8,12,24].includes(value))) return "每个时段的小时数须整除 24";
  if (param.key === "duration_evidence_limit" &&
      (typeof value !== "number" || !Number.isInteger(value) || value < 1 || value > 200)) return "最多 1–200 条脱敏证据";
  if (param.key === "duration_timezone" && (typeof value !== "string" || !/^(UTC|[+-](?:(?:0\d|1[0-3]):[0-5]\d|14:00))$/.test(value))) return "请使用 UTC 或固定偏移，例如 +08:00";
  if (param.key === "duplicate_min_repeats" &&
      (typeof value !== "number" || !Number.isInteger(value) || value < 2 || value > 100000)) return "最少重复行数应为 2–100000";
  if (param.key === "similarity_threshold" && (typeof value !== "number" || value < 0 || value > 1)) return "相似度阈值应为 0–1";
  if (["display_top_n", "emerging_top_n", "emerge_min"].includes(param.key) &&
      (typeof value !== "number" || !Number.isInteger(value) || value < 1 || value > 100000)) return "请输入 1–100000 的整数";
  if (param.key === "distinct_capacity" && (typeof value !== "number" || !Number.isInteger(value) || value<128 || value>16384)) {
    return "样本容量必须是 128 至 16384 的整数";
  }
  if (["window_anomaly_pct", "window_anomaly_delta"].includes(param.key))
    return typeof value === "number" && value > 0 && value <= 1e12 ? "" : "请输入大于 0 且不超过 1000000000000 的数";
  const numeric = typeof value === "number" || typeof value === "string";
  const v = Number(value);
  if (numeric && (param.key.endsWith("_pct") || param.key.endsWith("_threshold")) && Number.isFinite(v) && (v < 0 || v > 100)) {
    return "取值范围 0–100";
  }
  return "";
}
import { TrialResultView } from "./TrialResultView";
import { DuplicateTrialResult, SimilarityTrialResult } from "./DuplicateTrialResult";
import { DurationAuditTrial } from "./DurationAuditTrial";
import { ProjectionFields } from "./ProjectionFields";
import { ResultKeyJoinFields, joinInputs, joinParams } from "./ResultKeyJoinFields";
import { ConcentrationSource, ResultRankFields } from "./ResultRankFields";
import { CalculationFields, calculationDefinition } from "./CalculationFields";
import { HintIcon } from "./HintIcon";
import { EvidenceBinding, evidenceInputs, evidenceParams, evidenceReady } from "./EvidenceBinding";

const optionNames: Record<string, string> = {
  legacy_grid_normalized: "旧版：网格＋删除空白后的正文",
  province_grid_raw: "精确：省份＋网格＋原始正文",
  combined: "全期合并（可跨月成组）", per_month: "逐月分组（不同月不并组）",
  exclude: "排除空键", group: "把空键单独成组",
  valid_only: "仅有效时长行（默认）", all_rows: "全部取数行（比较口径）",
  exact:"精确统计", estimated:"估算（用样本容量控制开销）",
  latest:"保留最新", earliest:"保留最早", keep_all:"关闭（保留全部）",
  primary:"当前主表", auxiliary:"当前辅助字典", left:"左关联（保留所有主表行）", inner:"内关联（只保留匹配行）",
  prefix:"为补充字段加前缀", reject_collision:"不加前缀，有重名就报错",
  share_all: "方案全体", share_parent: "同一父组", share_selected: "业务筛选后全体",
  eq: "等于", ne: "不等于", gt: "大于", gte: "大于或等于", lt: "小于", lte: "小于或等于",
  is_null: "为空", not_null: "非空",
  count: "记录数", sum: "求和", avg: "均值", gap_auto: "按度量处理", gap_empty: "留空", gap_zero: "整期无记录补零",
  reset_none: "连续累计", reset_year: "按年重置",
  rank_desc: "从高到低", rank_asc: "从低到高", competition: "并列跳号", dense: "并列不跳号", ordinal: "稳定唯一序号",
  by_rank: "按名次（含同分）", by_rows: "严格限制行数（同分按对象键）",
  line: "折线图", bar: "柱状图", pie: "饼图", area: "面积图",
  default: "默认范围", all: "全部数据", any: "不限",
  missing: "统计缺失", exists: "统计有值", day: "按日", week: "按周", month: "按月",
  quarter: "按季", year: "按年", mon:"周一", sun:"周日", first: "首次达到即止", include_ties: "包含边界同值项",
};

function isFieldParam(key: string) {
  return key === "field" || key.endsWith("_field") || ["revision_time","revision_version","revision_amount"].includes(key);
}

function acceptsField(key: string, field: PoolField, declared?: unknown) {
  if (declared) return matchesFieldType(field.type, declared);
  if (/date|time|month/.test(key)) return field.type === "datetime";
  if (/categor|group|label|topic|theme|province/.test(key)) return field.type !== "datetime";
  return true;
}

type Param = ModuleSchema["params"][number];
type Draft = Record<string, unknown>;

function extra(param: Param): Record<string, unknown> {
  return param as unknown as Record<string, unknown>;
}

function isArrayParam(param: Param) {
  return param.type === "array" && typeof extra(param).itemType === "string";
}

function initialValue(param: Param): unknown {
  const value = extra(param).default;
  if (value !== undefined && value !== null) return value;
  if (isArrayParam(param)) return [];
  return undefined;
}

function buildDraft(schema: ModuleSchema): Draft {
  const draft: Draft = {};
  for (const param of schema.params) {
    const value = initialValue(param);
    if (value !== undefined) draft[param.key] = value;
  }
  return draft;
}

function legacyTopicFallback(moduleName: string, key: string) {
  return moduleName === "topic_facts" && (key === "fallback_labels" || key === "fallback_objects");
}

function cleanParams(schema: ModuleSchema, draft: Draft) {
  const out: Record<string, unknown> = {};
  for (const param of schema.params) {
    const value = draft[param.key];
    if (value === undefined || value === null) continue;
    if (typeof value === "string" && !value.trim()) continue;
    if (Array.isArray(value) && !value.length) continue;
    // The legacy reader uses list items literally and ignores a scalar fallback.
    if (legacyTopicFallback(schema.name, param.key)) {
      out[param.key] = value;
      continue;
    }
    out[param.key] = param.key === "quality_rules" ? JSON.stringify(value) : isArrayParam(param)
      ? (value as unknown[]).map((item) => (typeof item === "string" ? item.trim() : item)).filter((item) => item !== "")
      : value;
  }
  return out;
}

function availableId(seed: string, used: Set<string>) {
  const stem = seed.toLowerCase().replace(/[^a-z0-9_-]+/g, "_");
  const base = /^[a-z_][a-z0-9_-]+$/.test(stem) ? stem.slice(0, 49) : "metric";
  let candidate = base;
  for (let n = 2; used.has(candidate); n++) {
    const suffix = `_${n}`;
    candidate = base.slice(0, 49 - suffix.length) + suffix;
  }
  return candidate;
}

function idProblem(id: string, used: Set<string>) {
  if (!id) return "";
  if (/\s/.test(id)) return "指标 ID 不能包含空格，可用下划线分隔。";
  if (!/^[a-z_]/.test(id)) return "请用小写英文字母或下划线开头，例如 lib_total。";
  if (!/^[a-z0-9_-]+$/.test(id)) return "只能使用小写英文字母、数字、下划线和连字符。";
  if (id.length < 2 || id.length > 49) return "指标 ID 的长度应为 2 到 49 个字符。";
  if (used.has(id)) return "这个指标 ID 已存在，请换一个或点击「自动生成」。";
  return "";
}

function failureHint(error: unknown, saving = false) {
  const detail = humanError(error);
  if (error instanceof ApiError) {
    if (error.status === 404) return "找不到这个方案，请重新选择方案。";
    if (error.status === 409) {
      return detail.includes("报告正在运行")
        ? "报告正在运行，请等报告完成后再保存。"
        : "方案已发生变化，请刷新页面并核对指标后再保存。";
    }
    if (error.status === 422) return "请核对参数格式，数字参数只能填写数字。";
    if (error.status >= 500) return saving
      ? "服务暂时不可用，请恢复连接并确认指标是否已保存后再试。"
      : "服务暂时不可用，请检查后端服务后重新试跑。";
  }
  if (error instanceof TypeError) return saving
    ? "未收到保存结果，请恢复连接并核对指标列表后再试。"
    : "无法连接服务，请检查连接后重试。";
  const info = classifyRunError(detail);
  if (info.kind === "data" || info.kind === "model") return info.hint;
  const reason = /[一-龥]/.test(detail) && !/^\d{3}\s|[{}]/.test(detail) ? `${detail}。` : "";
  return `${reason}请检查所选模块、字段和参数后重试。`;
}

function ResultView({ result }: { result: MetricPreviewResult }) {
  if (result.requiresLLM) return <p className="metric-result warn">{result.reason || "需要 AI 模型，试跑已跳过"}</p>;
  const data = result.data as Record<string, unknown> | undefined;
  if (result.mock || result.error || data?._error) {
    return <p role="alert" className="metric-error">试跑没有取得真实结果。{failureHint(result.error || data?._error)}</p>;
  }
  if (!data) return <p className="metric-result">试跑没有返回数据，请检查所选字段和统计范围。</p>;
  if (data.summaryInputs === true) return <ChapterSummaryInputsPreview data={data as unknown as SummaryInputsResult}/>;
  if ("chapter_id" in data && ("text" in data || "_finding_notice" in data)) {
    return <p className="metric-result" role="status">{String(data.text || data._finding_notice || "本期未生成摘要。")}</p>;
  }
  if (data.classificationReview === true) return <ClassificationReviewTrial data={data} />;
  if (data.lowScoreReview === true) return <ScoreTopicTrial data={data} />;
  if (typeof data.source_state === "string" && Array.isArray(data.phrase_rows)) return <HistoryListTrial data={data} />;
  if (data.linkSeries) {
    const audit=Array.isArray(data.auditRows)?data.auditRows as Record<string,unknown>[]:[];
    const counts=typeof data.matchingRows==="number"
      ? `匹配 ${data.matchingRows}/${data.mainRows} 行，空键 ${data.emptyKeys} 行，主表孤立 ${data.orphanRows} 行，未使用字典键 ${data.unusedDictionaryKeys} 个`
      : "";
    return <>
      {data.scope&&<p role="status" className="metric-note">{String(data.scope)}</p>}
      {counts&&<p>{counts}</p>}
      {data.status==="ok"&&<TrialResultView data={data}/>}
      {audit.length>0&&<details open><summary>对账明细（限量样例）</summary><ul>
        {audit.map((row,i)=><li key={i}>{String(row.category)} · {String(row.key??"空")} · {String(row.affected)} 行
          {row.positions? `（源行 ${row.positions}）`:""}</li>)}
      </ul></details>}
    </>;
  }
  if ((data.rankSeries || data.calendarSeries || data.pivotSeries || data.scopeSeries) && data.status !== "ok") {
    return <p className="metric-result warn" role="status">{String(data.reason || data.scope || "没有可用的结果")}</p>;
  }
  if (data.topic_text_review === true) {
    const row = (data.text_review_summary_rows as Record<string, unknown>[] | undefined)?.[0] ?? {};
    const count = (value: unknown) => value == null ? "不适用" : String(value);
    return <section className="metric-result" aria-label="脱敏文本试跑结果" role="status">
      <p>授权范围 {count(row.observed)} 条 · 有效文本 {count(row.valid_text)} · 空文本 {count(row.blank_text)}</p>
      <p>短句 {count(row.short_count)} · 整句相等 {count(row.exact_records)} · 词表命中记录 {count(row.keyword_records)}</p>
      <p>{String(row.note ?? "")} 分组和逐词次数请查看各自独立行集；试跑不代表已下载成品。</p>
    </section>;
  }
  if (data.duration_totals && data.duration_rules) return <DurationAuditTrial data={data}/>;
  if (data.exact_totals && data.exact_rules) return <DuplicateTrialResult data={data}/>;
  if (data.similar_review) return <SimilarityTrialResult data={data}/>;
  if (data.derived === true) return <p className="metric-result">该指标依赖完整分析，请运行报告查看结果。</p>;
  return <TrialResultView data={data} />;
}

export default function MetricCreator({
  profile,
  modules,
  poolFields,
  metrics,
  definitions = {},
  onCreated,
  onClose,
  initialModule,
  profileLabel,
  addTarget,
  local = false,
  editId, impact, onLocate, numberDisplay, onDisplaySaved, displayDisabled,
}: {
  local?: boolean;
  editId?: string;
  impact?: { uses: MetricUse[]; downstream: string[] };
  onLocate?: (use: MetricUse) => void;
  numberDisplay?: DisplayPolicy;
  onDisplaySaved?: (policy?: DisplayPolicy) => void;
  displayDisabled?: boolean;
  profile: string;
  modules: ModuleSchema[];
  poolFields: PoolField[];
  metrics: { id: string }[];
  definitions?: Record<string, Record<string, unknown>>;
  initialModule: string;
  profileLabel: string;
  addTarget?: string;
  onClose: () => void;
  onCreated: (id: string, revision: MetricRevisionReceipt | null) => void | Promise<void>;
}) {
  const usable = useMemo(() => modules.filter(m => creatableMetric(m) && !sourceRestriction(m, local)).map(formModule), [modules, local]);
  if (!initialModule && local) initialModule = "aggregate";
  const initial = usable.find(m => m.name === initialModule);
  const [error, setError] = useState("");
  const [reserved, setReserved] = useState<string[]>([]);
  const [id, setId] = useState(editId ?? "");
  const [moduleName, setModuleName] = useState(initialModule);
  const [editingSnapshot] = useState(() => editId ? JSON.stringify(definitions[editId]) : undefined);
  const existing = editId ? definitions[editId] : undefined;
  const cleaning = editId && initialModule === "source_cleaning";
  const genericEdit = !!editId && !cleaning;
  const [seed] = useState<Draft>(() => ({...(initial ? buildDraft(initial) : {}),...(existing ? seedMetric(existing) : {}),
    ...(existing?.module==="auxiliary_evidence" ? {evidence_fact_id:(existing.inputs as Draft)?.facts} : {}),
    ...(existing?.module==="result_key_join" ? {join_left_id:(existing.inputs as Draft)?.left,join_right_id:(existing.inputs as Draft)?.right} : {}),
    ...(existing?.module==="period_decomposition" ? {adjacentFactId:(existing.inputs as Draft)?.facts,adjacentReportId:(existing.inputs as Draft)?.reporting} : {})}));
  const [draft, setDraft] = useState<Draft>(seed);
  const [baseFormat,setBaseFormat] = useState(() => editId ? numberDisplay?.metrics?.[editId] : undefined);
  const [format,setFormat] = useState<NumberDisplay | undefined>(baseFormat);
  const [styleBusy,setStyleBusy] = useState(false);
  const [ledgerRefs,setLedgerRefs] = useState<string[] | null>(null);
  const affected = JSON.stringify(editId ? [editId,...(impact?.downstream ?? [])] : []);
  useEffect(() => {
    const ids = new Set<string>(JSON.parse(affected));
    if (!ids.size) return;
    let live = true;
    setLedgerRefs(null);
    fetchLedgers(profile).then(result => {
      if (live) setLedgerRefs(result.ledgers.filter(ledger=>ids.has(ledger.metric))
        .flatMap(ledger=>ledger.sheets.map(sheet=>sheet.sheetName)));
    }).catch(()=>{if(live)setLedgerRefs([])});
    return ()=>{live=false};
  },[profile,affected]);
  const formatProblem = format && displayRuleProblem(format);
  const formatDirty = JSON.stringify(format) !== JSON.stringify(baseFormat);
  const [linkedSources,setLinkedSources]=useState<LinkedSources>();
  const [linkedError,setLinkedError]=useState("");
  useEffect(()=>{
    if (!["source_key_audit","lookup_reconcile","column_quality","source_cleaning","classification_review"].includes(moduleName)) return;
    let live=true;
    fetchLinkedSources(profile).then(info=>{if(live)setLinkedSources(info)}).catch(e=>{
      if(live)setLinkedError(humanError(e));
    });
    return ()=>{live=false};
  },[profile,moduleName]);
  const [trial, setTrial] = useState<MetricPreviewResult | null>(null);
  const [busy, setBusy] = useState<"" | "trial" | "inputs" | "save">("");
  const [advancedOpen, setAdvancedOpen] = useState(false);

  const skipped = modules.length - usable.length;
  const originalSchema = modules.find(m => m.name === moduleName);
  const summaryEdit = !!editId && moduleName === "chapter_summary";
  const coverageEdit = !!editId && moduleName === "topic_coverage";
  const pairedInputs = existing?.inputs as Record<string, unknown> | undefined;
  const windowEdit = !!editId && moduleName === "directional_contribution" && Array.isArray(existing?.window_keys)
    && typeof pairedInputs?.before === "string" && typeof pairedInputs?.after === "string";
  const history = moduleName === "history_compare";
  const nested = moduleName === "terms_nested";
  const savedFields = summaryEdit ? new Set(["prompt","pick","narrative_digits"])
    : coverageEdit ? new Set(["display_top_n","emerging_top_n","emerge_min"])
    : windowEdit ? new Set(["top_n","window_small_base","window_anomaly_pct","window_anomaly_delta"]) : null;
  const schema = originalSchema && savedFields && !sourceRestriction(originalSchema, local)
    ? {...originalSchema, params: originalSchema.params.filter(param => savedFields.has(param.key))}
    : usable.find(m => m.name === moduleName);
  const omittedParams = originalSchema && schema ? omittedFormParams(originalSchema).filter(p => !p.key.startsWith("rank_result_") && !p.key.startsWith("concentration_") && !p.key.startsWith("formula_result_")) : [];
  const requiredParams = schema?.params.filter((param) => fieldGroup(param, moduleName) === "required") ?? [];
  const commonParams = schema?.params.filter((param) => windowEdit || fieldGroup(param, moduleName) === "common") ?? [];
  const advancedParams = windowEdit ? [] : schema?.params.filter((param) => fieldGroup(param, moduleName) === "advanced") ?? [];

  const used = new Set([...metrics.map((m) => m.id).filter(mid=>mid!==editId), ...reserved]);
  const idError = idProblem(id, used);
  const portable = moduleName === "aggregate";
  const versionedEvidence = moduleName === "auxiliary_evidence";
  const projection = moduleName === "result_projection";
  const keyJoin = moduleName === "result_key_join";
  const movement = moduleName === "rank_movement";
  const decomposesPeriod = moduleName === "period_decomposition";
  const adjacentPeriod = decomposesPeriod && draft.adjacent_periods === true;
  const rankMode = moduleName === "within_group_rank";
  const concentration = moduleName === "category_concentration";
  const exactConcentration = concentration && (local || draft.concentrationUseResult===true || !!draft.concentration_category_key);
  const concentrationKeys=["concentration_category_key","concentration_region_key","concentration_count_key"];
  const concentrationLegacy=["level1_field","province_field","lq_threshold","hhi_labels","level1_size","province_size","hhi_levels","detail_limit","scope"];
  const hideConcentration = (key:string) => exactConcentration&&concentrationLegacy.includes(key);
  const concentrationReady = exactConcentration && typeof draft.source_id==="string" && concentrationKeys.every(key=>typeof draft[key]==="string");
  const rankResult = rankMode && (!!draft.rank_result_rows || draft.rankUseResult === true);
  const rawRankKeys = ["rank_object_field","rank_group_field","rank_measure","rank_value_field","rank_time_field","rank_start","rank_end"];
  const resultRankKeys = ["rank_result_rows","rank_result_object","rank_result_groups","rank_result_value","rank_result_period_key","rank_result_month","rank_result_adjacent","rank_result_growth_threshold"];
  const boundRank = rankResult && typeof draft.source_id === "string" && typeof draft.rank_result_object === "string" &&
    typeof draft.rank_result_value === "string" && typeof draft.rank_result_rows === "string";
  const ranks = movement ? Object.entries(definitions).filter(([key, item]) => key !== id && item.module === "within_group_rank" && (!item.rank_result_rows || !!item.rank_result_month)) : [];
  const chosenRanks = ranks.map(([key]) => key);
  const calc = ["metric_formula","row_formula","case_calculation"].includes(moduleName) ? calculationDefinition(moduleName,draft) : null;
  const initialSummarySources = (seed.inputs ?? {}) as SummarySources;
  const initialSummaryPicks = (seed.pick ?? {}) as SummaryPicks;
  const summarySources = (draft.summaryInputs ?? initialSummarySources) as SummarySources;
  const summaryPicks = (draft.pick ?? {}) as SummaryPicks;
  const summaryRebound = summaryEdit && JSON.stringify(summarySources) !== JSON.stringify(initialSummarySources);
  const summarySourcesReady = !summaryRebound || Object.keys(summarySources).length > 0 &&
    Object.entries(summarySources).every(([alias, metric]) => initialSummarySources[alias] === metric || !!summaryPicks[alias]?.length);
  const inputs: Record<string, string> | undefined = adjacentPeriod ? adjacentInputs(draft) : versionedEvidence ? evidenceInputs(draft) : keyJoin ? joinInputs(draft) : summaryRebound ? summarySources : calc ? calc.inputs : projection && typeof draft.source_id === "string" && draft.source_id ? {source:draft.source_id}
    : boundRank || concentrationReady ? {source: String(draft.source_id)}
    : movement && typeof draft.current_id === "string" && typeof draft.previous_id === "string" && draft.current_id !== draft.previous_id
      && chosenRanks.includes(draft.current_id) && chosenRanks.includes(draft.previous_id)
      ? {current:draft.current_id,previous:draft.previous_id} : undefined;
  const paramsFor = (data: Draft) => summaryEdit && schema
    ? Object.fromEntries(["prompt","pick","narrative_digits"].filter(k => data[k] !== undefined && data[k] !== null)
        .map(k => [k, data[k]]))
    : decomposesPeriod && data.adjacent_periods === true ? adjacentParams(data)
    : keyJoin ? joinParams(data)
    : calc ? calculationDefinition(moduleName,data).params
    : portable ? genericEdit ? savedAggregate(data) : aggregateParams(poolFields, data) : schema ? {
      ...Object.fromEntries(Object.entries(cleanParams(schema, data)).filter(([key]) =>
        !(rankMode && (!!data.rank_result_rows || data.rankUseResult === true) && rawRankKeys.includes(key))
        && !(concentration && (local || data.concentrationUseResult===true || !!data.concentration_category_key) && concentrationLegacy.includes(key)))),
      ...(concentration && data.concentration_category_key ? Object.fromEntries(concentrationKeys
        .filter(key=>data[key]!==undefined).map(key=>[key,data[key]])) : {}),
      ...(rankMode && data.rank_result_rows ? Object.fromEntries(resultRankKeys
        .filter(key => data[key] !== undefined).map(key => [key, data[key]])) : {}),
      ...(versionedEvidence || history ? evidenceParams(data, history) : {}),
      ...(projection && Array.isArray(data.projection_columns) && data.projection_columns.length ? { projection_columns: data.projection_columns } : {}),
      ...(history && !data.history_evidence_source && Object.prototype.hasOwnProperty.call(data, "history_items") ? { history_items: data.history_items } : {}),
      ...(history && typeof data.history_match_mode === "string" ? { history_match_mode: data.history_match_mode } : {}),
      ...(nested ? Object.fromEntries(["sub_agg","sub2_agg"].filter(k => !!data[k]).map(k => [k, data[k]])) : {}),
    } : {};
  const params = paramsFor(draft);
  const delta = genericEdit && !portable ? metricDelta(paramsFor(seed),params) : undefined;
  const calculationChanged = !genericEdit || (portable ? JSON.stringify(savedAggregate(seed)) !== JSON.stringify(params)
    : !!delta && (Object.keys(delta.params).length > 0 || delta.removed.length > 0 ||
      JSON.stringify(inputs ?? existing?.inputs) !== JSON.stringify(existing?.inputs)));
  const missing = schema?.params.filter((param) => requiredParam(param) && !(param.key in params)
    && !(projection && Array.isArray(params.projection_columns) && ["key_column","value_column"].includes(param.key))
    && !adjacentPeriod && !(rankResult && rawRankKeys.includes(param.key)) && !hideConcentration(param.key)) ?? [];
  const paramErrors = schema?.params.filter((param) => paramProblem(param, draft[param.key])) ?? [];
  const advancedError = windowEdit ? undefined : paramErrors.find(param => fieldGroup(param, moduleName) === "advanced")?.key;
  useEffect(() => {
    if (!advancedError) return;
    if (!advancedOpen) {
      setAdvancedOpen(true);
      return;
    }
    document.getElementById(`metric-param-${advancedError}`)?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }, [advancedError, advancedOpen]);
  const revisionReady = moduleName !== "latest_key_rows" || draft.revision_mode === "keep_all" ||
    (Array.isArray(draft.revision_keys) && draft.revision_keys.length > 0 && typeof draft.revision_time === "string");
  const durationIssue = moduleName !== "elapsed_duration_audit" ? "" :
    draft.duration_start_field && draft.duration_start_field === draft.duration_end_field ? "开始和结束时间请选择不同字段" :
      !!params.duration_status_field !== (Array.isArray(params.duration_status_values) && params.duration_status_values.length > 0)
        ? "筛选业务状态时，状态字段和值必须一起填写" :
      !!params.duration_exclude_field !== (Array.isArray(params.duration_exclude_values) && params.duration_exclude_values.length > 0)
        ? "指定剔除规则时，标记字段和值必须一起填写" :
      params.duration_topic_field && !params.duration_region_field ? "倒挂复核请同时选择地区和主题字段" :
      !params.duration_topic_field && (params.duration_exclude_field || params.duration_evidence_field ||
        params.duration_evidence_limit !== undefined) ? "配置倒挂复核时请先选择主题字段" : "";
  const historySource = draft.history_items as HistorySource | null | undefined;
  const historyRows = history ? historySource?.rows : undefined;
  const historyExact = history && draft.history_match_mode === "exact_label";
  const historyIssue = !historyRows?.length && !draft.history_evidence_source ? "" : historyExact ?
    (!params.theme_field || !params.province_field || params.theme_field === params.province_field ?
      "已接入清单：请选择不同的明细主题和地区完整值字段" : "") :
    !params.content_field || !params.province_field ? "已接入清单：请选择明细正文和省区字段" :
      historyRows?.some(row => !!row.theme) && !params.theme_field ? "清单包含主题映射：请选择明细主题字段" :
      historyRows?.some(row => !!row.object) && !params.object_field ? "清单包含对象映射：请选择明细对象字段" : "";
  const nestedIssue = nested ? nestedMetricProblem(draft, seed, !!editId) : "";
  const scoreStarted = moduleName === "column_quality" && ["quality_score_field", "quality_score_topic_field", "quality_score_cutoff"]
    .some(key => draft[key] !== undefined && draft[key] !== null && draft[key] !== "");
  const scoreIssue = scoreStarted && (draft.quality_source === "auxiliary" || !draft.quality_score_field ||
    !draft.quality_score_topic_field || typeof draft.quality_score_cutoff !== "number")
    ? "主题核对仅用于主表；请同时选择评分列、主题列和低评分阈值" : "";
  const windowIssue = windowEdit && ((params.window_anomaly_pct === undefined) !== (params.window_anomaly_delta === undefined))
    ? "异常判据需同时设置环比和变化量下限，或同时清空" : "";
  const canTrial = !!schema && (!versionedEvidence || evidenceReady(draft)) && !durationIssue && !historyIssue && !nestedIssue && !scoreIssue && !windowIssue && summarySourcesReady && revisionReady && !busy && !styleBusy && !missing.length && !paramErrors.length && (!(projection || movement || keyJoin || rankResult || exactConcentration || adjacentPeriod) || !!inputs) && (!calc || !!calc.ok);
  const summaryReady = !summaryEdit || typeof draft.prompt === "string" && !!draft.prompt.trim();
  const canSave = canTrial && summaryReady && !!id && (genericEdit || !idError) && (!editId || !!editingSnapshot) && calculationChanged && (!(keyJoin || adjacentPeriod) || !!trial && !trial.mock && (trial.data as Draft|undefined)?.complete===true);

  const changeParams = (next: Draft) => {
    setDraft(next);
    setTrial(null);
    setError("");
  };

  const chooseModule = (name: string) => {
    const next = usable.find((m) => m.name === name);
    setModuleName(name);
    changeParams(next ? buildDraft(next) : {});
  };

  const changeId = (next: string) => {
    setId(next);
    setError("");
  };

  const runTrial = async (inputsOnly = false) => {
    if (!canTrial) return;
    setBusy(inputsOnly ? "inputs" : "trial");
    setError("");
    setTrial(null);
    try {
      const input = editId && existing ? { ...existing, ...(delta?.params ?? params) } : { ...params };
      if (delta) for (const key of delta.removed) delete input[key];
      if (portable && existing) {
        for (const key of Object.keys(savedAggregate(existing))) if (!(key in params)) delete input[key];
      }
      const proposed = { ...input, id: editId || availableId("_trial", used), module: moduleName, ...(inputs ? {inputs} : {}) };
      const request = inputsOnly ? previewSummaryInputs(profile, proposed) : previewMetric(profile, versionedEvidence ? {...proposed,evidence_model:false} : proposed);
      let result = await request;
      if (summaryEdit && result.requiresLLM) {
        const scope = result.scope;
        const revision = scope?.revision;
        if (typeof revision !== "string" || !revision || scope?.complete === false) throw new Error("试跑范围不完整，请核对当前方案和上游指标");
        const approved = await new Promise<boolean>(resolve => {
          Modal.confirm({title:"确认调用模型试跑章节摘要",width:560,
            content:<LLMPreviewScope scope={scope} reason={result.reason}/>,okText:"确认试跑",cancelText:"取消",
            onOk:()=>{resolve(true);},onCancel:()=>{resolve(false);},afterClose:()=>{resolve(false);}});
        });
        if (!approved) return;
        result = await previewMetric(profile, proposed, true, revision);
      }
      setTrial(result);
    } catch (e) {
      setError(inputsOnly ? `脱敏输入预览失败。${failureHint(e)}` : `试跑失败。${failureHint(e)}`);
    } finally {
      setBusy("");
    }
  };

  const save = async () => {
    if (!canSave) return;
    setBusy("save");
    setError("");
    try {
      const saved = {...(delta?.params ?? params)};
      // The existing scalar transport carries this one validated map as JSON.
      if (summaryEdit && Object.prototype.hasOwnProperty.call(saved,"pick")) saved.pick = JSON.stringify(saved.pick);
      if (history && Object.prototype.hasOwnProperty.call(saved,"history_items")) saved.history_items = JSON.stringify(saved.history_items);
      if (projection && Array.isArray(saved.projection_columns)) saved.projection_columns = JSON.stringify(saved.projection_columns);
      if (nested) for (const key of ["sub_agg","sub2_agg"]) if (saved[key]) saved[key] = JSON.stringify(saved[key]);
      const res = await createMetric(profile, id, moduleName, saved, inputs,
        cleaning ? editingSnapshot : undefined, genericEdit && editingSnapshot ? {expected:editingSnapshot,removed:delta?.removed} : undefined);
      if (!editId) setReserved((ids) => [...ids, res.id]);
      message.success(cleaning ? "清洗规则已保存，请刷新真实取数。" : genericEdit ? "已有指标参数已保存" : `已新增指标 ${res.id}`);
      await onCreated(res.id, res.revision);
    } catch (e) {
      if (e instanceof ApiError && e.status === 409 && humanError(e).includes("指标 id 已存在")) {
        setReserved((ids) => [...ids, id]);
      } else {
        setError(`保存失败。${failureHint(e, true)}`);
      }
    } finally {
      setBusy("");
    }
  };

  const saveDisplay = async () => {
    if (!editId || displayDisabled || styleBusy || busy || !formatDirty || formatProblem) return;
    setError("");
    setStyleBusy(true);
    try {
      const current = await fetchProfile(profile);
      const render = {...(current.parts.render ?? {}) as Record<string,unknown>};
      const policy = render.number_display as DisplayPolicy | undefined;
      const metrics = {...policy?.metrics};
      if (JSON.stringify(metrics[editId]) !== JSON.stringify(baseFormat))
        throw Error("此指标的格式被其他页面修改，请关闭再打开核对");
      if (format) metrics[editId] = format;
      else delete metrics[editId];
      const next = {...policy};
      if (Object.keys(metrics).length) next.metrics = metrics;
      else delete next.metrics;
      if (Object.keys(next).length) render.number_display = next;
      else delete render.number_display;
      await saveProfile(profile, {render}, undefined, current.revision);
      setBaseFormat(format);
      onDisplaySaved?.(Object.keys(next).length ? next : undefined);
      message.success("指标显示格式已应用，未重新取数");
    } catch (e) {
      setError(humanError(e));
    } finally { setStyleBusy(false); }
  };
  const control = (param: Param) => {
    const value = draft[param.key];
    if (param.key==="clean_input") {
      const right=draft.clean_source==="auxiliary";
      const fields=(right?linkedSources?.auxiliary:linkedSources?.primary)?.fields;
      return <Select size="small" aria-label={param.key} style={{width:"100%"}} disabled={!!busy||!fields}
        value={typeof value==="string"?value:undefined}
        options={Object.keys(fields??{}).map(key=>({value:key,label:right?key:poolFields.find(f=>f.name===key)?.alias||key}))}
        onChange={next=>changeParams({...draft,[param.key]:next})}/>;
    }
    if (param.key==="clean_aliases") {
      return <Input.TextArea rows={3} aria-label={param.key} disabled={!!busy} placeholder="东部 => 华东"
        value={typeof value==="string"?value:""} onChange={e=>changeParams({...draft,[param.key]:e.target.value})}/>;
    }
    if (param.key==="distinct_capacity" && draft.distinct_mode!=="estimated") {
      return <span className="metric-note">精确模式不抽样，不使用样本容量。</span>;
    }
    if (param.type === "boolean") {
      return <Switch size="small" disabled={!!busy} aria-label={param.desc || param.key}
        checked={value === true} onChange={checked => changeParams({ ...draft, [param.key]: checked })} />;
    }
    if (param.key === "sub_agg" && param.type === "object") {
      const group = value as { field?: string; size?: number } | undefined;
      const candidates = poolFields.filter(f => !["date", "datetime", "text"].includes(f.type));
      const update = (next?: typeof group) => changeParams({ ...draft, sub_agg: next && { ...next, type: "terms" } });
      return <div>
        <Switch size="small" aria-label="按分类细分" checked={!!group} disabled={!!busy || !candidates.length}
          onChange={on => update(on ? { size: 20 } : undefined)} />
        <span className="metric-note"> {candidates.length ? "在每个时间段内按分类细分" : "字段池中没有可用于分类的字段"}</span>
        {group && <div style={{ display: "flex", gap: 8, marginTop: 8 }}>
          <Select size="small" aria-label="分类字段" style={{ flex: 1, minWidth: 0 }} disabled={!!busy}
            showSearch={{ optionFilterProp: "label" }} value={group.field} placeholder="选择分类字段"
            options={candidates.map(f => ({ value: f.name, label: f.alias ? `${f.alias}（${f.name}）` : f.name }))}
            onChange={field => update({ ...group, field })} />
          <InputNumber size="small" aria-label="分类数量" suffix="项" disabled={!!busy} value={group.size ?? null}
            onChange={size => update({ ...group, size: size ?? undefined })} />
        </div>}
      </div>;
    }
    if (["audit_keys","lookup_left_keys","lookup_right_keys","lookup_columns"].includes(param.key)) {
      const fromRight=param.key==="lookup_right_keys" || param.key==="lookup_columns"
        || param.key==="audit_keys" && draft.audit_source==="auxiliary";
      const source=fromRight?linkedSources?.auxiliary:linkedSources?.primary;
      return <Select mode="multiple" aria-label={param.key} style={{width:"100%"}} disabled={!!busy||!source}
        value={Array.isArray(value)?value as string[]:[]} placeholder="按联合键顺序选择字段"
        options={Object.keys(source?.fields??{}).map(key=>({value:key,label:poolFields.find(f=>!fromRight&&f.name===key)?.alias||key}))}
        onChange={next=>changeParams({...draft,[param.key]:next})}/>;
    }
    if (["review_main_keys","review_dict_keys","review_dict_month_column","review_expected_column"].includes(param.key)) {
      const main = param.key === "review_main_keys";
      const multiple = main || param.key === "review_dict_keys";
      const options = main ? poolFields.filter(f=>["string","keyword","text"].includes(f.type))
        .map(f=>({value:f.name,label:f.alias||f.name}))
        : Object.keys(linkedSources?.auxiliary?.fields ?? {}).map(key=>({value:key,label:key}));
      const selected = multiple ? Array.isArray(value) ? value : [] : typeof value === "string" ? value : undefined;
      return <Select size="small" mode={multiple?"multiple":undefined} aria-label={param.key} value={selected}
        disabled={!!busy || !options.length} allowClear showSearch style={{width:"100%"}}
        options={options} placeholder={options.length ? "按顺序选字段" : "没有可选字段，请先配置数据源"}
        onChange={next=>changeParams({...draft,[param.key]:next})} />;
    }
    if (["lookup_group_column","lookup_filter_column"].includes(param.key)) {
      const cols=Array.isArray(draft.lookup_columns)?draft.lookup_columns as string[]:[];
      return <Select aria-label={param.key} style={{width:"100%"}} allowClear disabled={!!busy}
        value={typeof value==="string"?value:undefined} options={cols.map(key=>({value:key,label:key}))}
        onChange={next=>changeParams({...draft,[param.key]:next})}/>;
    }
    if (param.key === "revision_keys") {
      return <Select mode="multiple" aria-label={param.key} style={{width:"100%"}} disabled={!!busy || draft.revision_mode==="keep_all"}
        value={Array.isArray(value) ? value as string[] : []} placeholder="选择区分业务记录的列"
        options={poolFields.map(f=>({value:f.name,label:f.alias || f.name}))}
        onChange={next=>changeParams({...draft,[param.key]:next})}/>;
    }
    if (param.key === "quality_rules") {
      type Rule={type:"text"|"integer"|"number"; min?:number; max?:number; values?:string[]};
      const rules=(value ?? {}) as Record<string,Rule>;
      const aux=draft.quality_source==="auxiliary";
      const source=aux?linkedSources?.auxiliary:linkedSources?.primary;
      const update=(key:string, rule:Rule)=>changeParams({...draft,quality_rules:{...rules,[key]:rule}});
      return <>
        <Select mode="multiple" aria-label="质量检查列" disabled={!!busy || !source} style={{width:"100%"}}
          value={Object.keys(rules)} options={Object.keys(source?.fields ?? {}).map(key=>({value:key,
            label:aux?key:poolFields.find(f=>f.name===key)?.alias||key}))} placeholder="选择一列或多列"
          onChange={(fields:string[])=>changeParams({...draft,quality_rules:fields.length
            ?Object.fromEntries(fields.map(key=>[key,rules[key] ?? {type:"text"}])):undefined})}/>
        {Object.entries(rules).map(([key,rule])=><div key={key} className="metric-param" style={{marginTop:8}}>
          <span>{key}</span>
          <Select aria-label={key+"格式"} size="small" disabled={!!busy} style={{width:"100%"}} value={rule.type}
            options={[{value:"text",label:"文本"},{value:"integer",label:"整数"},{value:"number",label:"数值"}]}
            onChange={(type:Rule["type"])=>update(key,{type})}/>
          {rule.type!=="text"&&<div style={{display:"flex",gap:8}}>
            <InputNumber aria-label={key+"下界"} placeholder="含下界（可选）" disabled={!!busy} value={rule.min}
              onChange={min=>update(key,{...rule,min:min??undefined})}/>
            <InputNumber aria-label={key+"上界"} placeholder="含上界（可选）" disabled={!!busy} value={rule.max}
              onChange={max=>update(key,{...rule,max:max??undefined})}/>
          </div>}
          <Select mode="tags" aria-label={key+"可选值"} value={rule.values??[]} disabled={!!busy}
            placeholder="可选值（输入后回车，留空不限）" style={{width:"100%"}}
            onChange={(values:string[])=>update(key,{...rule,values:values.length?values:undefined})}/>
        </div>)}
      </>;
    }
    if (isArrayParam(param)) {
      const legacyFallback = legacyTopicFallback(moduleName, param.key);
      return (
        <Input
          size="small"
          disabled={!!busy}
          aria-label={param.key}
          placeholder="用逗号分隔，留空表示不填"
          value={Array.isArray(value) ? value.join(", ") : legacyFallback && typeof value === "string" ? value : ""}
          onChange={(e) => changeParams({ ...draft, [param.key]: legacyFallback
            ? e.target.value.split(",").map(item => item.trim()).filter(Boolean) : e.target.value.split(",") })}
        />
      );
    }
    if (param.type === "enum") {
      const options = extra(param).options;
      return (
        <Select
          size="small"
          disabled={!!busy}
          aria-label={param.key}
          style={{ width: "100%" }}
          allowClear
          value={value as string | undefined}
          placeholder="不填用默认值"
          options={Array.isArray(options)
            ? options.map((option) => ({ value: String(option), label: optionNames[String(option)] ?? String(option) }))
            : []}
          onChange={(next) => changeParams({ ...draft, [param.key]: next,
            ...(param.key==="distinct_mode" && next!=="estimated" ? {distinct_capacity:undefined} : {}) })}
        />
      );
    }
    if ((param.type === "integer" || param.type === "number") && !isFieldParam(param.key)) {
      return (
        <InputNumber
          size="small"
          disabled={!!busy}
          aria-label={param.key}
          style={{ width: "100%" }}
          value={typeof value === "number" ? value : undefined}
          precision={param.type === "integer" ? 0 : undefined}
          onChange={(next) => changeParams({ ...draft, [param.key]: next ?? undefined })}
        />
      );
    }
    if (isFieldParam(param.key) && (poolFields.length || moduleName === "date_histogram_nested")) {
      const candidates = poolFields.filter((field) => {
        if (historyExact && ["theme_field", "province_field"].includes(param.key)) return ["keyword", "string"].includes(field.type);
        if (moduleName === "date_histogram_nested" && param.key === "field") return matchesFieldType(field.type, "datetime");
        if (moduleName === "classification_review" || param.key === "quality_score_topic_field") {
          return ["string","keyword","text"].includes(field.type);
        }
        if (param.key === "quality_score_field") return ["string","keyword","text"].includes(field.type) ||
          matchesFieldType(field.type, "numeric");
        if (nested && param.key === "field") return !["date","datetime","text"].includes(field.type) || field.name === seed.field;
        return acceptsField(param.key, field, extra(param).fieldType);
      });
      return (
        <Select
          size="small"
          disabled={!!busy}
          aria-label={param.key}
          style={{ width: "100%" }}
          allowClear
          showSearch={{ optionFilterProp: "label" }}
          value={typeof value === "string" && value ? value : undefined}
          placeholder={candidates.length ? "从字段池选择" : "字段池里没有匹配的列"}
          options={candidates.map((field) => ({ value: field.name, label: field.alias ? `${field.alias}（${field.name}）` : field.name }))}
          onChange={(next) => changeParams({ ...draft, [param.key]: next })}
        />
      );
    }
    return (
      <Input
        size="small"
        disabled={!!busy}
        aria-label={param.key}
        value={typeof value === "string" ? value : ""}
        placeholder={extra(param).default !== undefined ? `默认 ${String(extra(param).default)}` : ""}
        onChange={(e) => changeParams({ ...draft, [param.key]: e.target.value })}
      />
    );
  };

  return (
    <Modal open title={cleaning?"编辑清洗规则":editId?"编辑已有指标":"新建指标"} width={680} footer={null} onCancel={onClose}
      closable={!busy && !styleBusy} keyboard={!busy && !styleBusy} mask={{ closable: false }}
      styles={{ body: { maxHeight: "72dvh", overflowY: "auto" } }}>
      <div className="metric-form">
          <div>保存到 · {profileLabel}</div>
          {addTarget && <p>添加到 · {addTarget}（指标配置先保存，正文内容进入草稿）</p>}
          <p className="metric-intro">
            指标就是一个分析问题的答案。选一种计算方式（模块），配置好要看的数据字段，系统就能算出结果放到报告里。
          </p>
          {editId && impact && <details open>
            <summary>影响范围：{impact.uses.length} 处正文引用，{impact.downstream.length} 个下游指标</summary>
            {impact.uses.map(use=><Button type="link" size="small" key={use.sectionId+":"+use.index}
              disabled={!!busy || styleBusy || calculationChanged || formatDirty}
              onClick={()=>onLocate?.(use)}>{use.label}</Button>)}
            {impact.downstream.length > 0 && <p>下游指标：{impact.downstream.join("、")}</p>}
            {ledgerRefs?.length ? <p>台账工作表：{ledgerRefs.join("、")}</p> : null}
            <p>复用同一指标的正文与台账会使用新参数，已有归档不变。改了参数后请先保存，再定位引用。</p>
          </details>}
          {editId && onDisplaySaved && <details>
            <summary>指标默认数字格式</summary>
            <NumberDisplayFields title="指标默认" value={format} onChange={setFormat} disabled={!!busy || styleBusy || displayDisabled}/>
            <Button size="small" loading={styleBusy} disabled={!formatDirty || !!formatProblem || !!busy || displayDisabled}
              onClick={() => void saveDisplay()}>保存指标显示格式</Button>
            {displayDisabled && <p>先保存正文草稿，避免覆盖其他设置。</p>}
          </details>}
          <label htmlFor="metric-module">
            模块
            <HintIcon
              text="选一种计算方法的模板。比如「按字段分组统计」或「按时间画趋势线」。同一个模块换不同参数，就是不同的指标。"
            />
          </label>
          <Select
            id="metric-module" aria-readonly={!!editId}
            disabled={!!busy || !!editId || !!addTarget}
            size="small"
            style={{ width: "100%" }}
            showSearch={{ optionFilterProp: "label" }}
            value={moduleName || undefined}
            placeholder="选择模块"
            options={[...usable, ...modules.filter(m => !creatableMetric(m) || sourceRestriction(m, local))].map(m => {
              const restriction = sourceRestriction(m, local);
              const disabled = !!restriction || (!creatableMetric(m) && !(savedFields && m.name === moduleName));
              const name = aliasOf(m.name) ? `${aliasOf(m.name)} · ${m.name}` : m.name;
              return { value: m.name, disabled, label: disabled ? `${name} · 暂不支持（${restriction || moduleRestriction(m)}）` : name };
            })}
            onChange={(name)=>{if(!editId)chooseModule(name)}}
          />
          <p className="metric-note">
            {usable.length} 种算法可以直接在这里配置
            {local ? " · 当前使用本地文件，依赖 Elasticsearch 的模块不可用" : skipped > 0 && (
              <HintIcon
                text={`另有 ${skipped} 种算法暂时不能在这里用表单配置，可以在「模块库」里引用到对话，了解配置方式。`}
              />
            )}
          </p>
          {moduleName === "elapsed_duration_audit" && schema && <p className="metric-note">
            同一批明细直接用起止时间重算，不会改写已保存的时长或及时标记。等于阈值不算超时，无效记录与未超时分开显示。 选择地区和主题后，可查看时间倒挂及指定标记剔除前后的同口径复算。
          </p>}
          {durationIssue && <p role="alert" className="metric-error">{durationIssue}</p>}
          {moduleName === "duplicate_groups" && schema && <p className="metric-note">
            不改参数沿用原口径。按地区与主题汇总支持旧 ES；本地另可开启版本内定位。请选择独立的地区、网格、脱敏主题与正文列；候选不计入精确重复，不使用模型。逐月可选择月份字段，也可按创建时间归月。
          </p>}
          {windowEdit && <p className="metric-note">仅调整判据和展示条数。已绑定上期 {String(pairedInputs?.before)}、本期 {String(pairedInputs?.after)}，不改取数口径。</p>}
          {windowIssue && <p role="alert" className="metric-error">{windowIssue}</p>}
          {versionedEvidence && <EvidenceBinding profile={profile} draft={draft} defs={definitions} id={id} busy={!!busy} change={changeParams}/>}
          {history && schema && !draft.source_path && <EvidenceBinding profile={profile} draft={draft} defs={definitions} id={id} busy={!!busy} change={changeParams} history/>}
          {history && schema && !draft.history_evidence_source && <HistoryListFields source={historySource} legacy={!!draft.source_path}
            exact={historyExact} onExact={value => changeParams({...draft, history_match_mode: value ? "exact_label" : "same_scope_channels"})}
            disabled={!!busy} onChange={next => changeParams({...draft, history_items: next})} />}
          {historyIssue && <p role="alert" className="metric-error">{historyIssue}</p>}
          {nested && schema && <NestedMetricFields draft={draft} seed={seed} fields={poolFields}
            disabled={!!busy} local={local} change={changeParams} />}
          {nestedIssue && <p role="alert" className="metric-error">{nestedIssue}</p>}
          {!advancedOpen && !genericEdit && omittedParams.filter(p => p.formOmitChangesShape === true).map(p => (
            <p className="metric-note" key={p.key}>{String(p.formOmit)}</p>
          ))}
          {decomposesPeriod && !editId && <label>连续相邻自然月
            <Switch aria-label="连续相邻自然月" checked={adjacentPeriod} disabled={!!busy}
              onChange={v=>changeParams({adjacent_periods:v})}/>
          </label>}
          {adjacentPeriod && <AdjacentPeriodFields draft={draft} definitions={definitions} owner={id} busy={!!busy} change={changeParams}/>}
          {rankMode && !editId && <label>排名来源
            <select aria-label="排名来源" disabled={!!busy} value={rankResult ? "result" : "raw"}
              onChange={event => changeParams({...draft, rankUseResult: event.target.value === "result",
                source_id: undefined, rank_result_rows: undefined, rank_result_object: undefined,
                rank_result_groups: undefined, rank_result_value: undefined,
                rank_result_period_key: undefined, rank_result_month: undefined, rank_result_adjacent: undefined, rank_result_growth_threshold: undefined})}>
              <option value="raw">当前方案数据</option><option value="result">已保存的公开结果</option>
            </select>
          </label>}
          {rankResult && <ResultRankFields profile={profile} local={local} defs={definitions} modules={modules}
            owner={id} draft={draft} busy={!!busy} onChange={changeParams} />}
          {concentration && !local && !editId && <label>集中度来源<select aria-label="集中度来源"
            value={exactConcentration?"exact":"legacy"} disabled={!!busy}
            onChange={e=>changeParams({...draft,concentrationUseResult:e.target.value==="exact",source_id:undefined,
                                     concentration_category_key:undefined,concentration_region_key:undefined,concentration_count_key:undefined})}>
            <option value="legacy">旧 ES 取数</option><option value="exact">已保存的完整类别地区计数</option></select></label>}
          {exactConcentration && <ConcentrationSource profile={profile} local={local} defs={definitions} modules={modules}
            owner={id} draft={draft} busy={!!busy} onChange={changeParams} />}
          {movement && <fieldset className="measure-options">
            <legend>绑定两期已保存的组内排名</legend>
            {(["current_id", "previous_id"] as const).map(key => <label key={key}>
              <span>{key === "current_id" ? "本期排名" : "上期排名"}</span>
              <Select size="small" aria-label={key} value={draft[key] as string | undefined} allowClear showSearch style={{width:"100%"}} disabled={!!busy}
                options={ranks.filter(([mid]) => mid !== draft[key === "current_id" ? "previous_id" : "current_id"])
                  .map(([mid]) => ({ value: mid, label: mid }))}
                onChange={value => changeParams({...draft,[key]:value})} />
            </label>)}
            {!ranks.length && <p className="metric-note">先分别保存两期的「按组排名」指标。</p>}
          </fieldset>}
          {moduleName === "column_quality" && <p className="metric-note">
            可选按主题核对低评分：只给评分列设一条数值规则和上下界，再选评分、主题及阈值。
            严格低于阈值才计入；未填和无效分数不进入分母。
          </p>}
          {scoreIssue && <p role="alert" className="metric-error">{scoreIssue}</p>}
          {moduleName === "classification_review" && <p className="metric-note">
            仅对照同一账期和明确规则键下的分类差异，不自动判错、不改主表，也不读取正文。
            字典从「数据源与辅助字典」导入{linkedSources?.auxiliary?.version ? `，当前 v${linkedSources.auxiliary.version}` : ""}。
          </p>}
          {linkedError && ["source_key_audit","lookup_reconcile","column_quality","source_cleaning","classification_review"].includes(moduleName) &&
            <p role="alert" className="metric-error">{linkedError}</p>}
          {summaryEdit && schema ? <fieldset className="measure-options">
            <legend>章节摘要</legend>
            <label>提示词
              <Input.TextArea aria-label="章节摘要提示词" rows={5} maxLength={20000} disabled={!!busy}
                value={typeof draft.prompt === "string" ? draft.prompt : ""}
                onChange={e=>changeParams({...draft,prompt:e.target.value})}/>
            </label>
            <p className="metric-note">用系统提供的实际统计账期，不要在提示词里写死月份。模型只在获准试跑或正式生成时调用。</p>
            <label>摘要小数位
              <InputNumber aria-label="摘要小数位" min={0} max={6} precision={0} size="small" disabled={!!busy}
                placeholder="默认" value={typeof draft.narrative_digits==="number"?draft.narrative_digits:null}
                onChange={value=>changeParams({...draft,narrative_digits:value??undefined})}/>
            </label>
            <p className="metric-note">用于百分比、小时和万单位，整数和年月不变。</p>
            <ChapterSummaryInputs definitions={definitions} modules={modules} owner={id} local={local}
              locked={!!busy} sources={summarySources} picks={summaryPicks} initialSources={initialSummarySources}
              initialPicks={initialSummaryPicks} onChange={(nextSources, nextPicks) =>
                changeParams({...draft,summaryInputs:nextSources,pick:nextPicks})}/>
            {!summarySourcesReady && !Object.keys(summarySources).length &&
              <p className="metric-note">章节摘要至少需要一个上游指标。</p>}
          </fieldset> : calc ? <CalculationFields mode={moduleName} draft={draft} change={changeParams} defs={definitions}
            modules={modules} fields={poolFields} owner={id} busy={!!busy} local={local} profile={profile} editing={!!editId} /> : projection ? <ProjectionFields profile={profile} local={local} defs={definitions} modules={modules}
            ownerId={id} saved={draft} busy={!!busy} onChange={next=>changeParams(next)} /> : keyJoin ? <ResultKeyJoinFields profile={profile} local={local} defs={definitions} modules={modules}
            ownerId={id} saved={draft} busy={!!busy} onChange={changeParams}/> : portable ? (
            genericEdit ? <SavedAggregateFields fields={poolFields} value={draft} onChange={changeParams} disabled={!!busy || styleBusy}/>
                : <AggregateFields fields={poolFields} draft={draft} change={changeParams} disabled={!!busy} />
          ) : !adjacentPeriod && schema?.params.length ? (() => {
            const renderOne = (param: Param) => {
              if (rankResult && rawRankKeys.includes(param.key) || hideConcentration(param.key)) return null;
              if (moduleName === "duplicate_groups" && param.key === "duplicate_month_field" && draft.duplicate_window !== "per_month") return null;
              if (historyExact && ["content_field", "object_field"].includes(param.key)) return null;
              const problem = paramProblem(param, draft[param.key]);
              return (
                <div className="metric-param" key={param.key} data-param={param.key}>
                  <label htmlFor={`metric-param-${param.key}`}>
                    {param.desc || param.key}
                    {fieldGroup(param, moduleName) === "required" ? <span className="metric-required">必填</span> : null}
                  </label>
                  {control(param)}
                  {problem ? <p className="metric-error" role="alert">{problem}</p> : null}
                </div>
              );
            };
            return (
              <>
                {requiredParams.map(renderOne)}
                {commonParams.map(renderOne)}
                {(advancedParams.length > 0 || omittedParams.length > 0) && (
                  <div className={"metric-advanced" + (advancedOpen ? " is-open" : "")}>
                    <button
                      type="button"
                      className="metric-advanced-toggle"
                      id="metric-advanced-toggle"
                      aria-expanded={advancedOpen}
                      aria-controls="metric-advanced"
                      onClick={() => setAdvancedOpen((v) => !v)}
                    >
                      <span className="metric-advanced-caret" aria-hidden="true">{advancedOpen ? "▾" : "▸"}</span>
                      {omittedParams.length ? "高级" : "过滤与阈值"}
                      <span className="metric-advanced-meta">
                        {omittedParams.length ? "可留空" : "选填"} · {advancedParams.length + omittedParams.length} 项
                        {advancedError ? " · 有错误" : ""}
                      </span>
                    </button>
                    {advancedOpen && (
                      <div id="metric-advanced" className="metric-advanced-body">
                        {advancedParams.map(renderOne)}
                        {omittedParams.map(p => (
                          <div className="metric-param" key={p.key} data-omitted={p.key}>
                            <strong>{p.desc || p.key}</strong>
                            <p className="metric-note">{String(p.formOmit)}</p>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                )}
              </>
            );
          })() : null}
          {missing.length > 0 && portable && <p className="metric-note">请补全统计字段或筛选值。</p>}
          {missing.length > 0 && !portable && !projection && !keyJoin && (
            <p className="metric-note">请先填写必填参数：{missing.map((param) => param.desc || param.key).join("、")}</p>
          )}
          <label htmlFor="metric-id">
            指标 ID
            <span className="metric-required">保存时必填</span>
            <HintIcon
              text="给这个指标起个内部名字，只用来在系统里区分它，不用写成中文。试跑可以留空，留空直接点「自动生成」就行。"
            />
          </label>
          <div className="metric-id-row">
            <Input
              id="metric-id" readOnly={!!editId}
              size="small"
              disabled={!!busy}
              value={id}
              status={idError ? "error" : undefined}
              aria-invalid={!!idError}
              aria-describedby="metric-id-hint"
              placeholder="例如 lib_by_reader"
              onChange={(e) => changeId(e.target.value)}
            />
            <Button size="small" disabled={!!busy || !!editId} onClick={() => changeId(availableId(moduleName, used))}>
              自动生成
            </Button>
          </div>
          <p id="metric-id-hint" className={idError ? "metric-error" : "metric-note"} aria-live="polite">
            {(genericEdit ? "" : idError) || (id ? "仅在保存时写入当前方案。" : "试跑可留空，保存前请填写或自动生成。")}
          </p>
          {trial && <ResultView result={trial} />}
          {error && <p role="alert" className="metric-error">{error}</p>}
          <div className="metric-actions">
            {summaryEdit && schema && <Button size="small" loading={busy === "inputs"} disabled={!canTrial}
              onClick={() => void runTrial(true)}>预览脱敏输入</Button>}
            <Tooltip title="先算一遍看看结果对不对，不会保存。">
              <span>
                <Button size="small" block loading={busy === "trial"} disabled={!canTrial} onClick={() => void runTrial()}>
                  试跑
                </Button>
              </span>
            </Tooltip>
            <Tooltip title={!id || idError ? "保存前请先填写指标 ID，或点上面的「自动生成」。" : "保存后可以放到报告的图表或表格里。"}>
              <span>
                <Button size="small" block type="primary" loading={busy === "save"} disabled={!canSave} onClick={save}>
                  {cleaning ? "保存清洗规则" : addTarget ? "保存指标并添加" : "保存指标"}
                </Button>
              </span>
            </Tooltip>
          </div>
      </div>
    </Modal>
  );
}
