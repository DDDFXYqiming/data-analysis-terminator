import test from "node:test";
import assert from "node:assert/strict";
import { matrixRows } from "../src/matrixRows.ts";

test("二维表按总量降序，保留同量次序、完整小计和缺失组合", () => {
  const data = { months: [
    { key: "五月", count: 12, stores: [{ key: "乙", count: 4 }, { key: "甲", count: 8 }] },
    { key: "六月", count: 15, stores: [{ key: "丙", count: 4 }, { key: "甲", count: 11 }] },
  ] };
  const config = { rows: "months", sub_name: "stores", outer_label: "期间", total_label: "总计", column_limit: 2 };
  assert.deepEqual(matrixRows(data, config), {
    headers: ["期间", "甲", "乙", "总计"],
    rows: [["五月", 8, 4, 12], ["六月", 11, 0, 15]],
    footer: ["总计", 19, 4, 27],
  });
  assert.deepEqual(matrixRows(data, { ...config, column_limit: 0 }).footer, ["总计", 19, 4, 4, 27]);
  assert.deepEqual(matrixRows({}, config).rows, []);
});
