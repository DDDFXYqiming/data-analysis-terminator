import {chartCell, chartNumber, type Row} from "./chartData.ts";
import {naturalSeriesOrder} from "./longSeries.ts";
import {hasPartialRows} from "./shareCharts.ts";

const name = (value: unknown) => typeof value === "string" ? value.trim()
  : typeof value === "number" && Number.isFinite(value) ? String(value) : "";

export function chartMatrix(data: Row, rows: Row[], config: Row) {
  const cfg = config.chart_options as Row | undefined, opts = cfg ?? {};
  const rowKey = String(config.row_key || ""), colKey = String(config.col_key || "");
  const valueKey = String(Array.isArray(config.value) ? config.value.length === 1 ? config.value[0] : "" : config.value ?? "count");
  const flipped = opts.transpose === true || opts.transpose === "1" || opts.transpose === "true";
  const rowLabel = flipped ? colKey : rowKey, colLabel = flipped ? rowKey : colKey;
  const normalize = opts.matrix_scale === "row_percent";
  const unit = normalize ? "%" : String(opts.unit || config.unit || "");
  const empty = (note: string) => ({rows: [] as string[], cols: [] as string[], values: [] as (number|null)[][],
    min: 0, max: 1, rowLabel, colLabel, unit, note});
  if (!rowKey || !colKey || rowKey === colKey || !valueKey) return empty("请选择两个不同维度和一个数值字段");
  const cells = new Map<string, Map<string, number | null>>(), columns = new Set<string>();
  let partial = hasPartialRows(data, rows.length);
  for (const row of rows) {
    const outer = name(chartCell(row, rowKey));
    let inner = chartCell(row, colKey);
    if (inner && typeof inner === "object" && Array.isArray((inner as Row).buckets)) {
      const nested = inner as Row, items = nested.buckets as Row[];
      partial ||= hasPartialRows(nested, items.length);
      inner = items;
    }
    const pairs: [unknown, unknown][] = Array.isArray(inner) ? inner.filter(item => item && typeof item === "object")
      .map(item => [item.key, item.count]) : [[inner, chartCell(row, valueKey)]];
    for (const [key, raw] of pairs) {
      const label = name(key);
      if (!outer || !label) continue;
      const [r,c] = flipped ? [label,outer] : [outer,label];
      columns.add(c);
      const bucket = cells.get(r) ?? new Map<string, number|null>();
      let n = chartNumber(raw);
      const before = bucket.get(c);
      if (n !== null && before !== undefined) n = before === null ? null : before + n;
      bucket.set(c, n !== null && Number.isFinite(n) ? n : null);
      cells.set(r,bucket);
    }
  }
  let order = [...cells.keys()].sort(naturalSeriesOrder);
  const cols = [...columns].sort(naturalSeriesOrder);
  const top = Math.max(0, Math.trunc(chartNumber(opts.matrix_top_n) ?? 0));
  if (top) {
    const totals = new Map(order.map(key => {
      const values = [...cells.get(key)!.values()].filter((n): n is number => n !== null);
      const sum = values.reduce((a,b) => a+b,0);
      return [key, values.length && Number.isFinite(sum) ? sum : null] as const;
    }));
    order = order.sort((a,b) => {
      const x=totals.get(a),y=totals.get(b);
      return x == null || y == null ? Number(x == null)-Number(y == null) : y-x;
    }).slice(0,top);
  }
  if (!order.length || !cols.length) return empty("没有可用的行、列标签");
  if (order.length*cols.length > 15000) return empty("矩阵范围太大，请先缩小数据范围或设置行数上限");
  let missing = 0, zeroBase = 0, min = 0, max = 0;
  const values = order.map(key => {
    const raw = cols.map(col => cells.get(key)!.get(col) ?? null);
    if (!normalize) {
      for (const n of raw) if (n != null) { min = Math.min(min,n); max = Math.max(max,n); }
      return raw;
    }
    if (partial || raw.some(n => n == null || n < 0)) { missing++; return raw.map(() => null); }
    const total = raw.reduce<number>((a,n) => a+(n ?? 0),0);
    if (!total || !Number.isFinite(total)) { zeroBase++; return raw.map(() => null); }
    return raw.map(n => n! / total * 100);
  });
  const notes = [normalize ? "按每行完整数据归一" : "原始值；空白不等于 0"];
  if (top) notes.push(`按全期返回值选前 ${order.length} 行，各列使用同一集合`);
  if (partial) notes.push("来源不完整，不能当作全量");
  if (missing) notes.push(`${missing} 行分母未知或不适用`);
  if (zeroBase) notes.push(`${zeroBase} 行无正分母`);
  return {rows: order, cols, values, min: normalize ? 0 : min, max: normalize ? 100 : max > min ? max : min+1,
    rowLabel, colLabel, unit, note: notes.join("；")};
}
