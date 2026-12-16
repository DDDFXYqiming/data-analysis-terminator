
import type { ModuleSchema } from "./types";

/** 能绑定的展示形式。一个模块可以同时适合多种（分布类既可画表也可画柱）。 */
export type DisplayForm = "scalar" | "table" | "chart" | "text";

export const DISPLAY_LABELS: Record<DisplayForm, string> = {
  scalar: "数值",
  table: "清单/表格",
  chart: "图表",
  text: "文字总结",
};

export const DISPLAY_ORDER: DisplayForm[] = ["scalar", "table", "chart", "text"];

/** 分析用途。顺序即默认分组顺序。 */
export type Purpose = "trend" | "distribution" | "cross" | "anomaly" | "narrative" | "other";

export const PURPOSE_LABELS: Record<Purpose, string> = {
  trend: "趋势与对比",
  distribution: "总量与分布",
  cross: "交叉与嵌套",
  anomaly: "异常与重复识别",
  narrative: "内容归纳与建议",
  other: "其他",
};

export const PURPOSE_ORDER: Purpose[] = [
  "trend",
  "distribution",
  "cross",
  "anomaly",
  "narrative",
  "other",
];

/** 一句人话说明「这组能干什么」，避免只给一个分类名词 */
export const PURPOSE_HINTS: Record<Purpose, string> = {
  trend: "按月/区间看变化，或两个时段对比",
  distribution: "数总量、看各类占比、找排行",
  cross: "两个维度叠在一起看，或从一个桶里取明细",
  anomaly: "找异常、重复、占比失衡、超时集中",
  narrative: "从已有分析提取重点、撰写摘要和建议",
  other: "其他统计与检查工具",
};

/**
 * 序列类键名：这些字段一出现，就说明模块能画趋势或柱状。
 *
 * 键名必须与后端 `_OUTPUT_FIELDS` 的声明一致 —— 那份表现在有测试
 * （`tests/test_module_output_fields.py`）用 AST 从源码取键来卡，
 * 两边对不上会立刻发现。原本这里多了一个 `high_share_items`，
 * 源码里并不存在（`terms_distribution` 返回的是数值 `high_share`）。
 */
const SERIES_KEYS = new Set([
  "points",
  "buckets",
  "rows",
  "items",
  "events",
  "issues",
  "ranked",
  "composition",
  "mapping",
  "anomalies",
  "high_share_items",
  "top_events",
  "top_labels",
  "per_problem",
  "by_problem",
]);

/** 标量类键名：单个数字，适合「数值」展示 */
const SCALAR_KEYS = new Set([
  "total",
  "doc_count",
  "value",
  "share_pct",
  "period_min",
  "period_max",
  "province_count",
  "avg_rate",
  "daily_total",
  "previous_total",
  "daily_growth_pct",
  "stats",
  "percentiles",
  "over_24h",
  "over_48h",
  "percentile",
  "score",
  "rate",
  "count",
]);

/** 文本类键名：需要模型或直接产出一段话 */
const TEXT_KEYS = new Set([
  "text",
  "summary",
  "checklist",
  "suggestions",
  "llm_analysis",
  "llm_status",
  "reference_analysis",
  "overall_text",
  "narrative",
  "comment",
  "assessment",
  "meanings",
  "topics",
  "root_causes",
]);

/**
 * 文本字段的命名规律：`*_text`（`hotspot_text` / `region_text` /
 * `data_source_text`）和 `by_problem`（治理建议逐问题给结论）。
 *
 * 单独留一条正则，是因为这类字段每个模块名字都不一样，
 * 列进集合里会漏；而规律本身是稳定的（代码里都是给报告正文用的句子）。
 */
function isTextField(field: string) {
  return TEXT_KEYS.has(field) || field.endsWith("_text") || field === "by_problem";
}

export type ModuleInfo = {
  schema: ModuleSchema;
  purpose: Purpose;
  forms: DisplayForm[];
  /** 输出随参数命名，形状不唯一 —— 展示形式标「随参数变化」 */
  dynamic: boolean;
  /** 没声明输出字段 */
  undeclared: boolean;
  needsUpstream: string[];
};

/**
 * 从真实输出字段推展示形式。
 *
 * `dynamic` 不猜：键名来自参数，静态给任何结论都会错。
 * `undeclared`（清单里没登记）也不猜 —— 显示「未声明」，
 * 而不是当作「没有输出」，更不是按模块名联想。
 */
export function inferForms(schema: ModuleSchema): DisplayForm[] {
  const shape = schema.output_shape;
  if (shape === "dynamic") return [];
  const fields = schema.output_fields ?? [];
  if (!fields.length) return [];

  const forms = new Set<DisplayForm>();
  for (const field of fields) {
    if (SERIES_KEYS.has(field)) {
      forms.add("table");
      forms.add("chart");
    }
    if (SCALAR_KEYS.has(field)) forms.add("scalar");
    if (isTextField(field)) forms.add("text");
  }
  // 有 items/points 这类数组但没有任何标量时，表格仍然成立（逐行看值）
  if (!forms.size && fields.length) forms.add("table");
  return DISPLAY_ORDER.filter((f) => forms.has(f));
}

/**
 * 用途归类。
 *
 * 判定顺序是有意的：**先看「这个模块要不要别人喂结果」，再看输出形状**。
 *
 * 因为 `topic_assessment` 这类模块的输出是逐问题的结论表
 * （`by_problem`），形状上像表格，但它存在的意义是「拿 facts 生成治理建议」——
 * 归进内容归纳才对得上使用者「我想找能写结论的模块」的诉求。
 *
 * 每个分支都能指着一条事实说清：需要模型 / 有上游 / 输出里有时间序列 /
 * 输出里有嵌套映射 / 输出里有计数。没有「名字像」这种判据。
 */
export function inferPurpose(schema: ModuleSchema, forms: DisplayForm[]): Purpose {
  const name = schema.name;
  const fields = schema.output_fields ?? [];
  const upstream = schema.upstream_inputs ?? [];
  if (["cohort_retention", "period_decomposition", "subcategory_series", "region_month"].includes(name)) return "trend";
  if (["direct_standardization", "pairwise_correlation", "multidimensional_breakdown"].includes(name)) return "cross";

  // 依赖别的指标产出（facts / assessment）→ 归纳类：它的活是把上游结果写成结论
  if (upstream.length > 0) return "narrative";

  // 需要模型产出文字 → 内容归纳
  if (schema.requires_llm && (forms.includes("text") || /facts|summary|root_causes/.test(name))) {
    return "narrative";
  }

  // 产出整段正文（overall_text / hotspot_text / region_text）但本身不调模型
  if (forms.includes("text") && !forms.includes("chart") && name !== "sample_records") {
    return "narrative";
  }

  // 趋势：时间序列输出
  if (fields.includes("points") || /histogram|trend|monthly_comparison|date_range/.test(name)) {
    return "trend";
  }

  // 交叉：嵌套/映射，或「按两个维度摆开」
  if (fields.includes("mapping") || /nested|cross|top_hits_by_term|matrix/.test(name)) {
    return "cross";
  }

  // 对比类：历史对历史、这个月对上个月 —— 输出是两组行
  if (/history_compare|comparison/.test(name)) return "trend";

  // 异常 / 重复：名字与输出都围绕「找问题」
  if (
    /anomal|duplicate|low_volume|over24|warning|quality|gap|board|issue/.test(name) ||
    (forms.length === 0 && /anomal|duplicate|warning/.test(name))
  ) {
    return "anomaly";
  }

  // 分布/总量
  if (
    fields.includes("items") ||
    fields.includes("total") ||
    fields.includes("rows") ||
    /distribution|count_total|stats_range|percentiles|filter_count|filters|emotion_dist|scale|catalog|records/.test(name)
  ) {
    return "distribution";
  }

  return "other";
}

export function buildInfo(schema: ModuleSchema): ModuleInfo {
  const dynamic = schema.output_shape === "dynamic";
  const undeclared = schema.output_shape === "undeclared";
  const forms = inferForms(schema);
  return {
    schema,
    purpose: inferPurpose(schema, forms),
    forms,
    dynamic,
    undeclared,
    needsUpstream: schema.upstream_inputs ?? [],
  };
}

/**
 * 一份 profile 里，模块依赖的「实际引用」。
 *
 * 后端的 `upstream_inputs` 说的是模块模板要什么；这里算的是**这份档案**
 * 真的把哪个指标接到了哪个上游键上（`inputs: {facts: lib_theme_facts}`）。
 * 两者要分开显示：模板要 facts，但当前档案可能一个都没接 —— 那就缺输入。
 */
export function actualInputs(definitions: Record<string, Record<string, unknown>>) {
  type Instance = { id: string; dependsOn: { slot: string; metric: string }[] };
  const byModule = new Map<string, Instance[]>();
  for (const [id, def] of Object.entries(definitions)) {
    if (!def || typeof def !== "object") continue;
    const moduleName = typeof def.module === "string" ? def.module : "";
    if (!moduleName) continue;
    const inputs = def.inputs;
    const dependsOn: { slot: string; metric: string }[] = [];
    if (inputs && typeof inputs === "object") {
      for (const [slot, metric] of Object.entries(inputs as Record<string, unknown>)) {
        if (typeof metric === "string" && metric.trim()) dependsOn.push({ slot, metric });
      }
    }
    const instances = byModule.get(moduleName) ?? [];
    instances.push({ id, dependsOn });
    byModule.set(moduleName, instances);
  }
  return byModule;
}

/** 谁在用某个指标（反查下游），用于卡片上的「下游谁在用」 */
export function downstreamOf(metricId: string, definitions: Record<string, Record<string, unknown>>) {
  const out: string[] = [];
  for (const [id, def] of Object.entries(definitions)) {
    const inputs = def?.inputs;
    if (!inputs || typeof inputs !== "object") continue;
    if (Object.values(inputs as Record<string, unknown>).includes(metricId)) out.push(id);
  }
  return out;
}

/**
 * 用途的补充说明。后端只有技术名与参数，没有中文用途名 ——
 * 一份人工维护的中文名表放在这里，未收录的回退到技术名（而不是编一个）。
 */
export const PURPOSE_ALIASES: Record<string, string> = {
  cohort_retention: "分群留存分析",
  direct_standardization: "按统一权重比较各组",
  category_anomaly_series: "分类异常变化趋势",
  chapter_summary: "章节摘要",
  category_concentration: "集中度分析",
  directional_contribution: "两期增减贡献",
  cumulative_contribution: "累计覆盖贡献",
  rank_correlation: "Spearman 秩相关",
  within_group_rank: "按组排名",
  pivot_matrix: "行列透视与汇总",
  source_cleaning: "生成可核对的清洗列",
  explicit_distinct: "字段去重（精确或估算）",
  latest_key_rows: "按业务键保留最新或最早",
  column_quality: "按字段检查数据质量",
  source_key_audit: "检查候选主键",
  lookup_reconcile: "关联辅助字典与对账",
  scope_share: "按范围计算占比",
  metric_formula: "已保存指标四则公式",
  row_formula: "逐行派生数值",
  case_calculation: "条件分支与新分类",
  object_conversion: "对象交集与转化率",
  rank_movement: "两期名次变化",
  calendar_series: "连续周期",
  calendar_comparison: "周期环比同比",
  calendar_accumulation: "逐期累计",
  calendar_rolling: "滑动窗口",
  result_projection: "组合分析 · 结果投影",
  monthly_target_comparison: "按店按月对照目标",
  multidimensional_breakdown: "四维交叉统计",
  group_share: "分组占比",
  topic_hotspots: "全国及分地区热点",
  subcategory_objects: "二级分类涉及的对象",
  subcategory_regions: "二级分类的地区分布",
  subcategory_series: "二级分类环比变化",
  subcategory_topics: "二级分类的主要主题",
  filtered_share: "符合条件的记录占比",
  action_plan: "按配置生成计划表",
  region_flags: "地区指标核查",
  region_month: "分地区月度统计",
  terminology_check: "报告用词核查",
  ordered_funnel: "按步骤分析转化漏斗",
  pairwise_correlation: "两项数值的相关性",
  period_decomposition: "分组拆解两期增减",
  target_attainment: "目标达成情况",
  entry_channel_funnel: "按首入口渠道对照漏斗",
  event_retention: "注册事件 · 短周期留存",
  aggregate: "通用聚合",
  count_total: "总量计数",
  terms_distribution: "按字段分组统计",
  terms_nested: "嵌套字段分组",
  classified_distribution: "分类分布",
  filter_count: "条件过滤计数",
  filters: "多条件分段计数",
  stats_range: "数值区间统计",
  date_histogram: "按时间间隔统计",
  date_histogram_nested: "嵌套时间统计",
  date_range: "数据时间范围",
  monthly_comparison: "月度对比",
  nested_terms: "两层嵌套分桶",
  nested_top_hits: "嵌套分组取明细",
  top_hits_by_term: "每组取前几条明细",
  emotion_dist: "情感分布",
  duration_percentiles: "时长分位数",
  anomaly_province: "区域异常率",
  sliding_window_warning: "滑动窗口预警",
  daily_anomaly_warning: "按日异常预警",
  daily_top_problems: "每日高频问题",
  daily_two_chapter_summary: "两段式日报摘要",
  configurable_daily_overall: "可配置日报总览",
  configurable_ranked_group: "可配置排行分组",
  summary_overall_analysis: "总体分析摘要",
  root_causes: "原因归纳",
  checklist: "核对清单",
  suggestions: "行动建议",
  duplicate_groups: "重复记录识别",
  period_summary: "总体摘要",
  topic_facts: "主题事实提取",
  topic_assessment: "主题治理建议",
  top_topics: "热点主题组合",
  topic_coverage: "主题覆盖度",
  issue_summary: "问题清单",
  trend_stats: "趋势统计",
  entity_scale: "规模统计",
  region_catalog: "区域目录",
  classification_matrix: "矩阵交叉",
  multi_level_anomaly: "异常看板",
  sample_records: "明细记录",
  period_quality: "周期质量",
  group_quality: "交叉质量",
  history_compare: "历史对比",
  low_volume_catalog: "低量清单",
  time_slot_distribution: "超时分布",
};

export function aliasOf(name: string) {
  return PURPOSE_ALIASES[name] || "";
}

/**
 * 中文用途搜索词：把「按月趋势」这类说法映射到模块。
 * 只收录**能由输出形状证实**的说法，不为了好搜而编。
 */
export const SEARCH_SYNONYMS: { match: RegExp; names: string[] }[] = [
  { match: /按月|月度|趋势|时间序列|走势/, names: ["date_histogram", "date_histogram_nested", "monthly_comparison", "trend_stats"] },
  { match: /分布|占比|分组|排行|排名/, names: ["terms_distribution", "classified_distribution", "emotion_dist", "terms_nested"] },
  { match: /交叉|嵌套|两层|矩阵/, names: ["nested_terms", "classification_matrix", "nested_top_hits"] },
  { match: /异常|预警|重复|超时|失衡/, names: ["duplicate_groups", "multi_level_anomaly", "daily_anomaly_warning", "sliding_window_warning", "time_slot_distribution", "anomaly_province"] },
  { match: /总量|总数|多少|计数/, names: ["count_total", "filter_count"] },
  { match: /明细|清单|列表|取前/, names: ["top_hits_by_term", "nested_top_hits", "sample_records", "low_volume_catalog"] },
  { match: /总结|摘要|结论|建议|归纳/, names: ["period_summary", "summary_overall_analysis", "root_causes", "suggestions", "checklist", "topic_assessment"] },
  { match: /分位|时长|耗时/, names: ["duration_percentiles", "time_slot_distribution"] },
];

export const AI_USAGE = "需要 AI 模型，运行会花时间和额度";

function hasCategoryControl(schema: ModuleSchema, param: ModuleSchema["params"][number]) {
  return schema.name === "date_histogram_nested" && param.key === "sub_agg" && param.type === "object";
}

export function omittedFormParams(schema: ModuleSchema) {
  return schema.params.filter(p => !hasCategoryControl(schema, p) && !requiredParam(p) && typeof p.formOmit === "string" && p.formOmit.trim());
}

export function formModule(schema: ModuleSchema) {
  const omitted = new Set(omittedFormParams(schema).map(p => p.key));
  const params = schema.params.filter(p => !omitted.has(p.key)).map(p => {
    const options = Array.isArray(p.formOptions) && p.formOptions.every(x => typeof x === "string")
      ? p.formOptions : null;
    return options && options.length && p.type === "enum" ? { ...p, options } : p;
  });
  return { ...schema, params };
}

export function sourceRestriction(schema: ModuleSchema, local: boolean) {
  if (!local && ["source_key_audit","lookup_reconcile","latest_key_rows","column_quality","explicit_distinct","source_cleaning"].includes(schema.name)) return "只支持本地 DuckDB 数据源";
  if (!local || schema.execution === "portable" || ["result_projection", "rank_movement", "metric_formula", "source_key_audit", "lookup_reconcile", "latest_key_rows", "column_quality", "explicit_distinct", "source_cleaning"].includes(schema.name)) return "";
  return schema.execution === "derived" ? "本地文件需先绑定完整的上游结果" : "需要 Elasticsearch，当前方案使用本地文件";
}

export function usableModule(schema: ModuleSchema) {
  if (["aggregate", "result_projection", "rank_movement", "metric_formula", "row_formula", "case_calculation", "column_quality"].includes(schema.name)) return true;
  return !schema.requires_llm && !schema.upstream_inputs.length && formModule(schema).params.every(p =>
    ["string", "integer", "number", "enum", "boolean"].includes(p.type) || hasCategoryControl(schema, p) ||
    (p.type === "array" && p.itemType === "string")
  );
}

export function moduleRestriction(schema: ModuleSchema) {
  if (schema.requires_llm) return AI_USAGE;
  if (schema.upstream_inputs.length) return "需要先有上游指标结果";
  return "需要配置复杂参数，可用对话配置";
}

export function moduleEntryNotes(schema: ModuleSchema) {
  const notes: string[] = [];
  if (schema.requires_llm) notes.push("由模型生成，每次运行会计入时间和额度");
  if (schema.upstream_inputs.length) {
    notes.push(`需要先有 ${schema.upstream_inputs.join("、")} 的结果作为输入`);
  }
  if (usableModule(schema)) {
    const omitted = omittedFormParams(schema);
    if (omitted.length) notes.push("高级项可留空");
    for (const p of omitted) if (p.formOmitChangesShape === true) notes.push(String(p.formOmit));
  } else if (!schema.requires_llm && !schema.upstream_inputs.length) {
    notes.push(moduleRestriction(schema));
  }
  return notes;
}

export function moduleStarter(label: string) {
  return `请帮我配置「${label}」模块：`;
}

export function requiredParam(p: ModuleSchema["params"][number]) {
  return p.key === "field" || p.required;
}
