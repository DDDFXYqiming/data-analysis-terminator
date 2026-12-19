import assert from "node:assert/strict";
import test from "node:test";
import { matchesMetricWrite } from "../src/editorRecovery.ts";

const session = { base: "body-v1", token: "local-draft" };
const copy = { base: session.base, at: 10, changes: { body: { structure: { titles: { "sec:ch:1": "still edited" } } } } };
const draft = { token: session.token, copy };
const receipt = { before: session.base, after: "body-v1+metric" };

test("same-window metric receipt can advance an active body draft", () => {
  assert.equal(matchesMetricWrite(session, draft, receipt, receipt.after), true);
  assert.equal(matchesMetricWrite(session, { ...draft, copy: null }, receipt, receipt.after), true);
});

test("a remote write, another tab's checkpoint, or a missing receipt cannot advance the draft", () => {
  assert.equal(matchesMetricWrite(session, draft, null, receipt.after), false);
  assert.equal(matchesMetricWrite(session, draft, { ...receipt, before: "foreign" }, receipt.after), false);
  assert.equal(matchesMetricWrite(session, draft, receipt, "changed-after-write"), false);
  assert.equal(matchesMetricWrite(session, { ...draft, token: "another-tab" }, receipt, receipt.after), false);
  assert.equal(matchesMetricWrite(session, { ...draft, copy: { ...copy, base: "foreign" } }, receipt, receipt.after), false);
});
