import assert from "node:assert/strict";
import test from "node:test";
import { defaultRanges, directionRule, matchRange, rangeLegend, rangeRule, tableMark } from "../src/tableCellMarks.ts";

test("区间在原数值上判定，两个相邻档只能有一档含边界", () => {
  const config = defaultRanges();
  assert.deepEqual([59, 60, 79.99, 80, null].map(n => matchRange(config, n)), [0, 1, 1, 2, null]);
  assert.deepEqual(rangeLegend(config).map(x => x.bounds), ["(−∞, 60)", "[60, 80)", "[80, +∞)"]);
  assert.equal(tableMark(80, config).text, "达标");
  config.cuts[1].equal = "lower";
  assert.equal(tableMark(80, config).text, "关注");
  assert.deepEqual(rangeLegend(config).map(x => x.bounds), ["(−∞, 60)", "[60, 80]", "(80, +∞)"]);
  config.cuts[1].at = 60;
  assert.equal(rangeRule(config), null);
});

test("同向变化可以有相反评价，原值容差和空值不误作零", () => {
  const sales = directionRule({ mode: "direction", good: "up", tolerance: 0.1 });
  const complaints = directionRule({ mode: "direction", good: "down", tolerance: 0.1 });
  assert.deepEqual([sales, complaints].map(rule => tableMark(-5, rule).text), ["↓ 不利", "↓ 改善"]);
  assert.deepEqual([sales, complaints].map(rule => tableMark(5, rule).text), ["↑ 改善", "↑ 不利"]);
  assert.deepEqual([0, 0.05, 0.1, 0.101, null, "", false].map(x => tableMark(x, sales).text),
    ["→ 零变化", "→ 持平", "→ 持平", "↑ 改善", "无可比值", "无可比值", "无可比值"]);
  assert.equal(tableMark(0.05, sales).plus, true);
  assert.equal(tableMark(-5, { ...sales, good: "none" }).text, "↓ 下降");
  assert.equal(directionRule({ mode: "direction", good: "up", tolerance: -1 }), null);
});
