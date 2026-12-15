import assert from "node:assert/strict";
import test from "node:test";
import { chatWithAIStream, fetchChatHistory } from "../src/api.ts";
import { finalNotices, settleNotices } from "../src/chat/notices.ts";
import { emptyChat, reduceChat, replyDetails } from "../src/chat/state.ts";

const waiting = { kind: "retry", state: "waiting", attempt: 1 };
const recovered = { kind: "retry", state: "recovered", attempt: 1 };
const compressed = { kind: "compact", state: "done", reason: "threshold", willRetry: false };
const receipt = { status: "not_attached", reason: "expired" };
const complete = {
  done: true, model: "demo/actual", requested_model: "demo/selected", model_fallback: true,
  thinking_level: "medium", restarted: true, trialReceipt: receipt, content: "收到",
};

async function deliver(t, events, history = []) {
  const original = globalThis.fetch;
  t.after(() => { globalThis.fetch = original; });
  globalThis.fetch = async url => {
    if (url.startsWith("/api/chat/history?")) return Response.json({ messages: history });
    assert.equal(url, "/api/chat/stream");
    const bytes = new TextEncoder().encode(events.map(e => JSON.stringify(e) + "\n").join(""));
    return new Response(new ReadableStream({
      start(controller) {
        for (let i = 0; i < bytes.length; i += 7) controller.enqueue(bytes.slice(i, i + 7));
        controller.close();
      },
    }));
  };
  let final;
  const notices = [];
  const errors = [];
  await chatWithAIStream({ conversationId: "demo", text: "核对回复" }, {
    onDone: value => { final = value; },
    onNotice: value => notices.push(value),
    onError: reason => errors.push(reason),
  });
  assert.deepEqual(errors, []);
  assert.ok(final);
  return { final, details: replyDetails(final, notices) };
}

test("结束回执优先，刷新后保留同一组模型、会话和压缩状态", async t => {
  const facts = {
    model: "demo/actual", requestedModel: "demo/selected", modelFallback: true,
    thinkingLevel: "medium", restarted: true, notices: [recovered, compressed],
  };
  const events = [{ notice: waiting }, { ...complete, notices: [recovered, compressed] }];
  const { final, details } = await deliver(t, events, [{ role: "assistant", ...facts }]);
  assert.equal(final.content, "收到");
  assert.deepEqual(final.trialReceipt, receipt);
  assert.deepEqual(details, facts);
  const pending = { id: "a", role: "assistant", content: "收", status: "pending" };
  const reply = message => ({ type: "reply", conversation: "demo", message });
  const live = reduceChat(reduceChat(emptyChat("demo"), reply(pending)), reply({
    ...pending, content: final.content, status: "ok", ...details,
  }));
  assert.equal(live.messages.length, 1);
  const [stored] = await fetchChatHistory("demo", "library");
  assert.deepEqual(replyDetails(live.messages[0]), replyDetails(stored));
});

test("明确的空列表不会退回到进度事件", async t => {
  const { details } = await deliver(t, [{ notice: recovered }, { ...complete, notices: [] }]);
  assert.deepEqual(details.notices, []);
});

test("旧服务不返回终态列表时仅保留已完成的事件", async t => {
  const { details } = await deliver(t, [{ notice: recovered }, { notice: waiting }, complete]);
  assert.deepEqual(details.notices, [recovered]);
});

test("无效和进行中的状态不会进入最终回复或历史气泡", async t => {
  const notices = [null, {}, waiting, { ...compressed, state: "running" }, { ...recovered, attempt: "a" },
    { ...compressed, reason: ["manual"] }, { ...recovered, state: ["stopped"] }, compressed];
  const { details } = await deliver(t, [{ ...complete, notices }], [{ notices }, { notices: {} }]);
  assert.deepEqual(details.notices, [compressed]);
  const [first, second] = await fetchChatHistory("demo", "library");
  assert.deepEqual(first.notices, [compressed]);
  assert.equal(second.notices, undefined);
});

test("断流保留已知终态，主动停止才把进行中状态标记为停止", () => {
  const running = { kind: "compact", state: "running", reason: "manual" };
  const progress = [compressed, waiting, running];
  assert.deepEqual(finalNotices(progress), [compressed]);
  assert.deepEqual(settleNotices(progress), [compressed, { ...waiting, state: "stopped" }, { ...running, state: "stopped" }]);
});

test("普通回答不显示降级、会话重建或压缩状态", async t => {
  const { final, details } = await deliver(t, [{ done: true, content: "正常" }]);
  assert.equal(details.modelFallback, false);
  assert.equal(details.requestedModel, null);
  assert.equal(details.restarted, false);
  assert.equal(final.notices, undefined);
  assert.deepEqual(details.notices, []);
});
