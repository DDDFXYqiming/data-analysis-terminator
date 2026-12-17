import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

const appearance = readFileSync(new URL("../src/appearance.css", import.meta.url), "utf8");
const rules = selector => {
  const marker = selector + " {";
  const start = appearance.indexOf(marker);
  assert.ok(start >= 0, selector);
  return appearance.slice(start + marker.length, appearance.indexOf("}", start));
};

test("本节速览在画布的所有状态只使用外层卡片高亮", () => {
  const hover = rules(".app-shell .report-sheet .block-card:not(.selected):hover");
  assert.match(hover, /background-color:\s*color-mix\(/);
  const card = rules(".app-shell .report-sheet .block-card.selected");
  assert.match(card, /background-image:\s*linear-gradient\(/);
  assert.match(card, /box-shadow:\s*var\(--sheet-shadow\)/);
  const selector = ".app-shell .report-sheet .block-card :where(.findings-box)";
  assert.deepEqual(rules(selector).trim().split(/;\s*/).filter(Boolean),
    ["background-color: transparent", "border-color: transparent"]);
  assert.deepEqual(appearance.split("\n").filter(line => line.includes(".findings-box")), [selector + " {"]);
});
