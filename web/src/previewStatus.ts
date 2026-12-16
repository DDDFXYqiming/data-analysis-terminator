export type PreviewMode = "structure" | "real" | "mock" | "fallback";

interface PreviewStatus {
  previewMode: PreviewMode;
  previewError: string | null;
  previewStale: boolean;
  lastRealSuccessAt: string | null;
  refreshing: boolean;
  refreshFeedback: "idle" | "updated";
}

/** 来源只说明选择，不能证明取过数。时间、操作和提示必须来自同一份真实结果。 */
export function previewStatus({
  previewMode, previewError, previewStale, lastRealSuccessAt, refreshing, refreshFeedback,
}: PreviewStatus) {
  const failed = Boolean(previewError || previewMode === "fallback");
  const dataLabel = refreshing ? "取数中…"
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
  const dataAction = failed ? "重试取数" : lastRealSuccessAt ? "重新取数" : "获取真实数据";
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
  return { dataLabel, successLabel, dataAction, dataNote };
}
