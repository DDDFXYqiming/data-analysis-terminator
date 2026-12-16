import test from "node:test";
import assert from "node:assert/strict";
import { recordedNotice, sessionNotice } from "../session-notices.mjs";

test("retry notices carry bounded attempt metadata without error text", () => {
  assert.deepEqual(
    sessionNotice({ type: "auto_retry_start", attempt: 2, maxAttempts: 4, delayMs: 2300, errorMessage: "token=secret" }),
    { kind: "retry", state: "waiting", attempt: 2, maxAttempts: 4, delayMs: 2300 },
  );
  assert.deepEqual(
    sessionNotice({ type: "auto_retry_end", success: false, attempt: 4, finalError: "https://token@example" }),
    { kind: "retry", state: "exhausted", attempt: 4 },
  );
  assert.deepEqual(
    sessionNotice({ type: "auto_retry_end", success: true, attempt: 2 }),
    { kind: "retry", state: "recovered", attempt: 2 },
  );
});

test("history records settled outcomes instead of temporary progress", () => {
  assert.equal(recordedNotice({ kind: "retry", state: "waiting", attempt: 1, maxAttempts: 2, delayMs: 800 }), null);
  assert.equal(recordedNotice({ kind: "compact", state: "running", reason: "threshold" }), null);
  assert.deepEqual(
    recordedNotice({ kind: "retry", state: "recovered", attempt: 1 }),
    { kind: "retry", state: "recovered", attempt: 1 },
  );
});

test("compaction distinguishes completion, cancellation and failure", () => {
  assert.deepEqual(
    sessionNotice({ type: "compaction_start", reason: "overflow" }),
    { kind: "compact", state: "running", reason: "overflow" },
  );
  assert.deepEqual(
    sessionNotice({ type: "compaction_end", reason: "threshold", result: { summary: "secret" }, aborted: false, willRetry: false }),
    { kind: "compact", state: "done", reason: "threshold", willRetry: false },
  );
  assert.deepEqual(
    sessionNotice({ type: "compaction_end", reason: "threshold", result: undefined, aborted: true, willRetry: false }),
    { kind: "compact", state: "stopped", reason: "threshold", willRetry: false },
  );
  assert.deepEqual(
    sessionNotice({ type: "compaction_end", reason: "overflow", result: undefined, aborted: false, willRetry: true, errorMessage: "secret" }),
    { kind: "compact", state: "failed", reason: "overflow", willRetry: true },
  );
  assert.equal(sessionNotice({ type: "message_update" }), null);
});
