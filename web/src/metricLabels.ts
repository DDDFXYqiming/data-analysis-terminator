import { aliasOf } from "./catalogInfo";
import { descriptions } from "./components/blockChoices";

export interface MetricLike {
  id: string;
  module?: string;
  title?: string;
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

export function metricSearchText(metric: MetricLike, label: string): string {
  return [label, metric.id, metric.module].filter(Boolean).join(" ").toLowerCase();
}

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
