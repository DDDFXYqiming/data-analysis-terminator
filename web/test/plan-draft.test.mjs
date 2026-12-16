import assert from "node:assert/strict";
import test from "node:test";
import { rebindField, storeDesign, readDesign } from "../src/planDraft.ts";

const field = { name: "unit", type: "keyword", role: "display" };
const metric = { id: "unit", module: "terms_distribution", field: "unit" };
const plan = { name: "demo", title: "虚构月报", fields: [field], metrics: [metric],
  chapters: [{ id: "ch", title: "概览", sections: [{ id: "s", metrics: ["unit"] }] }],
  sections: { s: { blocks: [{ type: "table", metric: "unit" }] } } };
const review = { plan, open: true, touched: true, created: null, summary: "待审" };

test("恢复同一档案的手改和增量，不能持有创建授权或自动打开", t => {
  const values = new Map();
  const original = Object.getOwnPropertyDescriptor(globalThis, "sessionStorage");
  Object.defineProperty(globalThis, "sessionStorage", { configurable: true, value: {
    setItem: (k, v) => values.set(k, v), getItem: k => values.get(k), removeItem: k => values.delete(k),
  } });
  t.after(() => {
    if (original) Object.defineProperty(globalThis, "sessionStorage", original);
    else delete globalThis.sessionStorage;
  });
  const supplement = { plan: { ...plan, metrics: [metric, { id: "sum", module: "count_total" }] }, summary: "总量" };
  assert.equal(storeDesign("", { ...review, supplement }), true);
  assert.equal(readDesign("other"), null);
  const back = readDesign("");
  assert.equal(back.open, false);
  assert.equal(back.restored, true);
  assert.equal(back.created, null);
  assert.deepEqual(back.supplement, supplement);
  assert.deepEqual(back.plan, plan);
  const invalid = { "0": { raw: '{"id":', error: "未完成" } };
  storeDesign("", { ...review, invalid });
  assert.deepEqual(readDesign("").invalid, invalid);
  storeDesign("", { ...review, created: "demo" });
  assert.equal(readDesign(""), null);
  storeDesign("", { ...review, supplement: { ...supplement, plan: { ...plan, title: "覆盖旧标题" } } });
  assert.equal(readDesign(""), null);
  storeDesign("", review);
  const [key, raw] = [...values][0];
  values.set(key, JSON.stringify({ ...JSON.parse(raw), at: Date.now() - 86400000 }));
  assert.equal(readDesign(""), null);
  assert.equal(values.size, 0);
});

test("字段改名只移动字段绑定，保留同名指标、依赖名及展示文字", () => {
  const input = { ...metric, group_field: "unit", required_fields: ["unit", "day"],
    title: "unit", inputs: { unit: "unit" } };
  const [renamed] = rebindField([input], "unit", "branch");
  assert.deepEqual(renamed, { ...input, field: "branch", group_field: "branch", required_fields: ["branch", "day"] });
  assert.equal(input.field, "unit");
});
