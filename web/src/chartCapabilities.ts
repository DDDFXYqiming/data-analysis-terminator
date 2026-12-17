import { chartFields, chartRows, chartRowsKey, isRow, type Row } from "./chartData.ts";
import type { Block } from "./types";

export type ChartShape = "line" | "bar" | "barh" | "pie" | "donut" | "area" | "stack" | "stack_pct" | "scatter" | "funnel" | "waterfall" | "treemap" | "sunburst" | "combo" | "pareto" | "histogram" | "boxplot" | "calendar" | "cohort" | "bullet" | "heat" | "line_anomaly";

export const chartShapes: { value: ChartShape; label: string }[] = [
  { value: "bar", label: "柱状" },
  { value: "barh", label: "条形" },
  { value: "line", label: "折线" },
  { value: "pie", label: "饼图" },
  { value: "donut", label: "环形图" },
  { value: "area", label: "面积" },
  { value: "stack", label: "堆叠" },
  { value: "stack_pct", label: "百分比堆叠" },
  { value: "scatter", label: "散点图" },
  { value: "funnel", label: "步骤漏斗" },
  { value: "waterfall", label: "瀑布图" },
  { value: "treemap", label: "矩形树图" },
  { value: "sunburst", label: "旭日图" },
  { value: "combo", label: "柱线组合" },
  { value: "pareto", label: "累计贡献图" },
  { value: "histogram", label: "直方图" },
  { value: "boxplot", label: "箱线图" },
  { value: "calendar", label: "日历热力图" },
  { value: "cohort", label: "留存矩阵" },
  { value: "bullet", label: "实绩目标子弹图" },
  { value: "heat", label: "热力" },
  { value: "line_anomaly", label: "异常折线" },
];

export type ShapeAvailability = Record<ChartShape, { enabled: boolean; reason: string }>;

function hasField(rows: Row[], key: unknown): boolean {
  const name = String(key ?? "").trim();
  return Boolean(name) && rows.some((row) => name in row);
}

function comparableValueField(key: string): boolean {
  const name = key.trim().toLowerCase().replace(/[\s_-]/g, "");
  return !["count", "sharepct", "percent", "ratio", "占比"].includes(name);
}

export function chartShapePatch(shape: ChartShape, config: Block["config"]) {
  const options = isRow(config.chart_options) ? config.chart_options : {};
  return {
    chart_type: shape === "barh" ? "bar" : shape,
    chart_options: { ...options, vertical: shape === "barh" },
  };
}

export function chartShapeOf(block: Block): ChartShape {
  const cfg = block.config as any;
  const raw = String(cfg.chart_type ?? "bar");
  if (raw === "bar" && ["true", "1", "yes"].includes(String(cfg.chart_options?.vertical ?? "").toLowerCase())) return "barh";
  return (chartShapes.some((shape) => shape.value === raw) ? raw : "bar") as ChartShape;
}

export function chartAvailability(block: Block): ShapeAvailability {
  const cfg = block.config as any;
  const data = (block.data ?? {}) as Row;
  const rowsKey = chartRowsKey(data, cfg.rows);
  const rows = chartRows(data, rowsKey);
  const fields = chartFields(rows, [String(cfg.label ?? ""), ...[].concat(cfg.value ?? []).map(String)]);
  const label = String(cfg.label ?? "").trim();
  const values = [].concat(cfg.value ?? []).map((value: unknown) => String(value ?? "").trim()).filter(Boolean);
  const calendar = rows.length > 0 || Boolean(cfg.cal_from && cfg.cal_to);
  const hasLabel = rows.length > 0 && (label ? fields.some((field) => field.key === label && !field.numeric) : fields.some((field) => !field.numeric));
  const hasValue = rows.length > 0 && (values.length
    ? values.some((value) => fields.some((field) => field.key === value && field.numeric))
    : fields.some((field) => field.numeric));
  const basic = hasLabel && hasValue;
  const group = String(cfg.group ?? "").trim();
  const grouped = Boolean(group) && hasField(rows, group);
  const comparable = fields.some((field) => field.numeric && comparableValueField(field.key));
  const heat = hasField(rows, cfg.row_key) && hasField(rows, cfg.col_key) && hasValue;
  const anomalyRows = (data.anomaly_rows ?? data.rows ?? []) as unknown[];
  const anomaly = basic && Array.isArray(anomalyRows) && anomalyRows.some((row) => isRow(row) && row.kind);
  const basicReason = "需要一个分类字段和一个数值字段";
  const stackReason = !grouped ? "需要分组字段" : !hasValue ? "需要数值字段" : !comparable ? "需要可比较的数值字段，不能只用计数或占比" : "";
  return {
    bar: { enabled: basic, reason: basic ? "" : basicReason },
    barh: { enabled: basic, reason: basic ? "" : basicReason },
    line: { enabled: basic, reason: basic ? "" : basicReason },
    pie: { enabled: basic, reason: basic ? "" : basicReason },
    donut: { enabled: basic, reason: basic ? "" : basicReason },
    area: { enabled: basic, reason: basic ? "" : basicReason },
    stack: { enabled: !stackReason, reason: stackReason },
    stack_pct: { enabled: basic, reason: basic ? "" : basicReason },
    scatter: { enabled: fields.filter(f => f.numeric).length >= 2,
      reason: fields.filter(f => f.numeric).length >= 2 ? "" : "需要两列同一行的数值" },
    funnel: { enabled: rows.length > 0, reason: rows.length ? "" : "需要已排序的步骤行" },
    waterfall: { enabled: rows.length > 0, reason: rows.length ? "" : "需要变化明细行" },
    treemap: { enabled: rows.length > 0, reason: rows.length ? "" : "需要层级行" },
    sunburst: { enabled: rows.length > 0, reason: rows.length ? "" : "需要层级行" },
    combo: { enabled: rows.length > 0, reason: rows.length ? "" : "需要可绑定的数据行" },
    pareto: { enabled: basic, reason: basic ? "" : basicReason },
    histogram: { enabled: rows.length > 0, reason: rows.length ? "" : "需要原始数值或区间桶" },
    boxplot: { enabled: rows.length > 0, reason: rows.length ? "" : "需要按组返回五数" },
    calendar: { enabled: calendar, reason: calendar ? "" : "需要来源日期或明确的日历范围" },
    cohort: { enabled: rows.length > 0, reason: rows.length ? "" : "需要入组月份与月龄数据" },
    bullet: { enabled: rows.length > 0, reason: rows.length ? "" : "需要实绩和目标数据" },
    heat: { enabled: heat, reason: heat ? "" : "需要两个维度和一个数值字段" },
    line_anomaly: { enabled: anomaly, reason: anomaly ? "" : "需要分类、数值和异常标记数据" },
  };
}

export function chartToTablePatch(block: Block): Partial<Block> {
  const cfg = block.config as any;
  if (isRow(cfg.table_config) && cfg.table_config.type === "table") {
    const { type: _type, metric: _metric, data: _data, sample: _sample, ...config } = cfg.table_config;
    return { type: "table", config };
  }
  const data = (block.data ?? {}) as Row;
  const rows = chartRows(data, chartRowsKey(data, cfg.rows));
  const columns = Array.from(new Set(rows.flatMap((row) => Object.keys(row))))
    .slice(0, 12)
    .map((key) => ({ key }));
  return {
    type: "table",
    config: {
      ...cfg,
      columns: columns.length ? columns : [{ key: "key" }, { key: "count" }],
      chart_config: { ...cfg, type: "chart", metric: block.metric },
    },
  };
}

export function tableToChartPatch(block: Block, shape: ChartShape): Partial<Block> {
  const cfg = block.config as any;
  const data = (block.data ?? {}) as Row;
  const rowsKey = chartRowsKey(data, cfg.rows);
  const rows = chartRows(data, rowsKey);
  const fields = chartFields(rows, []);
  const currentLabel = String(cfg.label ?? cfg.columns?.[0]?.key ?? "").trim();
  const label = fields.some((field) => field.key === currentLabel && !field.numeric)
    ? currentLabel
    : fields.find((field) => !field.numeric)?.key ?? "key";
  const numeric = fields.filter((field) => field.numeric).map((field) => field.key);
  const value = numeric.includes("count") ? "count" : numeric[0] ?? "count";
  const { type: _type, metric: _metric, columns: _columns, chart_config: _chart_config,
    ledger_only: _ledgerOnly, ledger_sheet: _sheet, ledger_append: _append, table_order: _order,
    limit_unbounded: _unbounded, show_limit_note: _note, province_column: _provinceColumn, ...rest } = cfg;
  return {
    type: "chart",
    config: {
      ...rest,
      rows: rowsKey,
      label,
      value,
      ...chartShapePatch(shape, cfg),
      table_config: { ...cfg, type: "table", metric: block.metric },
    },
  };
}
