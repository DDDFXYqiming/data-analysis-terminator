import assert from "node:assert/strict";
import test from "node:test";
import { blockId, patchBlock, reduceSelection } from "../src/selection.ts";
import { paneLayout } from "../src/paneLayout.ts";

const table = () => ({ type: "table", metric: "count", config: { title: "同名" }, data: null });
const initial = { section: "a", selections: new Map(), panel: "inspector-empty", floatingChatOpen: false };
const select = (state, id, index) => reduceSelection(state, { type: "select", id, index, inspect: true });

test("选中过块或没有选中时，关闭添加、属性和对话面板一次即收起", () => {
  for (const state of [initial, select(initial, "a", 1)]) {
    for (const panel of ["picker", "inspector", "chat"]) {
      const opened = reduceSelection(state, panel === "chat" ? { type: "chat", placement: "docked" } : { type: "panel", panel });
      const closed = reduceSelection(opened, { type: "closePanel" });
      assert.equal(closed.panel, "inspector-empty");
      assert.equal(paneLayout({ view: "editor", editorTab: "body", rightPane: closed.panel, manual: true, hasSection: true }).expanded, false);
      assert.deepEqual(closed.selections, state.selections);
    }
  }
});

test("复制后撤销不能把原来第二张表误选成刚消失的副本，重做也不猜测选区", () => {
  const first = table(), next = table(), copy = table();
  const sections = [{ id: "a", blocks: [first, next] }];
  const draft = { a: [first, copy, next] };
  const selected = select(initial, "a", 1);
  const undone = reduceSelection(selected, { type: "restore", sections, before: draft, after: {} });
  assert.equal(undone.selections.has("a"), false);
  const redone = reduceSelection(undone, { type: "restore", sections, before: {}, after: draft });
  assert.equal(redone.selections.has("a"), false);
});

test("同指标同标题的块重排、修改、跨小节撤销时按身份定位", () => {
  const a = table(), b = table(), c = table(), d = table();
  const sections = [{ id: "a", blocks: [a, b] }, { id: "b", blocks: [c, d] }];
  const state = select(select(initial, "a", 1), "b", 0);
  const changed = patchBlock(b, { config: { title: "新标题" } });
  assert.equal(blockId(changed), blockId(b));
  const after = { a: [changed, a], b: [d, c] };
  const moved = reduceSelection(state, { type: "restore", sections, before: {}, after });
  assert.deepEqual([...moved.selections], [["a", 0], ["b", 1]]);
  assert.equal(moved.section, "b");
  assert.deepEqual(reduceSelection(moved, { type: "restore", sections, before: after, after: {} }), state);
});

test("撤销新增小节时移除它的选区，保留其他小节与当前对话", () => {
  const state = select(select({ ...initial, panel: "chat" }, "a", 0), "added", 0);
  const a = table();
  const next = reduceSelection(state, { type: "restore", sections: [{ id: "a", blocks: [a] }],
    before: { added: [table()] }, after: {} });
  assert.deepEqual([...next.selections], [["a", 0]]);
  assert.equal(next.section, "a");
  assert.equal(next.panel, "chat");
});

test("浮动、属性切换和关闭彼此独立，收回恢复停靠标签的互斥", () => {
  const chat = (state, placement) => reduceSelection(state, { type: "chat", placement });
  const docked = chat(initial, "docked");
  assert.equal(select(docked, "a", 3).panel, "chat");
  const floating = chat(docked, "floating");
  assert.equal(floating.panel, "inspector-empty");
  const inspecting = select(floating, "a", 3);
  const another = select(inspecting, "b", 1);
  assert.equal(another.panel, "inspector");
  assert.equal(another.floatingChatOpen, true);
  const closedRight = reduceSelection(another, { type: "closePanel" });
  assert.equal(closedRight.floatingChatOpen, true);
  assert.equal(closedRight.panel, "inspector-empty");
  assert.equal(chat(another, "closed").panel, "inspector");
  assert.equal(chat(another, "closed").floatingChatOpen, false);
  const redocked = chat(another, "docked");
  assert.equal(redocked.panel, "chat");
  assert.equal(redocked.floatingChatOpen, false);
  assert.deepEqual(redocked.selections, another.selections);
});
