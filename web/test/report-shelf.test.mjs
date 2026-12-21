import assert from "node:assert/strict";
import test from "node:test";
import { firstExample, shelfRows } from "../src/reportShelf.ts";

const items = [
  { name: "team_report", description: "月度报告" },
  { name: "mock_story_care", description: "青禾社区（虚构）" },
  { name: "mock_story_stage", description: "白鹭剧院（虚构）" },
];

test("未选报告时只取示例，初次访问沿用首页顺序", () => {
  assert.equal(firstExample(items, ""), "mock_story_care");
  assert.equal(firstExample(items.slice(0, 1), ""), undefined);
  assert.equal(firstExample([], ""), undefined);
});

test("模块库进入编辑器时遵循首页搜索，没匹配的示例则用完整示例列表", () => {
  assert.equal(firstExample(items, "剧院"), "mock_story_stage");
  assert.equal(firstExample(items, "月度报告"), "mock_story_care");
});

test("最近打开的示例优先，已选报告在自己的分组中置顶", t => {
  const previous = Object.getOwnPropertyDescriptor(globalThis, "localStorage");
  t.after(() => previous ? Object.defineProperty(globalThis, "localStorage", previous) : delete globalThis.localStorage);
  Object.defineProperty(globalThis, "localStorage", { configurable: true, value: {
    getItem: key => key === "dat.report.open.mock_story_stage" ? "123456" : null,
  }});
  assert.equal(firstExample(items, ""), "mock_story_stage");
  assert.equal(shelfRows(items, true, "mock_story_care")[0].name, "mock_story_care");
});
