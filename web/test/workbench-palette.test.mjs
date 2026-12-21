import test from "node:test";
import assert from "node:assert/strict";
import { skins, reportPalette, cssVars } from "../src/palette.ts";

function linear(hex) {
  return hex.slice(1).match(/../g).map(pair => {
    const n = parseInt(pair, 16) / 255;
    return n <= 0.04045 ? n / 12.92 : ((n + 0.055) / 1.055) ** 2.4;
  });
}

function contrast(fg, bg) {
  const luminance = ([r, g, b]) => 0.2126 * r + 0.7152 * g + 0.0722 * b + 0.05;
  const a = luminance(linear(fg)), b = luminance(linear(bg));
  return Math.max(a, b) / Math.min(a, b);
}

function chroma(hex) {
  const [r, g, b] = linear(hex);
  const l = Math.cbrt(0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b);
  const m = Math.cbrt(0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b);
  const s = Math.cbrt(0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b);
  return Math.hypot(1.9779984951 * l - 2.428592205 * m + 0.4505937099 * s,
    0.0259040371 * l + 0.7827717662 * m - 0.808675766 * s);
}

for (const [name, p] of Object.entries(skins)) test(name + " 普通交互与页首底色的彩度和对比度", () => {
  const backgrounds = [p.canvas, p.surface, p.surfaceSunken, p.selection, p.mist];
  for (const bg of backgrounds) {
    assert.ok(chroma(bg) <= (bg === p.selection ? 0.045 : 0.025), bg);
    for (const fg of [p.ink, p.inkSecondary, p.inkTertiary, p.inkMuted, p.primary, p.primaryDeep, p.inkDeep]) {
      assert.ok(chroma(fg) <= 0.10, fg);
      assert.ok(contrast(fg, bg) >= 4.5, fg + " / " + bg);
    }
    for (const edge of [p.controlEdge, cssVars(name)["--focus"]]) {
      assert.ok(contrast(edge, bg) >= 3, edge + " / " + bg);
    }
  }
  for (const status of [p.danger, p.dangerDeep, p.warn, p.teal]) {
    assert.ok(contrast(status, p.canvas) >= 4.5);
  }
});

test("工作台换色不改变原有报告图表的默认色", () => {
  const vars = cssVars();
  assert.equal(vars["--primary"], "#265e82");
  assert.equal(vars["--primary-deep"], "#204f70");
  assert.equal(vars["--selection"], "#dceffc");
  assert.equal(vars["--mist"], "#ecf7ff");
  assert.equal(vars["--report-primary"], "#6056ff");
  assert.equal(vars["--report-primary-deep"], "#3b32f9");
  assert.equal(reportPalette.inkTertiary, "#868a97");
});

test("三套工作台保持浅色，切换皮肤不会改变报告系列颜色", () => {
  const defaults = cssVars("sky");
  for (const skin of Object.keys(skins)) {
    const vars = cssVars(skin);
    assert.equal(vars["--canvas"], "#ffffff");
    for (const name of ["--surface", "--surface-sunken", "--selection"]) {
      assert.ok(contrast(vars[name], "#ffffff") < 1.35, `${skin} ${name}`);
    }
    for (const key of Object.keys(defaults).filter(key => key.startsWith("--report-"))) {
      assert.equal(vars[key], defaults[key]);
    }
    assert.equal(vars["--muted-foreground"], skins[skin].inkTertiary);
    assert.equal(vars["--border"], skins[skin].hairline);
  }
});
