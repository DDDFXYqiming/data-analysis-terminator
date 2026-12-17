import type { PoolField } from "./useProfile";

type Values = Record<string, unknown>;
export const numeric = (f: PoolField) => ["number", "integer", "float"].includes(f.type);
export const stats = [["sum", "求和"], ["avg", "均值"], ["min", "最小值"], ["max", "最大值"]];
export const presets = [
  ["coverage", "有效与缺失"], ["statistics", "基础统计"], ["keys", "业务键去重与重复率"],
  ["percentiles", "分位数"], ["spread", "方差与标准差"], ["weighted", "加权均值"], ["conditional", "条件对照"],
];
export const pairs = (x: unknown): Values[] => Array.isArray(x) ? x : [];
export const checked = (x: unknown): string[] => Array.isArray(x) ? x : [];
export const comparisons = (field: PoolField) => [
  ["eq", "等于"], ["ne", "不等于"],
  ...(["date", "datetime"].includes(field.type) || numeric(field)
    ? [["gt", "大于"], ["gte", "大于等于"], ["lt", "小于"], ["lte", "小于等于"]] : []),
  ["is_null", "为空"], ["not_null", "有值"],
];

export function condition(field: PoolField, comparison: unknown, input: unknown) {
  const op = String(comparison || "eq");
  if (["is_null", "not_null"].includes(op)) return { field: field.name, op };
  const text = String(input ?? "");
  if (!text.trim() || (numeric(field) && !Number.isFinite(Number(text)))) return null;
  const value = numeric(field) ? Number(text) : field.type === "boolean" ? text === "true" : text;
  return { field: field.name, op, value };
}

export function measuresFor(pool: PoolField[], draft: Values): { rows: Values[]; note?: string; error?: string } {
  const op = String(draft.op || "count");
  const unit = String(draft.unit || "").trim();
  const prefix = String(draft.label || "").trim();
  const rows: Values[] = [];
  const fail = (error: string) => ({ rows: [], error });
  const field = pool.find(f => f.name === draft.column);
  const add = (key: string, label: string, method: string, extra: Values = {}) =>
    rows.push({ key, label: prefix ? prefix + " · " + label : label, op: method,
      ...(method !== "count" && field && op !== "keys" && op !== "conditional" ? { field: field.name } : {}), ...extra });
  if (op === "keys") {
    const keys = checked(draft.keys);
    if (!keys.length || keys.length > 6) return fail("请选择 1 至 6 个字段组成业务键。");
    for (const [method, title] of [["key_count", "有效行数"], ["key_missing", "排除行数"], ["key_distinct", "唯一键数"],
      ["duplicate_groups", "重复键组数"], ["extra_rows", "多余行数"], ["duplicate_rows", "涉及行数"],
      ["extra_pct", "多余行占比"], ["duplicate_pct", "涉及行占比"]]) {
      add(method, title, method, { keys, unit: method.endsWith("_pct") ? "%" : "" });
    }
    return { rows, note: "排除缺失或纯空白键。两项占比分母均为组内有效行数。多余行不含首行，涉及行包括整组。" };
  }
  if (op === "conditional") {
    for (const [i, item] of pairs(draft.entries).entries()) {
      const name = String(item.name || "").trim();
      if (!name || rows.some(r => r.label === name)) return fail("请给每项填写不同的名称。");
      const method = String(item.method || "count");
      if (method !== "count" && !pool.some(f => f.name === item.column && numeric(f))) return fail(name + " 需要数值字段。");
      const where = [];
      for (const clause of pairs(item.conditions)) {
        const f = pool.find(x => x.name === clause.field);
        const predicate = f && condition(f, clause.op, clause.value);
        if (!predicate) return fail("请补全「" + name + "」的局部条件。");
        where.push(predicate);
      }
      const scoped = where.length ? { where } : {};
      rows.push({ key: "m" + (i + 1), label: name, op: method, ...scoped,
        ...(method === "count" ? {} : { field: item.column, precision: 10, unit }) });
      if (method !== "count") rows.push({ key: "hits" + (i + 1), label: name + "命中行数", op: "count", ...scoped });
    }
    return rows.length ? { rows, note: "每项条件在共同范围内同时生效。命中为 0 表示无记录，命中后无有效数值则显示空值。" } : fail("请添加度量。");
  }
  if (!field) return fail("请选择统计字段。");
  if (op === "coverage") {
    add("records", "总行数", "count");
    add("valid", "有效行数", "present");
    add("missing", "缺失行数", "missing");
    add("valid_pct", "有效占比", "valid_pct", { unit: "%" });
    return { rows, note: "按行计数，零和否均有效。按存储后的非空值判断，导入时已转为空值的空串和空白无法还原。无记录时占比无基数。" };
  }
  if (!numeric(field)) return fail("当前字段不是数值类型，请换一个数值字段。");
  if (op === "weighted") {
    if (!pool.some(f => f.name === draft.weight && numeric(f))) return fail("请选择数值权重字段。");
    for (const [key, title] of [["weighted_sum", "乘积和"], ["weight_total", "权重和"], ["weighted_avg", "加权均值"], ["pair_missing", "排除行数"]]) {
      add(key, title, key, { weight: draft.weight, unit: key === "weighted_avg" ? unit : "", precision: key === "pair_missing" ? 0 : 10 });
    }
    return { rows, note: "仅纳入成对有效值，拒绝负权重。权重和为零时均值不可算。" };
  }
  if (op === "statistics") {
    for (const [method, title] of stats) {
      if (checked(draft.stats).includes(method)) add(method, title, method, { unit, precision: 10 });
    }
    if (!rows.length) return fail("请至少选择一项运算。");
  }
  if (op === "percentiles") {
    const parts = String(draft.percentiles ?? "").trim().split(/[,，、\s]+/);
    if (parts.some(s => !/^\d+(\.\d+)?$/.test(s) || +s > 100 || s.length > 14)) return fail("请输入 0 到 100 之间的百分位，用逗号分开。");
    const values = [...new Set(parts.map(Number))];
    if (values.length > 23) return fail("最多支持 23 个不同的百分位。");
    for (const percentile of values) add("p" + String(percentile).replace(".", "_").replace("-", "m"),
      "P" + percentile, "percentile", { percentile, unit, precision: 10 });
  }
  if (op === "spread") {
    add("mean", "均值", "avg", { unit, precision: 10 });
    for (const [kind, title] of [["pop", "总体"], ["samp", "样本"]]) {
      if (draft.basis !== "both" && draft.basis !== kind) continue;
      add("var_" + kind, title + "方差", "var_" + kind, { precision: 10, unit: unit ? unit + "²" : "" });
      add("stddev_" + kind, title + "标准差", "stddev_" + kind, { precision: 10, unit });
    }
  }
  add("valid", "有效行数", "present");
  return { rows, note: op === "percentiles" ? "排序后按 (N−1) × P/100 线性插值，排除空值。"
    : op === "spread" ? "总体除以 N，样本除以 N−1。样本不足两行时样本统计不可算。" : "只计算有效数值，保留零和负数。无有效值时不填零。" };
}
