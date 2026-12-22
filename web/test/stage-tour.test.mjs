import assert from "node:assert/strict";
import test from "node:test";
import { firstVisit, readProgress, stageDocument, stageMonths, steps, tourKey } from "../src/stageTour.ts";

function storage(entries) {
  return { length: Object.keys(entries).length, key: i => Object.keys(entries)[i], getItem: k => entries[k] ?? null };
}

test("首次邀请只出现一次，老用户、草稿和旧引导偏好不受打扰", () => {
  assert.equal(firstVisit(storage({ "terminator.chat-floating": "false" })), true);
  for (const key of ["dat.report.open.foo", "dat.report.save.foo", "dat.edit.v1:foo", "dat.home.onboarding.open", "dat.home.shelf"]) {
    assert.equal(firstVisit(storage({ [key]: "0" })), false);
  }
  for (const state of ["offered", "skipped", "complete", "unknown"]) {
    const saved = storage({ [tourKey]: state });
    assert.equal(firstVisit(saved), false);
    assert.equal(readProgress(saved), undefined);
  }
  assert.equal(firstVisit({ getItem() { throw Error("blocked"); } }), false);
});

test("六段故事的每个操作都能续接，选择继续进入原步骤", () => {
  assert.deepEqual([...new Set(steps.map(s => s.part))], [1, 2, 3, 4, 5, 6]);
  assert.equal(new Set(steps.map(s => s.id)).size, steps.length);
  for (const step of steps) {
    const saved = storage({ [tourKey]: step.id });
    assert.equal(firstVisit(saved), false);
    assert.equal(readProgress(saved), step.id);
  }
});

const block = (metric, values) => ({ metric, data: { rows: values.map((actual, i) => ({ group: `2026-0${i+1}`, actual })) } });
const volume = block("stage_volume", [3120,4250,3610,5290,5680,4820]);
const occupancy = block("stage_quality", [68,82,73,85,79,88]);

test("体验简报带走六个月的数值与折线图，不执行脚本或请求外部资源", () => {
  const html = stageDocument(stageMonths(volume, occupancy));
  assert.equal(html.match(/<circle /g).length, 6);
  assert.match(html, /<polyline/);
  assert.match(html, /<td>5680<\/td><td>4820<\/td>/);
  assert.match(html, /<td>79%<\/td><td>88%<\/td>/);
  assert.doesNotMatch(html, /https?:|<script|<iframe/i);
});

test("不把变化、缺失或非数字的示例内容当作固定故事导出", () => {
  assert.throws(() => stageMonths(occupancy, volume));
  for (const value of [null, "<script>", Infinity, NaN]) {
    assert.throws(() => stageMonths(block("stage_volume", [value,2,3,4,5680,4820]), occupancy));
  }
  assert.throws(() => stageMonths(volume, block("stage_quality", [68,82,73,85,79,50])));
});
