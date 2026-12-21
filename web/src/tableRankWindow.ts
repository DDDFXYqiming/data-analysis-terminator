import { isRow } from "./chartData.ts";

type Row = Record<string, unknown>;
type Result = { rows: Row[]; note: string };
const prop = (v: unknown): v is string => typeof v === "string" && /^[A-Za-z_][A-Za-z0-9_-]*$/.test(v);
const limit = 100000;
const blocked = ["nested", "table_view", "province_column", "business_rank", "business_sample_id", "detail_fields", "ledger_only"];
const variants = ["pivotSeries", "calendarSeries", "scopeSeries", "businessRanking", "businessSubtable", "_column_placeholders"];
const enabled = (v: unknown) => isRow(v) ? Object.keys(v).length > 0 : Array.isArray(v) ? v.length > 0 : !!v;
const exactPos = (v: unknown): v is number => typeof v === "number" && Number.isInteger(v) && v >= 1 && v <= limit;

function complete(data: Row, name: string, source: Row[]) {
  const coverage = data.rowset_coverage;
  if (enabled(data._error) || data.truncated === true || data.approximate === true || data.complete === false
      || (isRow(coverage) && coverage[name] === "limited")) return false;
  if (name === "items")
    return ["duckdb", "elasticsearch"].includes(String(data.engine)) && data.complete === true
      && data.approximate === false && data.groups === source.length;
  return name === "ranking" && data.rankSeries === true && data.status === "ok" && data.ranked === source.length;
}

export function joinRankLayout(marker: unknown): Row | null {
  if (typeof marker !== "string" || Array.from(marker).length > 8192) return null;
  try { const parsed = JSON.parse(marker); return isRow(parsed) ? parsed : null; } catch { return null; }
}

function joinIssue(data: Row, input: Row[], key: string, measure: string): string | null {
  const shape = joinRankLayout(data._join_view);
  const coverage = data.rowset_coverage;
  if (!shape || !isRow(coverage) || coverage.rows !== "complete" || data.complete !== true
      || data.status !== (input.length ? "ok" : "empty") || shape.rowCount !== input.length
      || ["_error","errors","truncated","approximate","rows_omitted"].some(k => enabled(data[k]))
      || Array.isArray(data.truncatedRowSets) && data.truncatedRowSets.includes("rows"))
    return "缺少一致的完整关联证据，或结果已截断、近似、不可用；请重新计算。";
  if (!Array.isArray(shape.keys) || shape.keys.length !== 1)
    return "关联结果为多列身份或未发布身份；排名区间目前不支持省略父键。";
  if (shape.keys[0] !== key || !Array.isArray(shape.measures) || !shape.measures.includes(measure))
    return "仅可选关联公开的完整身份键和数值度量。";
  if (!isRow(data.joinCounts) || data.joinCounts.leftEmpty !== 0 || data.joinCounts.rightEmpty !== 0)
    return "任一来源有空身份键，或未确认空键计数，未排位。";
  const ids = new Set<string | number>();
  for (const row of input) {
    const id = identity(row[key]);
    if (id === null || ids.has(id)) return "关联行的稳定对象键为空、重复或精度不受支持，未排位。";
    if (!Object.prototype.hasOwnProperty.call(row,measure)) return "关联行缺少已发布排序度量，未排位。";
    ids.add(id);
  }
  return null;
}

function identity(value: unknown) {
  if (typeof value === "number" && Number.isSafeInteger(value)) return value;
  if (typeof value === "string" && value.trim()) return value;
  return null;
}

function compareKey(a: string | number, b: string | number) {
  if (typeof a !== typeof b) return typeof a === "number" ? -1 : 1;
  return a === b ? 0 : a < b ? -1 : 1;
}

export function tableRankWindow(data: Row | null, config: Row, predicate: ((row: Row) => boolean) | null,
                                sample = false): Result | null {
  const raw = config.table_rank_window;
  if (raw == null) return null;
  const empty = (note: string) => ({rows: [], note});
  if (blocked.some(k => enabled(config[k])) || !prop(config.rows))
    return empty("排名区间需要明确的普通正文结果集，不与分组视图、下钻或仅台账混用");
  const order = config.table_order;
  if (!isRow(order) || Object.keys(order).length !== 2 || !prop(order.key) || !["asc", "desc"].includes(String(order.direction)))
    return empty("排名区间必须先选数值排序列和方向");
  if (!isRow(raw) || Object.keys(raw).some(k => !["start","stop","ties","identity"].includes(k)))
    return empty("排名区间配置无效");
  const {start, stop, ties, identity: key} = raw;
  if (!exactPos(start) || stop != null && (!exactPos(stop) || stop < start))
    return empty("排名区间须在 1 至 100000 之间，结束位次不能小于起始位次");
  if (!["position","competition"].includes(String(ties)) || !prop(key) || key === order.key)
    return empty("请选择并列规则，并明确与数值排序列不同的稳定对象键");
  if ("row_filter" in config && !predicate)
    return empty("表格筛选条件无效，请核对后再排位。");
  if (!data || sample) return empty("没有取得配置的普通结果集，未回退到其他结果。");
  if (variants.some(k => enabled(data[k])))
    return empty("该结果包含专用视图或小计，不能按单个对象截排名区间。");
  const input = data[config.rows];
  if (!Array.isArray(input) || !input.every(isRow))
    return empty("没有取得配置的普通结果集，未回退到其他结果。");
  if (config.rows === "rows") {
    const issue = joinIssue(data,input,key,order.key);
    if (issue) return empty(`来源「${prop(config.metric) ? config.metric + " / rows" : "rows"}」：${issue}`);
  } else if (!complete(data, config.rows, input)) {
    return empty("来源已截断、近似或覆盖未知，未对部分结果排位。");
  }
  const found = new Set<string | number>();
  const records: {value: number; id: string | number; row: Row}[] = [];
  let nulls = 0, invalid = 0;
  for (const row of predicate ? input.filter(predicate) : input) {
    const id = identity(row[key]);
    if (id === null || found.has(id))
      return empty("稳定对象键缺失、重复或精度不受支持，未排位；请先生成一对象一行的结果。");
    found.add(id);
    const value = row[order.key];
    if (value == null || value === "") nulls++;
    else if (typeof value !== "number" || !Number.isFinite(value) || Math.abs(value) > Number.MAX_SAFE_INTEGER) invalid++;
    else records.push({value,id,row});
  }
  const direction = order.direction === "desc" ? -1 : 1;
  records.sort((a,b) => (a.value === b.value ? compareKey(a.id,b.id) : (a.value < b.value ? -1 : 1)*direction));
  let last: number | null = null, rank = 0;
  const selected = records.filter(({value},i) => {
    if (value !== last) { rank = i+1; last = value; }
    const place = ties === "competition" ? rank : i+1;
    return place >= start && (stop == null || place <= stop);
  }).map(({row}) => row);
  const count = records.length;
  const mode = ties === "competition" ? "并列同名次、后续跳号" : "按位置、同分用稳定对象键分段";
  let note = `排名区间：第 ${start} 至 ${stop ?? "末"} 位，${mode}；可排 ${count} 个对象，实际展示 ${selected.length} 行。`;
  if (nulls) note += ` 排序值空白 ${nulls} 个，不按 0 排位。`;
  if (invalid) note += ` 排序值非有效数值 ${invalid} 个，未排位。`;
  if (!count) note += " 当前没有可排位对象。";
  else if (start > count || stop != null && stop > count) note += " 当前结果不足所设位次，不补行。";
  else if (!selected.length) note += " 所选名次处于并列跳号空档。";
  if (ties === "position" && [start-1,stop ?? count].some(i => i > 0 && i < count && records[i-1].value === records[i].value))
    note += " 此区间边界有同分对象，按稳定对象键分开。";
  return {rows:selected,note};
}
