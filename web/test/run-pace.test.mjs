import assert from "node:assert/strict";
import test from "node:test";
import { runPace, remainingLabel } from "../src/runPace.ts";

const job = { status:"running", profile:"a", stage:"query", progress:9, startedAt:0, updatedAt:0 };

test("long batches drift within bounds without inventing time estimates", () => {
  const result = runPace(job, 260, {profile:"b", estimatedSeconds:90});
  assert.ok(result.percent > 9 && result.percent <= 14);
  assert.equal(remainingLabel(result.range), "");
  assert.equal(runPace({...job, progress:100}, 100).percent, 99);
  assert.equal(runPace({...job, status:"done"}, 100).percent, 100);
});

test("remaining time converges and stops counting past the reference", () => {
  const stats = {profile:"a", estimatedSeconds:300};
  const prev = runPace(job, 180, stats);
  const metrics = {...job, stage:"metrics", progress:65, done:84, total:100};
  const next = runPace(metrics, 190, stats, prev);
  assert.ok(next.percent >= 65 && next.percent <= 65.6);
  assert.ok(next.range[1] <= prev.range[1]);
  assert.match(remainingLabel(runPace(job, 301, stats).range), /超出/);
});
