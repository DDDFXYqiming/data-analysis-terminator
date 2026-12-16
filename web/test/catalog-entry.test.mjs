import assert from "node:assert/strict";
import test from "node:test";
import { moduleEntryNotes, moduleRestriction, moduleStarter } from "../src/catalogInfo.ts";

const schema = (extra = {}) => ({
  name: "demo",
  params: [],
  output_fields: [],
  output_shape: "dynamic",
  requires_llm: false,
  upstream_inputs: [],
  ...extra,
});

test("对话入口分别表达模型成本和上游依赖", () => {
  assert.deepEqual(moduleEntryNotes(schema({
    requires_llm: true,
    upstream_inputs: ["facts"],
  })), [
    "由模型生成，每次运行会计入时间和额度",
    "需要先有 facts 的结果作为输入",
  ]);
});

test("复杂参数是表单能力说明，不冒充运行成本或依赖", () => {
  assert.deepEqual(moduleEntryNotes(schema({
    params: [{ key: "rows", type: "object" }],
  })), ["需要配置复杂参数，可用对话配置"]);
  assert.equal(moduleRestriction(schema({
    params: [{ key: "rows", type: "object" }],
  })), "需要配置复杂参数，可用对话配置");
});

test("引用模块时给出可继续编辑的起始话术", () => {
  assert.equal(moduleStarter("分群留存分析"), "请帮我配置「分群留存分析」模块：");
});
