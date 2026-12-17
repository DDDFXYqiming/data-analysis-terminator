import test from "node:test";
import assert from "node:assert/strict";
import { reverseOffset } from "../src/transitionTiming.ts";

test("反向切换在同一条扫描线上继续，连续反转仍保持位置", () => {
  for (const duration of [480, 400]) {
    const back = duration === 480 ? 400 : 480;
    for (let elapsed = 0; elapsed <= duration; elapsed++) {
      const offset = reverseOffset({ localTime: elapsed, delay: 0, duration });
      assert.ok(Math.abs(1 - offset - elapsed / duration) < 1e-10);
      for (const extra of [0, 1, 16, 50, 200, 400]) {
        const again = reverseOffset({ localTime: extra, delay: -offset * back, duration: back });
        assert.ok(Math.abs(again - Math.max(0, elapsed / duration - extra / back)) < 1e-10);
      }
    }
  }
});

test("没有正在运行的动画时从起点播放", () => {
  assert.equal(reverseOffset(undefined), 0);
  assert.equal(reverseOffset({ localTime: null, delay: 0, duration: 480 }), 0);
  assert.equal(reverseOffset({ localTime: 5, delay: 0, duration: 0 }), 0);
  assert.equal(reverseOffset({ localTime: 500, delay: 0, duration: 480 }), 0);
});
