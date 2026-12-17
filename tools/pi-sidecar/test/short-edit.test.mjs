import assert from "node:assert/strict";
import test from "node:test";
import { bindShortEdit, resolveColumns, resolveMetric, resolveShortTarget, sealShortEdit, shortEditPrompt } from "../short-edit.mjs";

const draft = [{ id: "ch", sections: [{ id: "sec", blocks: [{ type: "table", metric: "old", config: {} }] }] }];
const raw = {
  version: 1,
  profile: "demo",
  draftId: "draft-1",
  draftFingerprint: "f",
  selected: "b1",
  blocks: [{
    ref: "b1", sectionId: "sec", sectionTitle: "小节", blockIndex: 1, blockIdentity: "block-1",
    blockType: "table", metric: "old", title: "表", fieldFingerprint: "x",
    columns: [{ ref: "c1", key: "a", label: "甲", numeric: true, value: { key: "a", label: "甲", numeric: true } }],
  }],
  metrics: [{ ref: "m2", id: "metric.real", label: "真实指标" }],
};

test("短引用只解析成受控真实对象", () => {
  const sealed = sealShortEdit(raw, draft, { profile: "demo", conversationId: "c", turnId: "t" });
  const bound = bindShortEdit(sealed, { profile: "demo", conversationId: "c", turnId: "t", draft });
  assert.equal(resolveMetric(bound, "m2"), "metric.real");
  assert.equal(resolveShortTarget(bound, "b1").sectionId, "sec");
  assert.equal(resolveShortTarget(bound, "selected").ref, "b1");
  assert.deepEqual(resolveColumns(bound, "b1", ["c1"]), [{ key: "a", label: "甲", numeric: true }]);
  assert.match(shortEditPrompt(bound), /工具专用短参数（不是给用户的选单）/);
  assert.match(shortEditPrompt(bound), /明确要改表格或图表标题时用 set_block_title_short/);
  assert.match(shortEditPrompt(bound), /b1 =/);
  assert.doesNotMatch(shortEditPrompt(bound), /metric\.real/);
});

test("跨轮、换档案、重复列和跨块列都拒绝", () => {
  const sealed = sealShortEdit(raw, draft, { profile: "demo", conversationId: "c", turnId: "t" });
  assert.throws(() => bindShortEdit(sealed, { profile: "demo", conversationId: "c", turnId: "next", draft }), /已过期/);
  assert.throws(() => bindShortEdit(sealed, { profile: "other", conversationId: "c", turnId: "t", draft }), /已过期/);
  const bound = bindShortEdit(sealed, { profile: "demo", conversationId: "c", turnId: "t", draft });
  assert.throws(() => resolveColumns(bound, "b1", ["c1", "c1"]), /不重复/);
  assert.throws(() => resolveColumns(bound, "b1", ["c2"]), /不存在/);
  assert.equal(bound.blocks[0].blockType, "table");
});
