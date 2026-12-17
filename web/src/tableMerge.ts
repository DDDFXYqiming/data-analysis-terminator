/**
 * 正文表格「合并相邻同值」的运行区段计算（issue #324）。
 *
 * 与 src/terminator/render/table_merge.py 同规则：
 * - 显式勾选的合并列按从左到右构成分组层级，后者以前者的原值为父组；
 * - 只合并连续、同父组、同原值的行；空值不合并；
 * - 小计/总计行作断点，自身不合并并终止区段；
 * - 筛选、排序、限行之后再算，导出仍是原有明细行数。
 */
import { chartCell, isRow } from "./chartData.ts";

const BREAK_TEXTS = new Set(["小计", "总计", "合计", "共计"]);
const BREAK_ROW_TYPES = new Set(["subtotal", "total", ...BREAK_TEXTS]);

export function isBreakRow(row: unknown): boolean {
  if (!isRow(row)) return false;
  const rowType = row.row_type;
  if (typeof rowType === "string" && BREAK_ROW_TYPES.has(rowType.trim().toLowerCase())) return true;
  return Object.values(row).some((value) => typeof value === "string" && BREAK_TEXTS.has(value.trim()));
}

export function mergeSpans(rows: unknown[], keys: string[]): Record<string, Record<number, number>> {
  const spans: Record<string, Record<number, number>> = Object.create(null);
  const previous: unknown[] = [];
  const starts: number[] = [];
  rows.forEach((row, index) => {
    if (!isRow(row) || isBreakRow(row)) {
      previous.length = 0;
      return;
    }
    let sameGroup = previous.length > 0;
    keys.forEach((key, column) => {
      const value = chartCell(row, key);
      sameGroup = sameGroup && previous[column] === value;
      if (!sameGroup || value == null || (typeof value === "string" && !value.trim())) {
        starts[column] = index;
      } else {
        const start = starts[column];
        (spans[key] ??= {})[start] = index - start + 1;
      }
      previous[column] = value;
    });
  });
  return spans;
}
