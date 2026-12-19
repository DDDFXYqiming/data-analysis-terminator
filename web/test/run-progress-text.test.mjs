import assert from "node:assert/strict";
import test from "node:test";
import { runProgressText } from "../src/runProgressText.ts";

const job = {
  status: "running", stage: "query", stageLabel: "批量查询", message: "一次批量查询 71 个指标",
  done: 0, createdAt: 900, startedAt: 910, updatedAt: 1000, outputs: [],
};

test("run progress shows known batch size and only escalates actual elapsed wait", () => {
  assert.deepEqual(runProgressText(job, 1029.99), { heading: "正在批量查询 71 个指标", info: "", hint: "" });
  assert.equal(runProgressText(job, 1030).hint, "批量查询返回后，才开始逐项核算指标。");
  assert.equal(runProgressText(job, 1089.99).hint, "批量查询返回后，才开始逐项核算指标。");
  assert.match(runProgressText(job, 1090).hint, /用时较长.*关闭进度窗口.*后台运行/);
  assert.equal(runProgressText({ ...job, message: "未知批次大小" }, 1040).heading, "正在批量查询");
  assert.equal(runProgressText({ ...job, done: 1, message:"批量查询返回 71 份结果" }, 1040).heading, "批量查询");
  assert.equal(runProgressText({ ...job, updatedAt: 1300 }, 1200).hint, "");
});

test("model and document stages use reported details, not guessed completion times", () => {
  const metric = { ...job, stage: "metrics", stageLabel: "数据分析", message: "模型指标 2/13：example" };
  assert.deepEqual(runProgressText(metric, 1060), { heading: "数据分析", info: metric.message, hint: "当前模型指标返回结果后，会继续分析。" });
  assert.equal(runProgressText({ ...metric, message:"正在分析 local_sum" }, 1060).hint, "当前步骤结束后会更新进度。");
  assert.equal(runProgressText({ ...job, stage:"docx", message:"" }, 1060).heading, "Word 文档处理");
  assert.match(runProgressText({ ...job, status:"queued", stage:"queued", stageLabel:"", message:"" }, 1090).hint, /^任务还在排队/);
});

test("a closed or failed job never shows stale active hints", () => {
  assert.deepEqual(runProgressText({ ...job, status:"error" }, 1200), { heading: "批量查询未完成", info:"", hint:"" });
  assert.deepEqual(runProgressText({ ...job, status:"done", outputs:[{name:"report.html"}] }, 1200), { heading:"报告已生成", info:"", hint:"" });
  assert.equal(runProgressText({ ...job, status:"done" }, 1200).heading, "报告任务已结束");
});

test("produced files do not imply complete model findings", () => {
  const done = { ...job, status: "done", outputs: [{name: "report.html"}] };
  assert.equal(runProgressText({ ...done, findingReview: { expected: 2, missing: [] } }, 1200).heading, "报告已生成");
  assert.equal(runProgressText({
    ...done, findingReview: { expected: 2, missing: [{ reason: "model_unavailable" }] },
  }, 1200).heading, "报告文件已生成，核心发现待补齐");
});
