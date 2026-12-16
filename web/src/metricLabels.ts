import { aliasOf } from "./catalogInfo";
import { descriptions } from "./components/blockChoices";

/**
 * 指标下拉里给人看的名字（issue #25）。
 *
 * 原来直接拼 `${id} · ${module}`，小白用户看不懂 `game_summary · period_summary`。
 * 现在按这个顺序取名字，都取不到才退回 id：
 *   1. 指标自己写了 `title`（方案/手写配置里可以起中文名）
 *   2. 「模块用途 · 字段中文名」—— 同一模块下的多个指标靠字段区分
 *   3. 「模块用途」
 * 指标 id 与模块名没丢，放在下拉项的 tooltip 里（`metricHint`）。
 */
export interface MetricLike {
  id: string;
  module?: string;
  title?: string;
  /** 指标定义里显式指定的字段，用来把同模块的多个指标区分开 */
  field?: string;
}

export function metricHint(metric: MetricLike): string {
  return [metric.id, metric.module]
    .filter((part): part is string => !!part && !!part.trim())
    .join(" · ");
}

export function metricLabel(
  metric: MetricLike,
  fieldAlias?: (key: string) => string | undefined,
): string {
  const title = (metric.title ?? "").trim();
  if (title) return title;
  const purpose = metric.module ? descriptions[metric.module] || aliasOf(metric.module) : "";
  const field = (metric.field ?? "").trim();
  const fieldName = field ? (fieldAlias?.(field) ?? "").trim() || field : "";
  if (purpose && fieldName) return `${purpose} · ${fieldName}`;
  if (purpose) return purpose;
  return metric.id;
}

/** 下拉搜索用的一行文本：中文名、id、模块名都能搜到。 */
export function metricSearchText(metric: MetricLike, label: string): string {
  return [label, metric.id, metric.module].filter(Boolean).join(" ").toLowerCase();
}

/** 字段中文名查表：字段名 → 别名。档案里没写别名的字段查不到，调用方回退到字段名。 */
export function fieldAliasMap(fields: { name: string; alias?: string }[] | undefined) {
  const map = new Map<string, string>();
  for (const field of fields ?? []) {
    if (field.name && field.alias) map.set(field.name, field.alias);
  }
  return (key: string) => map.get(key);
}

export interface MetricSelectOption {
  value: string;
  label: string;
  title: string;
  /** 自定义过滤用的小写串（antd 的 optionFilterProp 只认一个字段） */
  search: string;
}

export function metricOptions(
  metrics: MetricLike[],
  fieldAlias?: (key: string) => string | undefined,
): MetricSelectOption[] {
  return metrics.map((metric) => {
    const label = metricLabel(metric, fieldAlias);
    return {
      value: metric.id,
      label,
      title: metricHint(metric),
      search: metricSearchText(metric, label),
    };
  });
}
