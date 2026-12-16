import { chartCell, chartNumber, type Row } from "./chartData.ts";
import { hasPartialRows } from "./shareCharts.ts";

type Part = string | null;
export type HierNode = {
  name: string; path: Part[]; id: string; value: number; parentValue: number; children: HierNode[];
};
export const pathLabel = (p: Part) => p ?? "未分类（空值）";
const label = (v: unknown): Part => (typeof v === "string" || typeof v === "number") && String(v).trim() ? String(v).trim() : null;
const mark = (v: unknown) => typeof v === "boolean" ? String(v) : label(v);
const id = (path: Part[]) => JSON.stringify(path);

export function hierarchy(data: Row, rows: Row[], cfg: Row) {
  const depth = cfg.chart_type === "sunburst" ? 3 : 2;
  const fields = [cfg.hier_parent, cfg.hier_child, cfg.hier_leaf].slice(0,depth).map(label);
  const value = label(cfg.hier_value);
  const markField = label(cfg.hier_mark_field), markValue = mark(cfg.hier_mark_value) ?? "subtotal";
  const empty = (problem: string) => ({ problem, root: { name: "全图", id: "[]", path: [], value: 0, parentValue: 0, children: [] } as HierNode,
    subtotal: 0, invalid: 0, zero: 0, blanks: 0, partial: false });
  if (fields.some(x => x === null) || new Set(fields).size !== depth || !value) return empty("请选择互不相同的层级字段和一个非负可加数值");
  type Bucket = { path: Part[]; value: number; children: Map<Part,Bucket> };
  const root: Bucket = { path: [], value: 0, children: new Map() };
  let subtotal = 0, invalid = 0, zero = 0, blanks = 0;
  for (const row of rows) {
    if (markField && mark(chartCell(row,markField)) === markValue) { subtotal++; continue; }
    const n = chartNumber(chartCell(row,value));
    if (n === null || n < 0) { invalid++; continue; }
    if (n === 0) zero++;
    const path = fields.map(key => label(chartCell(row,key!)));
    if (path.includes(null)) blanks++;
    let node = root;
    node.value += n;
    for (const part of path) {
      let child = node.children.get(part);
      if (!child) {
        child = {path:[...node.path,part],value:0,children:new Map()};
        node.children.set(part,child);
      }
      child.value += n;
      node = child;
    }
  }
  if (!Number.isFinite(root.value)) return empty("汇总超出可表示范围");
  const plain = (b: Bucket,parentValue: number): HierNode => ({
    name: b.path.length ? pathLabel(b.path[b.path.length-1]) : "全图", id: id(b.path), path:b.path,
    value:b.value,parentValue,children:[...b.children.values()].map(x=>plain(x,b.value)),
  });
  return { problem:"",root:plain(root,root.value),subtotal,invalid,zero,blanks,partial:hasPartialRows(data,rows.length) ||
    (chartNumber(data.rows_omitted) ?? 0) > 0 };
}
export const flattened = (root: HierNode): HierNode[] => root.children.flatMap(x=>[x,...flattened(x)]);
