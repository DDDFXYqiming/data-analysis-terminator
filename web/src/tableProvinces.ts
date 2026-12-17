import { chartCell, isRow, type Row } from "./chartData";
import type { Block } from "./types";

export const PROVINCE_COLUMN = "_dat_province_names";
export function provinceCells(block: Block, rows: Row[]) {
  const cfg = isRow(block.config.province_column) ? block.config.province_column : {};
  const lookup = isRow(block.data?._province_lookup) ? block.data._province_lookup : {};
  const source = isRow(block.data?._province_scope) ? block.data._province_scope : {};
  const n = cfg.top === 5 ? 5 : 3;
  const key = (a: unknown, b: unknown) => JSON.stringify([String(a),String(b)]);
  const entries = new Map((Array.isArray(lookup.rows) ? lookup.rows.filter(isRow) : [])
    .map(row=>[key(row.parent,row.child), row]));
  return new Map(rows.map(row => {
    let text = "—";
    const parent = lookup.parent ? chartCell(row, String(cfg.parent || "")) : "";
    const child = chartCell(row, String(cfg.child || ""));
    const match = parent != null && child != null ? entries.get(key(parent,child)) : undefined;
    const count = row[source.module === "trend_stats" ? "latest" : "count"];
    if (lookup.metric !== cfg.metric) text = "待取数";
    else if (lookup.status) text = String(lookup.status);
    else if (Number(lookup.capacity || 0) < n) text = "来源上限不足";
    else if (match && count !== match.count) text = "统计数量不一致";
    else if (match?.uncertain) text = "排名未核实";
    else if (Array.isArray(match?.names)) text = match.names.slice(0,n).join("、") || "—";
    return [row,text] as const;
  }));
}
