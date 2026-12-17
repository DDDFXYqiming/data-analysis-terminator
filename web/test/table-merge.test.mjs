import test from "node:test";
import assert from "node:assert/strict";
import { mergeSpans } from "../src/tableMerge.ts";

test("门店合并不跨小计、父级或空行", () => {
  const rows = ["一|店", "一|店", "小计", "二", "二", "二", "", "", "三", "三"]
    .map((store, index) => ({
      region: index < 5 ? "东" : "西", store, row_type: index === 8 ? "TOTAL" : "detail",
    }));
  const spans = mergeSpans(rows, ["region", "store"]);
  assert.deepEqual(spans.region, { 0: 2, 3: 2, 5: 3 });
  assert.deepEqual(spans.store, { 0: 2, 3: 2 });
  assert.deepEqual(mergeSpans(rows.slice(1, 5), ["region"]).region, { 2: 2 });
});

test("逐行检查父级，宽表无需逐列回读所有上级字段", () => {
  let reads = 0;
  const keys = Array.from({ length: 32 }, (_, index) => "field" + index);
  const rows = Array.from({ length: 50 }, () => {
    const row = {};
    for (const key of keys) Object.defineProperty(row, key, {
      enumerable: true, get() { reads++; return "同组"; },
    });
    return row;
  });
  const spans = mergeSpans(rows, keys);
  assert.deepEqual(spans.field31, { 0: 50 });
  assert.ok(reads <= 2 * rows.length * keys.length);
});
