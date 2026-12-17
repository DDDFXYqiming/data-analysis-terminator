import assert from "node:assert/strict";
import test from "node:test";
import { FOLLOW_UP_ID, pendingFollowUps } from "../pending-follow-ups.mjs";
import { registerContext } from "../turn-context.mjs";

test("retracting an item does not reorder or re-enqueue any survivor", () => {
  const queue = pendingFollowUps();
  const first = queue.push("保留第一条");
  const removed = queue.push("撤回中间一条");
  const last = queue.push("保留最后一条");
  assert.match(removed.id, FOLLOW_UP_ID);
  assert.equal(queue.withdraw(removed.id), true);
  assert.equal(queue.withdraw(removed.id), false);
  assert.deepEqual(queue.snapshot().followUpIds, [first.id, last.id]);
  assert.deepEqual(queue.claim(), first);
  assert.equal(queue.snapshot().delivering, first.text);
  assert.equal(queue.withdraw(first.id), false);
  queue.delivered();
  assert.deepEqual(queue.claim(), last);
  queue.push("仅限尚未投递");
  queue.clear();
  assert.equal(queue.withdraw(last.id), false);
  assert.equal(queue.claim(), null);
});

test("the follow-up provider projection keeps old text but never re-sends old image parts", () => {
  const handlers = new Map();
  const ref = { decisions: new Map(), queuedFollowUp: false };
  registerContext({ on: (name, handler) => handlers.set(name, handler) }, ref);
  const first = { role: "user", content: [{ type: "text", text: "首轮" }, { type: "image", mimeType: "image/png", data: "fiction" }] };
  const second = { role: "user", content: "纯文本追问" };
  assert.deepEqual(handlers.get("context")({ messages: [first] }).messages, [first]);
  ref.queuedFollowUp = true;
  const projected = handlers.get("context")({ messages: [first, second] }).messages;
  assert.deepEqual(projected, [{ ...first, content: [first.content[0]] }, second]);
  assert.equal(first.content.length, 2);
});
