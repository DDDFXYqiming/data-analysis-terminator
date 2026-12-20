import test from "node:test";
import assert from "node:assert/strict";
import { lineSeriesField, longSeries } from "../src/longSeries.ts";

const split = (values, ...args) => longSeries(values.map(([x, g, n]) => ({ x, g, n })), "x", "g", "n", ...args);
test("长表折线按周期并集自然排序；真实零、缺期与重复值分别处理", () => {
  const values = [["3月", "西", 6], ["1月", "东", 3], ["1月", "西", 2], ["3月", "东", 5], ["2月", "东", 0]];
  const full = split(values, true, 0);
  assert.deepEqual(full.groups, ["东", "西"]);
  assert.deepEqual(full.labels, ["1月", "2月", "3月"]);
  assert.deepEqual(full.values, [[3, 0, 5], [2, null, 6]]);
  assert.deepEqual(split(values.reverse(), true, 2).values, [[0, 5], [null, 6]]);
  assert.deepEqual(split([...values, ["10月", "西", 2], ["10月", "西", -1]], true, 1).values, [[null], [1]]);
});
test("长表柱按完整类别排序、保留负值，不为缺失补零", () => {
  const values = [["乙", "线上", 5], ["甲", "线上", 8], ["甲", "线下", 3]];
  assert.deepEqual(split(values, false, 0).values, [[5, 8], [null, 3]]);
  assert.deepEqual(split(values, false, 1, "asc", "线下").labels, ["甲"]);
  values.push(["乙", "线下", -2]);
  assert.deepEqual(split(values, false, 0, "asc", "线下").values, [[5, 8], [-2, 3]]);
  assert.deepEqual(split(values, false, 1, "desc").values, [[8], [3]]);
  assert.match(split(values, false, 1, "desc", "未知").problem, /排序系列/);
  assert.match(split(Array.from({ length: 13 }, (_, i) => ["乙", i, 1]), false, 0).problem, /12/);
});


test("旧折线 group 与新系列字段兼容，冲突时不落到合计线", () => {
  assert.deepEqual(lineSeriesField(undefined, "segment"), { field: "segment", problem: "" });
  assert.deepEqual(lineSeriesField("segment", "segment"), { field: "segment", problem: "" });
  const conflicting = lineSeriesField("category", "segment");
  assert.equal(conflicting.field, "");
  assert.match(conflicting.problem, /segment.*category.*冲突/);
});
