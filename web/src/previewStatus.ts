import type { PreviewProgress } from "./api";

export type PreviewMode = "structure" | "real" | "mock" | "fallback";

interface PreviewStatus {
  hasSamples?: boolean;
  hasRealPreview?: boolean;
  previewMode: PreviewMode;
  previewError: string | null;
  previewStale: boolean;
  lastRealSuccessAt: string | null;
  refreshing: boolean;
  progress?: PreviewProgress | null;
  refreshFeedback: "idle" | "updated" | "busy";
}

export function previewStatus({
  previewMode, previewError, previewStale, lastRealSuccessAt, refreshing, progress, refreshFeedback,
  hasSamples = false, hasRealPreview = previewMode === "real" || Boolean(lastRealSuccessAt),
}: PreviewStatus) {
  const busy = refreshFeedback === "busy";
  const failed = Boolean(previewError || previewMode === "fallback");
  const completed = progress?.stage === "metrics" && progress.total > 0 ? `${progress.done}/${progress.total}` : "";
  const activeLabel = completed ? `取数 · ${completed}` : progress?.stage === "query" ? "批量查询中" : "取数中…";
  const status = refreshing ? activeLabel
    : busy ? "已有取数 · 可重试"
    : failed ? "更新失败"
    : previewMode === "mock" ? "示例数据"
    : previewStale ? "待更新"
    : previewMode === "structure" ? "未取数"
    : refreshFeedback === "updated" ? "已更新" : "真实数据";
  const successLabel = lastRealSuccessAt
    ? new Date(lastRealSuccessAt).toLocaleString("zh-CN", {
        month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false,
      })
    : "暂无";
  const dataAction = failed || busy ? "重试取数" : hasRealPreview ? "重新取数" : "获取真实数据";
  let dataNote = "切换来源不计算，示例仅用于画布";
  if (failed) {
    dataNote = previewMode === "fallback" ? "已回退到示例数据"
      : previewMode === "mock" ? "仍在预览示例数据"
      : previewMode === "real" ? "仍显示上次真实结果" : "未获取真实结果";
  } else if (previewStale) {
    dataNote = "数据或配置已变化，请重新取数";
  } else if (previewMode === "mock" && hasRealPreview) {
    dataNote = "切回真实数据可恢复上次结果";
  }
  const samplePage = previewMode !== "real" && (hasSamples || previewMode === "mock" || previewMode === "fallback");
  const mixed = hasSamples && previewMode === "real";
  if (!failed && !previewStale && previewMode === "structure" && hasSamples) dataNote = "示例仅供排版，取数后查看实际结果";
  if (mixed) dataNote += " · 标记为示例的块未使用真实结果";
  const time = lastRealSuccessAt && successLabel !== "暂无" ? successLabel.slice(-8, -3) : "";
  if (refreshing && progress) {
    const elapsed = progress.elapsedSeconds;
    const time = elapsed >= 60 ? `${Math.floor(elapsed / 60)} 分 ${elapsed % 60} 秒` : `${elapsed} 秒`;
    dataNote = [progress.message, completed && `已处理 ${completed} 个指标（含跳过项）`, `已用 ${time}`].filter(Boolean).join(" · ");
  }
  if (busy) dataNote = "刚才已有取数请求，本次未重复计算。稍后重试会优先复用同条件的结果。";
  const dataLabel = refreshing || busy ? status
    : failed && samplePage ? "取数失败 · 示例"
    : failed && previewMode === "real" ? `失败 · 旧值 ${time}`.trim()
    : previewMode === "structure" && hasSamples ? "示例 · 未取数"
    : failed || previewStale ? status
    : mixed ? "真实 · 含示例" : status;
  const canvasSource = previewMode === "fallback" ? "取数失败，当前显示示例"
    : previewMode === "mock" ? (failed ? "取数失败，仍显示示例" : "显示示例，未切换报告数据源")
    : previewMode === "structure" ? (failed ? "取数失败，未取得真实结果"
      : samplePage ? "未取数，当前显示排版示例" : "未取数，仅显示方案结构")
    : failed ? (mixed ? "取数失败，保留上次真实结果（含示例块）" : "取数失败，保留上次真实结果")
    : previewStale ? (mixed ? "显示待更新的上次结果（含示例块）" : "显示待更新的上次真实结果")
    : mixed ? "显示真实结果，标记的块仍是示例" : "显示真实结果";
  return { dataLabel, successLabel, dataAction, dataNote, samplePage, mixed, canvasSource };
}
