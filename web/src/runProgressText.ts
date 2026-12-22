import type { ReportJob } from "./api";
import { contentNeedsReview } from "./reportReview.ts";

type ProgressJob = Pick<ReportJob,
  "status" | "stage" | "stageLabel" | "message" | "done" | "createdAt" | "startedAt" | "updatedAt" | "outputs" | "findingReview"
>;

const checkpointNames: Record<string, string> = {
  metrics: "数据分析", narrative: "叙事", markdown: "Markdown", html: "HTML", docx: "Word/图表", xlsx: "Excel",
};

export function checkpointName(stage: string) {
  return checkpointNames[stage] ?? stage;
}

export function interruptionText(job: Pick<ReportJob, "completedStages">) {
  const stages = job.completedStages ?? [];
  const stage = stages[stages.length - 1];
  return stage ? `上次生成到「${checkpointName(stage)}」后中断` : "上次生成在保存首个阶段前中断";
}

export function runProgressText(job: ProgressJob, now: number) {
  if (job.status === "done") {
    const heading = job.findingReview?.missing.length ? "报告文件已生成，核心发现待补齐"
      : contentNeedsReview(job.findingReview) ? "报告文件已生成，内容待核对"
      : job.outputs.length ? "报告已生成" : "报告任务已结束";
    return { heading, info: "", hint: "" };
  }
  if (job.status === "interrupted") {
    return { heading: "上次生成已中断", info: "", hint: "" };
  }
  if (job.status === "cancelling") {
    return { heading: "正在停止", info: job.stageLabel ? "等待当前步骤退出：" + (job.message || job.stageLabel) : "等待当前步骤退出",
      hint: "会在当前步骤可退出后清理，已有成品不变。" };
  }
  if (job.status === "cancelled") return { heading: "已停止", info: "未发布新成品；已有成品不变。", hint: "" };
  if (job.status === "error") {
    return { heading: job.stageLabel ? job.stageLabel + "未完成" : "报告生成失败", info: "", hint: "" };
  }

  let heading = job.stageLabel || (job.status === "queued" ? "排队中" : "报告任务");
  let info = job.message || "";
  const querying = job.stage === "query" && job.done === 0;
  const batch = querying ? /^一次批量查询 (\d+) 个指标$/.exec(info) : null;
  if (batch) {
    heading = `正在批量查询 ${batch[1]} 个指标`;
    info = "";
  } else if (querying) {
    heading = "正在批量查询";
  } else if (job.stage === "docx") {
    heading = "Word 文档处理";
  }

  const elapsed = now - (job.updatedAt ?? job.startedAt ?? job.createdAt);
  if (!Number.isFinite(elapsed) || elapsed < 30) return { heading, info, hint: "" };
  if (elapsed >= 90) {
    const action = "可以关闭进度窗口，任务会继续在后台运行。";
    return { heading, info, hint: (job.status === "queued" ? "任务还在排队。" : "当前步骤用时较长。") + action };
  }

  const hint = job.status === "queued" ? "任务还在排队，开始运行后会更新状态。"
    : querying ? "批量查询返回后，才开始逐项核算指标。"
    : job.stage === "metrics" && /^模型指标 \d+\/\d+：/.test(info) ? "当前模型指标返回结果后，会继续分析。"
    : "当前步骤结束后会更新进度。";
  return { heading, info, hint };
}
