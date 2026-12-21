import assert from "node:assert/strict";
import test from "node:test";
import { depsMeta, expansionScroll, outputSummary, restoreScroll } from "../src/catalogDetail.ts";

const schema = (extra = {}) => ({
  name: "x", params: [], output_fields: [], output_shape: "dynamic",
  requires_llm: false, upstream_inputs: [], ...extra,
});
const param = (key, required = false) => ({ key, type: "string", required });

test("#173 字段折叠行摘要：必填计数、参数个数、是否需要上游", () => {
  assert.equal(depsMeta(schema({ params: [param("field"), param("size")] })), "1 项必填 · 2 个参数");
  assert.equal(depsMeta(schema({ params: [param("size")] })), "1 个参数");
  assert.equal(depsMeta(schema()), "无需参数");
  assert.equal(depsMeta(schema({ params: [], upstream_inputs: ["facts"] })), "无需参数 · 需上游结果");
  assert.equal(depsMeta(schema({ params: [{ ...param("x"), required: true }], upstream_inputs: ["facts"] })), "1 项必填 · 1 个参数 · 需上游结果");
});

test("#173 输出字段一句话：动态 / 已声明 / 未声明", () => {
  assert.equal(outputSummary(schema({ output_shape: "dynamic", output_fields: ["a"] })), "随参数变化（未声明固定字段）");
  assert.equal(outputSummary(schema({ output_shape: "declared", output_fields: ["items", "total"] })), "items、total");
  assert.equal(outputSummary(schema({ output_shape: "undeclared", output_fields: [] })), "未声明");
});

test("每一排展开后都与模块库顶部留出同样的间距", () => {
  for (const top of [184, 343, 511]) {
    const { start, target, extra } = expansionScroll(top, top, 760);
    assert.equal(start, 0);
    assert.equal(top - target, 10);
    assert.equal(extra, 0);
  }
});

test("跨列展开时抵消换行位移，兼容已滚动的列表和直接切换模块", () => {
  assert.deepEqual(expansionScroll(343, 184, 760), { start: 159, target: 333, extra: 0 });
  assert.deepEqual(expansionScroll(1540, 385, 2100), { start: 1155, target: 1530, extra: 0 });
  assert.deepEqual(expansionScroll(180, 340, 420), { start: 0, target: 170, extra: 0 });
});

test("最后一排和单个搜索结果只补齐所需的滚动空间", () => {
  assert.deepEqual(expansionScroll(678, 511, 554), { start: 167, target: 668, extra: 114 });
  assert.deepEqual(expansionScroll(183.6, 183.6, 0), { start: 0, target: 174, extra: 174 });
  assert.deepEqual(expansionScroll(8, 8, 0), { start: 0, target: 0, extra: 0 });
});

test("#173 收起还原：夹在可滚动范围内", () => {
  assert.equal(restoreScroll(1831, 5000), 1831);
  assert.equal(restoreScroll(9000, 5000), 5000);
  assert.equal(restoreScroll(-20, 5000), 0);
  assert.equal(restoreScroll(300, -5), 0);
  assert.equal(restoreScroll(Number.NaN, 100), 0);
});
