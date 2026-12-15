import assert from "node:assert/strict";
import test from "node:test";
import { depsMeta, expandScrollDelta, outputSummary, restoreScroll } from "../src/catalogDetail.ts";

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

test("#173 标题已在视口内且首屏可见：不滚动", () => {
  assert.equal(expandScrollDelta({ headTop: 120, purposeBottom: 190, revealBottom: 300, viewTop: 65, viewBottom: 720 }), 0);
});

test("#173 标题滚到视口上方：只拉回到贴顶，不整页跳顶", () => {
  const delta = expandScrollDelta({ headTop: -200, purposeBottom: -130, viewTop: 65, viewBottom: 720 });
  assert.ok(delta < 0 && delta > -300, `delta=${delta}`);
  assert.equal(delta, -200 - 65 - 8);
});

test("#173 卡片在视口底部展开：往下挪到首屏可见，但不超过标题贴顶", () => {
  const delta = expandScrollDelta({ headTop: 622, purposeBottom: 712, revealBottom: 900, viewTop: 65, viewBottom: 720 });
  assert.equal(delta, 900 - (720 - 8));
  // 需要挪的比「标题贴顶」还多时，停在标题贴顶为止
  const capped = expandScrollDelta({ headTop: 200, purposeBottom: 300, revealBottom: 900, viewTop: 65, viewBottom: 720 });
  assert.equal(capped, 200 - 65 - 8);
});

test("#173 收起还原：夹在可滚动范围内", () => {
  assert.equal(restoreScroll(1831, 5000), 1831);
  assert.equal(restoreScroll(9000, 5000), 5000);
  assert.equal(restoreScroll(-20, 5000), 0);
  assert.equal(restoreScroll(300, -5), 0);
  assert.equal(restoreScroll(Number.NaN, 100), 0);
});
