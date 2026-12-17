import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { displayAlert, displayLabel, displayLink, displayRule, parseNumberPattern } from "../src/numberDisplay.ts";

test("浏览器与文档按共同样例保持比例、百分点、缺失和零", () => {
  const cases = JSON.parse(readFileSync(new URL("../../tests/fixtures/number_display_561.json", import.meta.url)));
  for (const sample of cases) assert.equal(displayLabel(sample.value, sample.rule, sample.legacy), sample.text);
  assert.equal(displayAlert(0, { alert_below: 2 }), true);
  assert.equal(displayAlert(null, { alert_below: 2 }), false);
  assert.equal(displayLink("https://example.org/a", { kind: "link" }), "https://example.org/a");
  assert.equal(displayLink("javascript:alert(1)", { kind: "link" }), undefined);
  assert.equal(parseNumberPattern("0;@;<content>"), undefined);
});

test("列覆盖优先，能选择明确跳过指标而用全局，无设置不迁移", () => {
  const p = { global: { digits: 2 }, metrics: { a: { digits: 3 } } };
  assert.deepEqual(displayRule(p, "a", { digits: 0 }), { source: "column", rule: { digits: 0 } });
  assert.deepEqual(displayRule(p, "a"), { source: "metric", rule: { digits: 3 } });
  assert.deepEqual(displayRule(p, "a", { source: "global" }), { source: "global", rule: { digits: 2 } });
  assert.deepEqual(displayRule(p, "b"), { source: "global", rule: { digits: 2 } });
  assert.deepEqual(displayRule({}, "a"), { source: "legacy" });
});
