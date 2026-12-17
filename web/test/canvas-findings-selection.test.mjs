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

test("选中的画布块接管发现容器表面，不改全局高亮或非选中容器", () => {
  const card = rules(".app-shell .report-sheet .block-card.selected");
  assert.match(card, /background-image:\s*linear-gradient\(/);
  assert.match(card, /box-shadow:\s*var\(--sheet-shadow\)/);
  const selector = ".app-shell .report-sheet .block-card.selected :where(.findings-box)";
  assert.deepEqual(rules(selector).trim().split(/;\s*/).filter(Boolean),
    ["background-color: transparent", "border-color: transparent"]);
  assert.deepEqual(appearance.split("\n").filter(line => line.includes(".findings-box")), [selector + " {"]);
});
