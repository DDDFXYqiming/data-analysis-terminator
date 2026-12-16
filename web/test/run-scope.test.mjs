import assert from "node:assert/strict";
import test from "node:test";
import { runScope } from "../src/runScope.ts";

const full = { scope: "all" };

test("默认月份零条不会被描述成整份报告零条", () => {
  const scope = runScope("2026-06", 0, [full, full, full, full], false);
  assert.equal(scope.range, "2026-06");
  assert.equal(scope.count, "0 条");
  assert.match(scope.note, /4 个指标均设为「全部月份」/);
  assert.equal(runScope("2026-06", 27, [full, {}], false).note, "1 个指标设为「全部月份」，按各自条件取数。");
});

test("未知条数、本地数据集和没有默认月份分别表述", () => {
  assert.equal(runScope("2026-06", null, undefined, false).count, "暂时无法统计");
  assert.equal(runScope("2026-06", 2, [full], true).note, "各指标再按筛选条件计算。");
  assert.deepEqual(runScope("", 12, [full], false), { range: "全部月份", count: "12 条", note: "" });
});
