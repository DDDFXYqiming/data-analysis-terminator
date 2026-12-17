import { chartCell, chartNumber, type Row } from "./chartData.ts";
import { hasPartialRows } from "./shareCharts.ts";

const name = (x: unknown) => typeof x === "string" || typeof x === "number" ? String(x).trim() : "";

export function funnelSteps(data: Row, rows: Row[], config: Row) {
  const key = name(config.sequence_label) || "step", count = name(config.sequence_value) || "count";
  const rank = name(config.sequence_order) || "step_index";
  const steps = rows.map(row => ({
    label: name(chartCell(row, key)), index: chartNumber(chartCell(row, rank)), value: chartNumber(chartCell(row, count)),
  }));
  const valuesValid = steps.every(x => x.label && x.value !== null && x.value >= 0);
  const orderValid = steps.every(x => Number.isInteger(x.index) && x.index! >= 1) &&
    new Set(steps.map(x => x.index)).size === steps.length;
  const sorted = orderValid ? steps.sort((a,b) => a.index! - b.index!) : steps;
  const increase = sorted.some((x,i) => i > 0 && x.value !== null &&
    sorted[i-1].value !== null && x.value > sorted[i-1].value!);
  const incomplete = config.sequence_incomplete === true || hasPartialRows(data, rows.length) || (chartNumber(data.truncated) ?? 0) > 0;
  const authoritative = config.sequence_confirmed === true ||
    (chartNumber(data.step_count) === rows.length && Object.prototype.hasOwnProperty.call(data, "final_rate"));
  const verified = authoritative && orderValid && valuesValid && !increase;
  const first = sorted[0]?.value;
  return { verified, incomplete, authoritative, first: first ?? 0, steps: sorted.map((x,i) => {
    const prior = i > 0 ? sorted[i-1].value : null;
    return { ...x, dropped: verified && prior !== null && x.value !== null ? prior - x.value : null,
      rate: verified && prior && x.value !== null ? x.value/prior*100 : null,
      cumulative: verified && first && x.value !== null ? x.value/first*100 : null };
  }) };
}

export function waterfallSteps(data: Row, rows: Row[], config: Row) {
  const key = name(config.sequence_label) || "group", value = name(config.sequence_value) || "delta";
  const order = name(config.sequence_order);
  const start = chartNumber(config.waterfall_start) ?? chartNumber(chartCell(data, name(config.waterfall_start_field) || "before_total"));
  const end = chartNumber(config.waterfall_end) ?? chartNumber(chartCell(data, name(config.waterfall_end_field) || "after_total"));
  const items = rows.map(row => ({
    label: name(chartCell(row, key)), delta: chartNumber(chartCell(row, value)), order: order ? chartNumber(chartCell(row,order)) : null,
  }));
  const partial = hasPartialRows(data, rows.length) || (chartNumber(data.rows_omitted) ?? 0) > 0;
  if (start === null || end === null || !items.length || items.some(x => !x.label || x.delta === null)) {
    return { steps: [], problem: "需要期初、期末和全部有效的变化行", partial, difference: null };
  }
  const sorted = config.waterfall_sort === true ? items.sort((a,b) => Math.abs(b.delta!) - Math.abs(a.delta!)) :
    order && items.every(x => x.order !== null) ? items.sort((a,b) => a.order! - b.order!) : items;
  const limit = Math.max(1, Math.min(30, Math.trunc(chartNumber(config.limit) || 30)));
  const shown = sorted.slice(0,limit).map(({label,delta})=>({label,delta:delta!}));
  if (sorted.length > shown.length && !partial) {
    let label = "其余";
    for (let i=1; sorted.some(x=>x.label===label); i++) label = `其余变化（${i}）`;
    shown.push({label,delta:sorted.slice(limit).reduce((a,b)=>a+b.delta!,0)});
  }
  let balance = start;
  const changes = shown.map(({label,delta}) => {
    const before = balance;
    balance += delta;
    return {label, delta, before, after:balance, boundary:false};
  });
  const computed = start + sorted.reduce((a,b)=>a+b.delta!,0);
  if (!Number.isFinite(computed) || changes.some(x=>!Number.isFinite(x.after))) {
    return { steps: [], problem: "变化数值超出可计算范围", partial, difference: null };
  }
  return { problem:"", partial, difference: end - computed, steps:[
    {label:"期初",delta:start,before:0,after:start,boundary:true},...changes,
    {label:"期末",delta:end,before:0,after:end,boundary:true},
  ]};
}
