/**
 * 正文表格「合并相邻同值」的运行区段计算（issue #324）。
 *
 * 与 src/terminator/render/table_merge.py 同规则：
 * - 显式勾选的合并列按从左到右构成分组层级，后者以前者的原值为父组；
 * - 只合并连续、同父组、同原值的行；空值不合并；
 * - 小计/总计行作断点，自身不合并并终止区段；
 * - 筛选、排序、限行之后再算，导出仍是原有明细行数。
 */
import { chartCell, isRow } from "./chartData";

const BREAK_ROW_TYPES = new Set(["subtotal", "total", "小计", "总计", "合计", "共计"]);
const BREAK_TEXTS = new Set(["小计", "总计", "合计", "共计"]);

function cell(row: unknown, key: string): unknown {
  return isRow(row) ? chartCell(row, key) : undefined;
}

function isEmpty(value: unknown): boolean {
  return value == null || (typeof value === "string" && !value.trim());
}

export function isBreakRow(row: unknown): boolean {
  if (!isRow(row)) return false;
  const rowType = row.row_type;
  if (typeof rowType === "string" && rowType.trim()) {
    return BREAK_ROW_TYPES.has(rowType.trim().toLowerCase());
  }
  return Object.values(row).some((v) => typeof v === "string" && BREAK_TEXTS.has(v.trim()));
}

/** 按列返回 {列 key: {起始行: 跨行数}}，只收录跨 ≥2 行的区段。keys 顺序即分组层级。 */
export function mergeSpans(rows: unknown[], keys: string[]): Record<string, Record<number, number>> {
  const out: Record<string, Record<number, number>> = {};
  keys.forEach((key, index) => {
    const parentKeys = keys.slice(0, index);
    const spans: Record<number, number> = {};
    let start = -1;
    let length = 0;
    let prev: unknown = null;
    let parentPrev: unknown[] = [];
    rows.forEach((row, rowIndex) => {
      const value = cell(row, key);
      const parent = parentKeys.map((pk) => cell(row, pk));
      const flush = () => {
        if (length > 1) spans[start] = length;
        start = -1;
        length = 0;
      };
      if (isBreakRow(row) || isEmpty(value)) {
        flush();
        return;
      }
      const sameParent = parent.length === parentPrev.length && parent.every((v, i) => v === parentPrev[i]);
      if (length && value === prev && sameParent) {
        length += 1;
        return;
      }
      flush();
      start = rowIndex;
      length = 1;
      prev = value;
      parentPrev = parent;
    });
    if (length > 1) spans[start] = length;
    if (Object.keys(spans).length) out[key] = spans;
  });
  return out;
}
