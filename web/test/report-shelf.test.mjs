import assert from "node:assert/strict";
import test from "node:test";
import { firstExample, readShelfPreferences, saveShelfPreferences, shelfLayout, shelfRows } from "../src/reportShelf.ts";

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
  storage(t, { "dat.report.open.mock_story_stage": "123456" });
  assert.equal(firstExample(items, ""), "mock_story_stage");
  assert.equal(shelfRows(items, true, "mock_story_care")[0].name, "mock_story_care");
});

const versions = [10, 2, 1].map(n => ({ name: `r${n}`, description: `报告 ${n}` }));
const ids = rows => rows.map(p => p.name);

function storage(t, entries = {}) {
  const original = Object.getOwnPropertyDescriptor(globalThis, "localStorage");
  t.after(() => original ? Object.defineProperty(globalThis, "localStorage", original) : delete globalThis.localStorage);
  Object.defineProperty(globalThis, "localStorage", { configurable: true, value: {
    getItem: key => entries[key] ?? null,
    setItem: (key, value) => { entries[key] = value; },
  }});
}

test("名称排序按数字排版本，同名用标识区分，不改原列表和示例顺序", () => {
  assert.deepEqual(ids(shelfRows(versions, false, "r10", "", "asc")), ["r1", "r2", "r10"]);
  assert.deepEqual(ids(shelfRows(versions, false, "r1", "", "desc")), ["r10", "r2", "r1"]);
  const duplicates = versions.map(p => ({ ...p, description: "同名" }));
  assert.deepEqual(ids(shelfRows(duplicates, false, "", "同名", "asc")), ["r1", "r2", "r10"]);
  assert.deepEqual(ids(versions), ["r10", "r2", "r1"]);
  assert.deepEqual(ids(shelfRows(items, true, "mock_story_stage", "", "desc")), ["mock_story_stage", "mock_story_care"]);
});

test("最近保存使用本机保存时间，草稿优先保留组内最近访问顺序", t => {
  storage(t, { "dat.report.save.r2": "1400", "dat.report.save.r1": "1800", "dat.report.open.r2": "2000" });
  assert.deepEqual(ids(shelfRows(versions, false, "r10", "", "saved")), ["r1", "r2", "r10"]);
  const drafts = shelfRows(versions, false, "r10", "", "drafts", name => name !== "r10");
  assert.deepEqual(ids(drafts), ["r2", "r1", "r10"]);
  assert.deepEqual(drafts.map(p => p.hasDraft), [true, true, false]);
});

test("本机记忆排序和密度，遇到损坏或未知偏好时回到默认值", t => {
  const entries = { "dat.home.shelf": "{" };
  storage(t, entries);
  const defaults = { order: "opened", compact: false };
  assert.deepEqual(readShelfPreferences(), defaults);
  entries["dat.home.shelf"] = JSON.stringify({ order: "constructor", compact: true });
  assert.deepEqual(readShelfPreferences(), defaults);
  const prefs = { order: "drafts", compact: true };
  saveShelfPreferences(prefs);
  assert.deepEqual(readShelfPreferences(), prefs);
});

test("同一高度下，舒展显示 18 份，紧凑放下 25 份，示例始终放下 9 幅插画", () => {
  const left = shelfLayout(543, 3, 25, false, false);
  assert.equal(left.visible * left.columns, 18);
  assert.equal(left.last, 3);
  assert.equal(shelfLayout(543, 3, 25, false, true).last, 0);
  assert.equal(shelfLayout(543, 1, 9, true, false).visible, 9);
  assert.equal(shelfLayout(543, 3, 100, false, false).last, 28);
});

test("矮屏按整行翻动，放得下的末行不单独翻屏", () => {
  for (const h of [160, 370, 419, 451, 512, 678, 810]) {
    const layout = shelfLayout(h, 1, 9, true, false);
    assert.ok(Math.abs(layout.visible * layout.step - h) < 0.001);
    assert.ok(layout.step >= 50);
    assert.equal(layout.last + layout.visible, 9);
  }
  assert.equal(shelfLayout(520, 3, 21, false, false).last, 0);
});
