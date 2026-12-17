type Definition = Record<string, unknown>;
export const aggregateKeys = ["dataset","timezone","dimensions","measures","filters","period","sort","limit","full_group_totals"];
const objects = (value: unknown) => Array.isArray(value) ? value.filter(item => item && typeof item === "object") as Definition[] : [];
const strings = (value: unknown) => Array.isArray(value) ? value.filter(item => typeof item === "string") as string[] : [];
export const savedAggregate = (metric: Definition) => Object.fromEntries(aggregateKeys.filter(key => key in metric).map(key => [key, metric[key]]));
export function seedMetric(metric: Definition): Definition {
  const inputs = (metric.inputs ?? {}) as Record<string,string>;
  let rules = metric.quality_rules;
  if (typeof rules === "string") {
    try { rules = JSON.parse(rules); } catch { /* Keep the original for a no-op edit. */ }
  }
  const sources = strings(metric.formula_bindings).map(rule => {
    const at = rule.indexOf("=");
    const name = rule.slice(0,at), path = rule.slice(at+1);
    return { name, path, source: inputs[name] || path };
  });
  return { ...metric, quality_rules: rules,
    source_id: inputs.source, current_id: inputs.current, previous_id: inputs.previous,
    calcRefs: sources, calcExpression: metric.formula_expression, calcLabel: metric.formula_label,
    calcPercent: metric.formula_percent, calcGroup: metric.formula_group_field, calcIdentity: metric.formula_row_field,
    calcDefault: metric.case_default, calcKind: metric.case_kind,
    calcRules: strings(metric.case_conditions).map((when,i)=>({when,then:strings(metric.case_results)[i] ?? ""})),
  };
}
export function metricDelta(initial: Definition, next: Definition) {
  const params = Object.fromEntries(Object.entries(next).filter(([key,value]) => JSON.stringify(value) !== JSON.stringify(initial[key])));
  const removed = Object.keys(initial).filter(key => !(key in next));
  return {params,removed};
}
export type MetricUse = { sectionId: string; index: number; label: string; metrics: string[] };
export function collectMetricUses(
  id: string, definitions: Record<string,Definition>, sections: {id:string;title:string;metrics:string[];blocks:{type:string;metric:string;config:Definition}[]}[],
): {uses: MetricUse[]; downstream: string[]} {
  const affected = new Set([id]);
  let previous = 0;
  while (previous !== affected.size) {
    previous = affected.size;
    for (const [name, item] of Object.entries(definitions)) {
      if (Object.values(item.inputs ?? {}).some(raw => typeof raw === "string" && affected.has(raw))) affected.add(name);
    }
  }
  function names(item: unknown): string[] {
    if (Array.isArray(item)) return item.flatMap(names);
    if (!item || typeof item !== "object") return [];
    return Object.entries(item).flatMap(([k,v]) => k === "metric" && typeof v === "string" ? [v] : names(v));
  }
  const uses = sections.flatMap(section => {
    const blocks = section.blocks.flatMap((block,index) => {
      const matches = [...new Set([block.metric,...names(block.config)].filter(metric => affected.has(metric)))];
      return matches.length ? [{sectionId:section.id,index,label:section.title + " · " +
        (String(block.config.title || "").trim() || `第 ${index+1} 块`),metrics:matches}] : [];
    });
    const fallback = section.metrics.filter(metric => affected.has(metric) && !blocks.some(b=>b.metrics.includes(metric)));
    if (fallback.length) blocks.push({ sectionId:section.id,index:-1,label:section.title + " · 小节引用",metrics:fallback });
    return blocks;
  });
  return {uses,downstream:[...affected].filter(name=>name!==id)};
}
export function records(value: unknown): Definition[] { return objects(value); }
