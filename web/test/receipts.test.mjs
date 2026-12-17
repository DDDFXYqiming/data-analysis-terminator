import assert from "node:assert/strict";
import test from "node:test";
import { createProposalGuard, relevantReceipts, replyStatus, replyWarnings } from "../src/chat/receipts.ts";

test("重复请求仅保留原卡，审阅结束可再提，拒绝原样传回", () => {
  const submit = createProposalGuard();
  const pending = [];
  const read = () => pending;
  let seq = 0;
  const apply = () => { pending.push({ id: "op-" + ++seq }); };
  const op = { kind: "updateBlock", sectionId: "s", blockIndex: 2, patch: { title: "甲", rows: 3 } };
  assert.deepEqual(submit(op, read, () => "目标已变化"), { refusal: "目标已变化" });
  assert.equal(submit(op, read, apply), "op-1");
  const retry = { ...op, stepId: "new", summary: "重试", patch: { rows: 3, title: "甲" } };
  assert.match(submit(retry, read, apply).refusal, /未重复提交/);
  assert.equal(pending.length, 1);
  assert.equal(submit({ ...op, blockIndex: 3 }, read, apply), "op-2");
  assert.equal(submit({ ...op, patch: { title: "乙" } }, read, apply), "op-3");
  pending.shift();
  assert.equal(submit(retry, read, apply), "op-4");
});

test("按操作或工具调用取最新状态，优先保留当前块、待审及最近操作", () => {
  const receipt = (id, targetId, status) => ({ id, targetId, status, source: "ai" });
  const rows = [
    receipt("a", "focus:2", "待审"), receipt("b", "focus:2", "已应用"),
    receipt("b", "focus:2", "已撤销"), receipt("c", "another:1", "待审"),
    ...Array.from({ length: 45 }, (_, i) => receipt("other" + i, "unrelated:0", "已保存")),
  ];
  const visible = relevantReceipts(rows, new Map([["a", "step"], ["b", "step"]]), "focus", 2).slice(-30);
  assert.deepEqual(visible.filter(item => item.stepId === "step").map(item => item.status), ["已撤销"]);
  assert.ok(visible.some(item => item.id === "c"));
  assert.deepEqual(visible.slice(-4).map(item => item.id), ["other41", "other42", "other43", "other44"]);
});

test("查询、失败、历史与实际操作的状态互不混淆", () => {
  const report = (steps, historical = false) => replyStatus({ role: "assistant", status: "ok", steps, historical });
  assert.match(report([]), /仅文字回复/);
  assert.match(report([{ tool: "get_report_structure", state: "done" }]), /仅查询/);
  assert.match(report([{ tool: "update_block", state: "failed" }]), /未成功/);
  assert.match(report([{ tool: "update_block", state: "done" }], true), /未重放/);
  assert.equal(report([{ tool: "update_block", state: "done", operationId: "op" }]), "");
});

test("普通回复和思考档位不误报模型回退，回退和会话重建可同时提示", () => {
  const message = { model: "test/a", requestedModel: "test/a", thinkingLevel: "medium" };
  assert.deepEqual(replyWarnings(message), []);
  assert.deepEqual(replyWarnings({ restarted: true }), ["旧会话已回收，没有可恢复的已完成对话"]);
  assert.deepEqual(replyWarnings({ modelFallback: true }), ["实际用 其他模型"]);
  assert.deepEqual(replyWarnings({ ...message, model: "test/b", modelFallback: true, restarted: true }), [
    "实际用 test/b（请求的 test/a 不可用）", "旧会话已回收，没有可恢复的已完成对话",
  ]);
  assert.deepEqual(replyWarnings({ restarted: true, restoredTurns: 2 }), [
    "已接上最近 2 轮普通对话；临时试跑及待审操作不自动恢复",
  ]);
});
