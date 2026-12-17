import test from "node:test";
import assert from "node:assert/strict";
import { resolveModel, createModelRuntime, compactionBudget, DEFAULT_CONTEXT_WINDOW } from "../model-selection.mjs";

test("Pi gets the configured model context and keeps bounded room for reasoning and summary", async () => {
  const body = { model: "fixture-local", protocol: "openai-chat", modelToken: "A".repeat(43) };
  assert.equal(resolveModel(body).contextWindow, DEFAULT_CONTEXT_WINDOW);
  for (const bad of [8191, 2000001, "8192", 9000.5]) {
    assert.throws(() => resolveModel({ ...body, contextWindow: bad }), /上下文上限无效/);
  }
  const picked = resolveModel({ ...body, contextWindow: 8192 });
  const { model } = await createModelRuntime(picked, "http://127.0.0.1:1");
  assert.equal(model.contextWindow, 8192);
  assert.equal(model.maxTokens, 2048);
  const budget = compactionBudget(8192);
  assert.equal(budget.enabled, true);
  assert.ok(budget.keepRecentTokens + budget.reserveTokens <= 8192 * 0.6);
  assert.deepEqual(compactionBudget(DEFAULT_CONTEXT_WINDOW), { enabled: true, reserveTokens: 16384, keepRecentTokens: 20000 });
});
