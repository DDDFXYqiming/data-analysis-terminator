import type { Block, BlockData } from "../types";
import { chartFields, chartRowOptions, chartRows, chartRowsKey } from "../chartData";

function rowKey(data: BlockData) {
  const options = chartRowOptions(data);
  return ["items", "points", "rows", "buckets"].find((key) => options.includes(key))
    ?? options[0] ?? chartRowsKey(data, undefined);
}

export const blockNames: Record<string, string> = {
  kpi: "对照指标卡", fields: "字段", table: "表格", chart: "图表", catalog: "目录", ranked: "排名",
  summary: "摘要", template: "模板", text: "文字", pairs: "对照", pairs_long: "对照",
  scope: "口径说明", matrix: "二维表", filters: "筛选统计", count: "计数", enum: "枚举",
  stats: "统计", findings: "核心发现", row: "并排组", evidence_paragraphs: "逐项说明",
};

export const descriptions: Record<string, string> = {
  anomaly_province: "按地区识别异常波动",
  action_plan: "按配置把上游结果拼成计划表",
  category_anomaly_series: "按分类列出异常变化趋势",
  category_concentration: "计算各类在各地区的集中度",
  directional_contribution: "按两期分组汇总，区分正增、降幅与其余组",
  cumulative_contribution: "按完整非负贡献降序累计，查找首次覆盖目标的类别",
  rank_correlation: "同一行配对，使用平均秩衡量单调关系",
  within_group_rank: "按组对比完整榜单，前 N 可含并列或严格限行",
  pivot_matrix: "互换行列，展示多个度量，用原始粒度重算小计与总计",
  source_cleaning: "保留原列，按顺序去空白、映射别名、替代缺失并核对变化",
  explicit_distinct: "显式选择单字段精确去重或有样本预算的估算",
  latest_key_rows: "按业务键、时间与第二排序值保留记录，核对剔除前后的行数和金额",
  column_quality: "逐列区分未填、格式错误、业务越界及证据不足，汇总去重问题行",
  source_key_audit: "核对当前主表或辅助字典的候选单键、联合键和受影响行数",
  lookup_reconcile: "以版本固定的辅助字典补齐主表字段，核对未匹配和空键",
  scope_share: "区分方案全体、父组、业务筛选范围，前 N 不改变分母",
  metric_formula: "绑定已保存的数值指标，支持括号与四则计算",
  row_formula: "先在原记录上算出新列，再分组求和；空值保留",
  case_calculation: "按用户指定的先后顺序生成分类或数值，预览命中数",
  object_conversion: "查同一个对象是否命中两种条件，用对象并集和交集重算全体",
  rank_movement: "按稳定对象键对照两期，标出升降、入榜和离榜",
  calendar_series: "按业务时区补齐空期，分清无记录和未完结",
  calendar_comparison: "同组对齐环比同比，单独标出缺基期与零基数",
  calendar_accumulation: "连续或跨年重置，切换展示不改累计值",
  calendar_rolling: "用历史周期滚动计算窗口合计和均值",
  result_projection: "从已保存的指标结果映射标签和数值两列",
  monthly_target_comparison: "匹配门店与月份目标，保留缺目标和重复目标",
  chapter_summary: "把一章的分析结果写成摘要",
  cohort_retention: "按首次出现期看后续各期的留存",
  direct_standardization: "按统一权重比较各组的比率",
  filtered_share: "按分组统计符合条件记录的占比",
  group_share: "看各一级分组内主要主题的数量与占比",
  multidimensional_breakdown: "按品种、地区、月份、时段多层交叉统计",
  ordered_funnel: "按顺序统计各步骤的转化与流失",
  pairwise_correlation: "计算两项数值的相关系数",
  period_decomposition: "拆解两期总量增减来自哪些分组",
  region_flags: "按阈值标出需要关注的地区",
  region_month: "看某期内各地区在各分类上的分布",
  subcategory_objects: "统计各二级分类涉及的业务对象",
  subcategory_regions: "统计各二级分类在哪些地区出现",
  subcategory_series: "看各二级分类的月度环比变化",
  subcategory_topics: "统计各二级分类的主要主题",
  target_attainment: "按组对比目标与实绩，算达成缺口",
  entry_channel_funnel: "保留完整事件序列，按首次合格入口划分渠道",
  event_retention: "用不同注册和回访事件计算日/周留存，标出待观察",
  terminology_check: "检查文本用词是否都在已知词表内",
  topic_hotspots: "汇总全国及各地区的热点主题",
  checklist: "根据分析结果生成核查清单",
  classified_distribution: "按分类规则统计分布",
  configurable_daily_overall: "按配置汇总每日概况",
  configurable_ranked_group: "按指定分组生成排名",
  aggregate: "按字段或时间分组，计算有效率、条件统计、重复率、分位数、离散程度和加权均值",
  count_total: "统计记录总数",
  daily_anomaly_warning: "检查每日异常并生成预警",
  daily_top_problems: "列出当日高频问题",
  daily_two_chapter_summary: "汇总日报两个章节的重点",
  date_histogram: "按时间间隔统计数量趋势",
  date_histogram_nested: "按时间分段，再按类别细分",
  date_range: "查看数据覆盖的起止日期",
  multi_level_anomaly: "汇总异常指标看板",
  group_quality: "交叉比较不同分组的质量",
  duplicate_groups: "统计重复记录",
  history_compare: "将本期结果与历史数据对照",
  top_topics: "归纳热点主题",
  issue_summary: "整理问题明细",
  low_volume_catalog: "列出样本量较少的类别",
  classification_matrix: "按两个维度生成交叉矩阵",
  time_slot_distribution: "分析超过 24 小时的时效情况",
  period_quality: "比较各时段的质量表现",
  region_catalog: "按地区整理分类清单",
  sample_records: "查看记录明细",
  entity_scale: "按数量区间统计规模分布",
  period_summary: "根据指标生成报告摘要",
  topic_assessment: "评估各主题的表现",
  topic_coverage: "统计主题覆盖情况",
  topic_facts: "提取各主题的事实依据",
  trend_stats: "计算时间趋势和变化幅度",
  duration_percentiles: "计算时长的各个分位数",
  emotion_dist: "统计情绪分布",
  filter_count: "统计符合筛选条件的记录数",
  filters: "分别统计多组筛选条件的结果",
  monthly_comparison: "比较不同月份的表现",
  nested_terms: "按嵌套字段分组统计",
  nested_top_hits: "提取嵌套数据的代表记录",
  root_causes: "分析问题根因",
  sliding_window_warning: "按滑动时间窗口检查异常",
  stats_range: "计算数值范围与汇总统计",
  suggestions: "根据分析结果生成建议",
  summary_overall_analysis: "汇总整体分析结果",
  terms_distribution: "按字段分组，统计数量和占比",
  terms_nested: "在每个分组内进一步分类统计",
  top_hits_by_term: "按分组提取代表记录",
};

function cells(record: BlockData) {
  return Object.entries(record).filter(([key, value]) =>
    key !== "id" && !key.startsWith("_") &&
    (typeof value === "number" || typeof value === "boolean" || (typeof value === "string" && value.trim()))
  );
}

export function sample(data: BlockData | null) {
  if (!data || data._error) return "";
  const first = chartRows(data, rowKey(data))[0];
  const values = first ? cells(first) : [];
  return (values.length ? values : cells(data)).slice(0, 3)
    .map(([key, value]) => `${key} ${String(value).slice(0, 40)}`).join(" · ");
}

export function collectSamples(blocks: Block[]) {
  const samples = new Map<string, BlockData>();
  const titles = new Map<string, string>();
  for (const block of blocks) {
    const { metric, config, data } = block;
    if (typeof config.title === "string" && config.title.trim() && !titles.has(metric)) titles.set(metric, config.title);
    if (data && !samples.has(metric) && sample(data)) samples.set(metric, data);
  }
  return { samples, titles };
}

export type Fit = "ok" | "mismatch" | "unknown";

export function fitFor(type: string, data: BlockData | undefined): Fit {
  if (type === "catalog" || type === "findings") return "ok";
  if (!data || data._error) return "unknown";
  const rows = chartRows(data, rowKey(data));
  if (["table", "kpi", "evidence_paragraphs"].includes(type)) return rows.length ? "ok" : "mismatch";
  if (type === "fields") return cells(data).length ? "ok" : "mismatch";
  if (type === "chart") {
    const cfg = initialConfig(type, data);
    return cfg.label && cfg.value ? "ok" : "mismatch";
  }
  if (type === "summary") return data.text ? "ok" : "mismatch";
  const first = chartRows(data, "items")[0] ?? chartRows(data, "rows")[0];
  return first && (first.key != null || first.name != null) && first.count != null ? "ok" : "mismatch";
}

export function recommendType(type: string, data: BlockData | undefined): "table" | "fields" | "chart" | "summary" | "ranked" | null {
  if (fitFor(type, data) !== "mismatch") return null;
  for (const candidate of ["table", "fields", "chart", "summary", "ranked"] as const) {
    if (candidate !== type && fitFor(candidate, data) === "ok") return candidate;
  }
  return null;
}

export const FORMAT_NAMES: Record<string, string> = {
  findings: "核心发现", kpi: "对照指标卡", table: "表格", chart: "图表", fields: "字段组", ranked: "排行", summary: "摘要", catalog: "清单",
};

export function displayHint(type: string, data: BlockData | undefined) {
  if (type === "findings") return "可编辑结论和引用字段";
  if (type === "catalog") return "清单条目需在属性中填写";
  if (type === "evidence_paragraphs") return "在属性中配置稳定对象键和逐条模板";
  if (!data) return "";
  const rows = chartRows(data, rowKey(data));
  if (type === "table") return rows.length ? "可显示为表格，自动选择列" : "示例缺少明细行，建议改用字段组";
  if (type === "chart") {
    const cfg = initialConfig(type, data);
    return cfg.label ? `柱状图 · ${cfg.label} × ${cfg.value}` : "示例缺少标签或数值，请改用其他指标";
  }
  if (type === "kpi") return "可绑定周期、数值和同一分组";
  if (type === "summary") return data.text ? "可显示摘要文本" : "示例缺少摘要文本，请改用其他指标";
  if (type === "fields") return cells(data).length ? "展示独立数值和文本" : "示例缺少独立字段，请改用其他指标";
  const first = chartRows(data, "items")[0] ?? chartRows(data, "rows")[0];
  return first && (first.key != null || first.name != null) && first.count != null ? "按分组数量显示条形" : "示例缺少分组或计数，请改用其他指标";
}

type ResultField = { key: string; op?: string; grain?: string; label?: string; unit?: string };

function aggregateColumns(definition: BlockData | undefined) {
  if (definition?.module !== "aggregate" || !Array.isArray(definition.measures)) return null;
  const dimensions: ResultField[] = Array.isArray(definition.dimensions) ? definition.dimensions : [];
  const measures: ResultField[] = definition.measures;
  return { dimensions, measures };
}

export function aggregateTitle(definition: BlockData | undefined) {
  const fields = aggregateColumns(definition);
  if (!fields) return;
  if (fields.measures.length === 1) return fields.measures[0].label;
  const names = fields.measures.map(m => m.label || m.key);
  return names.slice(0, 2).join("、") + (names.length > 2 ? `等 ${names.length} 项` : "");
}

export function initialConfig(type: string, data: BlockData | null, definition?: BlockData): Block["config"] {
  if (type === "evidence_paragraphs") return {
    title: "", rows: data ? rowKey(data) : "items", object_keys: [], rank_by: "", paragraph_text: "",
    direction: "desc", top: 3, include_ties: true,
  };
  if (type === "findings") {
    const item = data && !data.text && typeof data.total === "number" ? { text: "{total}" } : {};
    return { title: "核心发现", paragraph: true, items: [item] };
  }
  const fields = aggregateColumns(definition);
  if (fields && (type === "table" || type === "chart")) {
    const { dimensions, measures } = fields;
    const title = aggregateTitle(definition) || "";
    if (type === "table") {
      const columns = [...dimensions, ...measures].map(field => ({
        key: field.key,
        label: (field.label || field.key) + (field.unit ? `（${field.unit}）` : ""),
        ...(field.op?.endsWith("_pct") ? { format: "percent" } :
          field.op && ["count", "distinct", "present", "missing", "key_count", "key_missing", "key_distinct",
            "duplicate_groups", "duplicate_rows", "extra_rows", "pair_missing"].includes(field.op) ? { format: "int" } : {}),
      }));
      return { title, rows: "items", columns };
    }
    if (dimensions.length === 1 && measures.length) {
      const value = measures.find(m => m.op === "sum") || measures[0];
      return { title, rows: "items", label: dimensions[0].key, value: value.key, chart_type: dimensions[0].grain ? "line" : "bar" };
    }
  }
  const config: Block["config"] = { title: type === "kpi" ? "对照指标" : "" };
  if (!data) return config;
  if (type === "fields") {
    config.items = cells(data).slice(0, 6).map(([key]) => ({ key, label: key }));
  }
  if (type === "chart") {
    const key = rowKey(data);
    const fields = chartFields(chartRows(data, key), []);
    const label = fields.find((f) => !f.numeric) ?? fields[0];
    const value = fields.find((f) => f.key === "count" && f.numeric && f !== label) ?? fields.find((f) => f.numeric && f !== label);
    if (label && value) Object.assign(config, { rows: key, label: label.key, value: value.key, chart_type: "bar" });
  }
  return config;
}

export const METRIC_OPTIONAL_TYPES = new Set(["text", "catalog", "scope", "row", "findings"]);
