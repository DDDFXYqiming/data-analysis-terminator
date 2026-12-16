import assert from "node:assert/strict";
import test from "node:test";
import { barCell, barRange, fixedBarRange } from "../src/tableDataBars.ts";

const near = (a, b) => assert.ok(Math.abs(a - b) < 1e-8, `${a} != ${b}`);
test("共用零线且按同一列的范围缩放正负数，超界保留提示", () => {
  const bounds = barRange({ mode: "fixed", min: -10, max: 20 }, []);
  const negative = barCell(-10, bounds), positive = barCell(5, bounds), over = barCell(25, bounds);
  near(negative.zero, 100 / 3);
  near(negative.width, 100 / 3);
  near(positive.left, negative.zero);
  near(positive.width, 100 / 6);
  near(over.width, 200 / 3);
  assert.equal(over.overflow, "高于上界");
  assert.equal(barCell(-11, bounds).overflow, "低于下界");
  assert.equal(barCell(0, bounds).width, 0);
  for (const blank of [null, undefined, "", " ", true, "4%", Infinity]) {
    assert.equal(barCell(blank, bounds), null);
  }
});

test("自动范围包含零，常量和全零列有明确画法，不接受无效固定范围", () => {
  assert.deepEqual(barRange({ mode: "auto" }, [null, 0, "0"]), { min: 0, max: 0 });
  assert.equal(barCell(0, { min: 0, max: 0 }).width, 0);
  assert.equal(barCell(5, barRange({ mode: "auto" }, [5, 5])).width, 100);
  assert.equal(barCell(-3, barRange({ mode: "auto" }, [-3])).zero, 100);
  assert.equal(fixedBarRange(0, 0), null);
  assert.equal(fixedBarRange(1, 10), null);
  assert.equal(fixedBarRange("-10", 10), null);
  assert.equal(barCell(1e308, { min: -1e308, max: 1e308 }).width, 50);
});
