import assert from "node:assert/strict";
import test from "node:test";
import { emptyChat, reduceChat } from "../src/chat/state.ts";
import { conversationFor, rememberTask, unfinishedTask, recoverTask, retryRequest } from "../src/chat/task.ts";

const user = { id: "u1", role: "user", content: "  补一章\n保留原稿。", reference: "section:a" };
const answer = { id: "a1", role: "assistant", content: "答复" };
const step = { stepId: "tool-1", tool: "list_metrics", state: "running" };
const send = { type: "send", message: user };
const run = { type: "step", conversation: "a", step };
const reply = { type: "reply", conversation: "a", message: answer };
const finish = { type: "finish", conversation: "a", stopped: false };
const chat = (...events) => events.reduce(reduceChat, emptyChat("a"));

test("工具回执归入当前回复，下一问只清空本轮进度", () => {
  const done = { ...run, step: { ...step, state: "done", ms: 32 } };
  const receipt = { type: "receipt", conversation: "a", stepId: step.stepId, operationId: "accept" };
  const state = chat(send, run, receipt, done, reply, finish);
  assert.deepEqual(state.messages[1].steps, [{ ...done.step, operationId: "accept" }]);
  assert.equal(state.messages[0].steps, undefined);
  assert.equal(state.busy, false);
  assert.deepEqual(state.steps, []);
  const next = reduceChat(state, { ...send, message: { ...user, id: "u2" } });
  assert.equal(next.messages[1], state.messages[1]);
  assert.deepEqual(next.steps, []);
});

test("缺回复时不会将工具步骤挂到用户或上一次回复，空步骤不生成折叠项", () => {
  const state = chat(send, reply, finish, send, run, finish);
  assert.equal(state.messages.length, 3);
  assert.ok(state.messages.every(message => message.steps === undefined));
  assert.deepEqual(state.steps, []);
});

test("停止和异常收尾只改尚未完成的步骤", () => {
  for (const stopped of [true, false]) {
    const failure = { ...step, stepId: "tool-2", state: "failed", error: "无匹配项" };
    const state = chat(send, run, { ...run, step: failure }, reply, { ...finish, stopped });
    assert.deepEqual(state.messages[1].steps, [{ ...step, state: stopped ? "stopped" : "failed" }, failure]);
  }
});

test("旧会话的流式事件和迟到的历史不能覆盖新消息", () => {
  const hydrate = { type: "hydrate", conversation: "a", messages: [user, answer] };
  assert.deepEqual(chat(hydrate).messages, [user, answer]);
  assert.deepEqual(chat(send, hydrate).messages, [user]);
  const state = chat(send, run, { type: "reset", conversation: "b" }, hydrate, run, reply, finish);
  assert.deepEqual(state, emptyChat("b"));
});

test("刷新保留同一档案的会话和中断任务，切换档案互不干扰，重置清空旧任务", (t) => {
  const storage = new Map();
  const original = Object.getOwnPropertyDescriptor(globalThis, "sessionStorage");
  Object.defineProperty(globalThis, "sessionStorage", {
    configurable: true,
    value: { getItem: k => storage.get(k) ?? null, setItem: (k, v) => storage.set(k, v), removeItem: k => storage.delete(k) },
  });
  t.after(() => {
    if (original) Object.defineProperty(globalThis, "sessionStorage", original);
    else delete globalThis.sessionStorage;
  });
  const a = conversationFor("图书馆");
  const b = conversationFor("咖啡馆");
  assert.notEqual(a, b);
  const task = {
    conversation: a, at: Date.now(), phase: "stopped", reference: "block-1",
    text: user.content, referenceLabel: "选中块", completed: 1, proposed: 0,
  };
  rememberTask("图书馆", task);
  assert.equal(conversationFor("图书馆"), a);
  assert.equal(unfinishedTask("咖啡馆", b), undefined);
  const rows = [{ ...user, referenceLabel: task.referenceLabel }];
  recoverTask(rows, unfinishedTask("图书馆", a));
  assert.equal(rows.length, 2);
  assert.equal(rows[0].reference, "expired");
  assert.equal(rows[1].status, "stopped");
  assert.notEqual(conversationFor("图书馆", true), a);
  assert.equal(unfinishedTask("图书馆", a), undefined);
  assert.equal(conversationFor("咖啡馆"), b);
});

test("重试保留原文和引用目标，不自动附上旧试跑凭据", () => {
  assert.deepEqual(retryRequest({ ...user, trialId: "old" }), { text: user.content, reference: user.reference });
  assert.equal(retryRequest({ ...user, reference: undefined }).reference, "none");
  assert.equal(retryRequest(user, true), undefined);
  assert.equal(retryRequest(answer), undefined);
  assert.equal(retryRequest(undefined), undefined);
});

test("阶段帧不倒退，同名不同调用不串线", () => {
  const first = { type: "step", conversation: "a", step: { stepId: "tool-a", tool: "propose_ledger", state: "running", stage: "metric", summary: "读取指标定义" } };
  const second = { type: "step", conversation: "a", step: { stepId: "tool-b", tool: "propose_ledger", state: "running", stage: "validate", summary: "核对工作表与列" } };
  const done = { type: "step", conversation: "a", step: { stepId: "tool-a", tool: "propose_ledger", state: "done", stage: "review", summary: "准备待审建议" } };
  const late = { type: "step", conversation: "a", step: { stepId: "tool-a", tool: "propose_ledger", state: "running", stage: "metric", summary: "读取指标定义" } };
  const doneB = { type: "step", conversation: "a", step: { ...second.step, state: "done", stage: "review", summary: "准备待审建议" } };
  const state = chat(send, first, second, done, late, done, doneB, reply, finish);
  assert.deepEqual(state.messages[1].steps.map(item => [item.stepId, item.state, item.stage]), [
    ["tool-a", "done", "review"],
    ["tool-b", "done", "review"],
  ]);
});
