import assert from "node:assert/strict";
import test from "node:test";
import { ApiError, readWhenBackendReady } from "../src/api.ts";

test("temporary startup failures retry just the opening read", async () => {
  const responses = [new ApiError(502, "gateway"), new TypeError("network"), new ApiError(503, "starting"), 27];
  let waits = 0;
  const result = await readWhenBackendReady(async () => {
    const next = responses.shift();
    if (next instanceof Error) throw next;
    return next;
  }, new AbortController().signal, () => waits++, [1, 1, 1]);
  assert.equal(result, 27);
  assert.equal(waits, 3);
});

test("not-found and configuration errors are not treated as backend startup", async () => {
  for (const status of [400, 404, 422, 500]) {
    let reads = 0;
    const problem = new ApiError(status, "configuration");
    await assert.rejects(readWhenBackendReady(async () => { reads++; throw problem; },
      new AbortController().signal, undefined, [1, 1]), error => error === problem);
    assert.equal(reads, 1);
  }
});

test("retry budget and switching profile stop stale reads", async () => {
  let reads = 0;
  const problem = new ApiError(504, "timeout");
  const read = async () => { reads++; throw problem; };
  await assert.rejects(readWhenBackendReady(read, new AbortController().signal, undefined, [1, 1]),
    error => error === problem);
  assert.equal(reads, 3);

  const ctrl = new AbortController();
  const next = readWhenBackendReady(read, ctrl.signal, () => setTimeout(() => ctrl.abort(), 0), [1000]);
  await assert.rejects(next, { name: "AbortError" });
  assert.equal(reads, 4);
});
