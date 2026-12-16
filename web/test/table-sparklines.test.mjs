import assert from "node:assert/strict";
import test from "node:test";
import { sortSparks, sparkEnds, sparkExtent, sparkPoints, sparkRule, sparkSegments, sparkValues } from "../src/tableSparklines.ts";

const rule = { fields: ["p1", "p2", "p3"], scale: "column", order: "latest_desc" };

test("表内趋势在同一行保留缺点，共用刻度比较高低，末次有效值用于排序", () => {
  const rows = [{ name: "甲", p1: 1, p2: 3, p3: 2 }, { name: "乙", p1: 10, p3: 30 }, { name: "丙", p2: 4 }, { name: "空" }];
  const series = rows.map(r => sparkValues(r, rule));
  assert.deepEqual(sparkEnds(series[1]), { first: 0, last: 2, firstValue: 10, lastValue: 30 });
  assert.deepEqual(sparkExtent(series), [1, 30]);
  const a = sparkPoints(series[0], [1, 30]), b = sparkPoints(series[1], [1, 30]);
  assert.equal(sparkSegments(a).length, 1);
  assert.ok(a[0][1] > a[1][1] && a[2][1] > a[1][1]);
  assert.ok(Math.min(...a.map(p => p[1])) > b[0][1]);
  assert.deepEqual(sparkSegments(b).map(s => s.length), [1, 1]);
  assert.deepEqual(sortSparks(rows, rule).map(r => r.name), ["乙", "丙", "甲", "空"]);
  assert.deepEqual(rows.map(r => r.name), ["甲", "乙", "丙", "空"]);
});

test("单点、全空、常量和重复期次有稳定边界", () => {
  assert.deepEqual(sparkPoints([4], [4, 4]), [[50, 12]]);
  assert.deepEqual(sparkPoints([0, 0, 0], [0, 0]).map(x => x[1]), [12, 12, 12]);
  assert.deepEqual(sparkPoints([null, null], null), []);
  assert.equal(sparkRule({ ...rule, fields: ["p1", "p1"] }), null);
  assert.equal(sparkRule({ ...rule, order: null }), null);
});
