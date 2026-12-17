export type PreviewMode = "structure" | "real" | "mock" | "fallback";

interface PreviewStatus {
  hasSamples?: boolean;
  previewMode: PreviewMode;
  previewError: string | null;
  previewStale: boolean;
  lastRealSuccessAt: string | null;
  refreshing: boolean;
  refreshFeedback: "idle" | "updated" | "busy";
}

/** 来源只说明选择，不能证明取过数。时间、操作和提示必须来自同一份真实结果。 */
export function previewStatus({
  previewMode, previewError, previewStale, lastRealSuccessAt, refreshing, refreshFeedback, hasSamples = false,
}: PreviewStatus) {
  const busy = refreshFeedback === "busy";
  const failed = Boolean(previewError || previewMode === "fallback");
  const status = refreshing ? "取数中…"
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
  const dataAction = failed || busy ? "重试取数" : lastRealSuccessAt ? "重新取数" : "获取真实数据";
  let dataNote = "切换来源不计算，示例仅用于画布";
  if (failed) {
    dataNote = previewMode === "fallback" ? "已回退到示例数据"
      : previewMode === "mock" ? "仍在预览示例数据"
      : previewMode === "real" ? "仍显示上次真实结果" : "未获取真实结果";
  } else if (previewStale) {
    dataNote = "数据或配置已变化，请重新取数";
  } else if (previewMode === "mock" && lastRealSuccessAt) {
    dataNote = "切回真实数据可恢复上次结果";
  }
  const samplePage = previewMode !== "real" && (hasSamples || previewMode === "mock" || previewMode === "fallback");
  const mixed = hasSamples && previewMode === "real";
  if (!failed && !previewStale && previewMode === "structure" && hasSamples) dataNote = "示例仅供排版，取数后查看实际结果";
  if (mixed) dataNote += " · 标记为示例的块未使用真实结果";
  const time = lastRealSuccessAt && successLabel !== "暂无" ? successLabel.slice(-8, -3) : "";
  if (busy) dataNote = "刚才已有取数请求，本次未重复计算。稍后重试会优先复用同条件的结果。";
  const dataLabel = refreshing || busy ? status
    : failed && samplePage ? "取数失败 · 示例"
    : failed && previewMode === "real" ? `失败 · 旧值 ${time}`.trim()
    : previewMode === "structure" && hasSamples ? "示例 · 未取数"
    : failed || previewStale ? status
    : mixed ? "真实 · 含示例" : status;
  return { dataLabel, successLabel, dataAction, dataNote, samplePage, mixed };
}
