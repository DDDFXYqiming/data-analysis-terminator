import assert from "node:assert/strict";
import test from "node:test";
import { previewStatus } from "../src/previewStatus.ts";

const initial = {
  previewMode: "structure", previewError: null, previewStale: false,
  lastRealSuccessAt: null, refreshing: false, refreshFeedback: "idle",
};
const real = { ...initial, previewMode: "real", lastRealSuccessAt: "2026-06-22T03:04:05Z" };

test("未取数和主动选择示例都不产生真实取数时间", () => {
  const before = previewStatus(initial);
  assert.equal(before.dataLabel, "未取数");
  assert.equal(before.successLabel, "暂无");
  assert.equal(before.dataAction, "获取真实数据");
  const sample = previewStatus({ ...initial, previewMode: "mock" });
  assert.equal(sample.dataLabel, "示例数据");
  assert.equal(sample.successLabel, "暂无");
  assert.doesNotMatch(sample.dataNote, /恢复|失败/);
});

test("示例、重试、待更新沿用上次成功，未失败时不诱导重试", () => {
  const ready = previewStatus(real);
  assert.equal(ready.dataLabel, "真实数据");
  assert.equal(ready.dataAction, "重新取数");
  assert.notEqual(ready.successLabel, "暂无");
  const sample = previewStatus({ ...real, previewMode: "mock" });
  assert.match(sample.dataNote, /恢复/);
  const stale = previewStatus({ ...real, previewStale: true, refreshFeedback: "updated" });
  assert.equal(stale.dataLabel, "待更新");
  const failed = previewStatus({ ...real, previewStale: true, previewError: "不可用" });
  assert.match(failed.dataLabel, /^失败 · 旧值 [0-9]{2}:[0-9]{2}$/);
  assert.equal(failed.dataAction, "重试取数");
  assert.match(failed.dataNote, /上次真实结果/);
  for (const state of [sample, stale, failed]) assert.equal(state.successLabel, ready.successLabel);
  assert.equal(previewStatus({ ...real, refreshing: true, previewStale: true }).dataLabel, "取数中…");
  assert.equal(previewStatus({ ...real, refreshFeedback: "updated" }).dataLabel, "已更新");
});

test("区分实际回退、仍在看示例和没有示例可回退的请求错误", () => {
  for (const [previewMode, note] of [
    ["fallback", "已回退到示例数据"], ["mock", "仍在预览示例数据"], ["structure", "未获取真实结果"],
  ]) {
    const status = previewStatus({ ...initial, previewMode, previewError: "取数失败" });
    assert.equal(status.dataNote, note);
    assert.equal(status.successLabel, "暂无");
    assert.equal(status.dataAction, "重试取数");
    assert.equal(status.dataLabel, previewMode === "structure" ? "更新失败" : "取数失败 · 示例");
  }
});

test("示例、局部混用与重试在同一入口有区别", () => {
  const shell = previewStatus({ ...initial, hasSamples: true });
  assert.equal(shell.dataLabel, "示例 · 未取数");
  assert.equal(shell.samplePage, true);
  assert.equal(shell.dataAction, "获取真实数据");
  const mixed = previewStatus({ ...real, hasSamples: true });
  assert.equal(mixed.samplePage, false);
  assert.equal(mixed.mixed, true);
  assert.match(mixed.dataLabel, /含示例/);
  const retry = previewStatus({ ...initial, hasSamples: true, previewError: "索引不可用" });
  assert.equal(retry.dataLabel, "取数失败 · 示例");
  assert.equal(retry.dataAction, "重试取数");
});

test("已有取数不是失败，也不冒充本次已获得新数据", () => {
  const duplicate = previewStatus({ ...initial, hasSamples: true, refreshFeedback: "busy" });
  assert.equal(duplicate.dataLabel, "已有取数 · 可重试");
  assert.match(duplicate.dataNote, /本次未重复计算/);
  assert.equal(duplicate.dataAction, "重试取数");
  assert.equal(duplicate.successLabel, "暂无");
  assert.equal(duplicate.samplePage, true);
  const existing = previewStatus({ ...real, refreshFeedback: "busy" });
  assert.equal(existing.successLabel, previewStatus(real).successLabel);
  assert.equal(existing.samplePage, false);
});

test("无可信成功时间的旧结果和没有真实结果仍是两种状态", () => {
  const legacy = {...real, lastRealSuccessAt: null, hasRealPreview: true};
  const failed = previewStatus({...legacy, previewError: "不可用"});
  assert.equal(failed.dataLabel, "失败 · 旧值");
  assert.equal(failed.successLabel, "暂无");
  assert.equal(failed.canvasSource, "取数失败，保留上次真实结果");
  const sample = previewStatus({...legacy, previewMode: "mock", previewError: "不可用"});
  assert.equal(sample.canvasSource, "取数失败，仍显示示例");
  assert.equal(previewStatus({...initial, hasSamples: true}).canvasSource, "未取数，当前显示排版示例");
  assert.equal(previewStatus(initial).canvasSource, "未取数，仅显示方案结构");
});
