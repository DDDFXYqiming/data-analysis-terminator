import { CheckCircleOutlined, WarningOutlined } from "@ant-design/icons";
import type { ReportPreview } from "../types";

function successTime(value?: string | null) {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  return date.toLocaleString("zh-CN", { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" });
}

export function MockNotice({ preview, samples, refreshing, mode, error, feedback, stale, lastSuccessAt, onRefresh }: {
  preview: ReportPreview | null;
  samples: boolean;
  refreshing: boolean;
  mode: "structure" | "real" | "mock" | "fallback";
  error: string | null;
  feedback: "idle" | "updated";
  stale?: boolean;
  lastSuccessAt?: string | null;
  onRefresh?: () => void;
}) {
  if (feedback === "updated") {
    return (
      <span className="mock-notice is-update-ok" role="status">
        <CheckCircleOutlined className="mock-notice-icon" />
        <span className="mock-notice-text">已更新</span>
      </span>
    );
  }

  if (mode === "mock") {
    return (
      <span className="mock-notice is-sample" tabIndex={0}
        title={error || preview?.mock_reason || "示例数据仅供排版"}>
        <WarningOutlined className="mock-notice-icon" />
        <span className="mock-notice-text">{error ? "取数失败 · 当前为示例" : "示例 · 仅供排版"}</span>
        {onRefresh && (
          <button className="mock-notice-action" disabled={refreshing} onClick={onRefresh}>
            {refreshing ? "取数中" : "取真实数据"}
          </button>
        )}
      </span>
    );
  }

  if (mode === "fallback") {
    return (
      <span className="mock-notice is-fallback" tabIndex={0}
        title={error || "真实取数未成功，当前显示示例"}>
        <WarningOutlined className="mock-notice-icon" />
        <span className="mock-notice-text">取数失败 · 当前为示例</span>
        {onRefresh && (
          <button className="mock-notice-action" disabled={refreshing} onClick={onRefresh}>
            {refreshing ? "取数中" : "重试"}
          </button>
        )}
      </span>
    );
  }

  if (mode === "real" && stale) {
    const successAt = successTime(lastSuccessAt);
    return (
      <span className="mock-notice is-error" tabIndex={0}
        title={[error, "统计配置已变化，结果待更新", successAt && `上次成功 ${successAt}`].filter(Boolean).join(" · ")}>
        <WarningOutlined className="mock-notice-icon" />
        <span className="mock-notice-text">
          {error ? "更新失败 · 待更新" : "待更新"}{successAt ? ` · 上次成功 ${successAt}` : ""}
        </span>
        {onRefresh && (
          <button className="mock-notice-action" disabled={refreshing} onClick={onRefresh}>
            {refreshing ? "取数中" : "取真实数据"}
          </button>
        )}
      </span>
    );
  }

  if (error) {
    const successAt = successTime(lastSuccessAt);
    return (
      <span className="mock-notice is-error" tabIndex={0}
        title={[error, successAt && `上次成功 ${successAt}`].filter(Boolean).join(" · ")}>
        <WarningOutlined className="mock-notice-icon" />
        <span className="mock-notice-text">
          {mode === "real"
            ? `更新失败 · 仍显示上次真实结果${successAt ? ` · 上次成功 ${successAt}` : ""}`
            : "更新失败"}
        </span>
        {onRefresh && (
          <button className="mock-notice-action" disabled={refreshing} onClick={onRefresh}>
            {refreshing ? "取数中" : "重试"}
          </button>
        )}
      </span>
    );
  }

  if (mode === "structure") {
    return (
      <span className="mock-notice is-sample" title="当前是版式结构，数据尚未计算">
        <span className="mock-notice-text">未取数</span>
        {onRefresh && (
          <button className="mock-notice-action" disabled={refreshing} onClick={onRefresh}>
            {refreshing ? "取数中" : "获取真实数据"}
          </button>
        )}
      </span>
    );
  }

  if (!samples) return null;
  return (
    <span className="mock-notice is-samples" title="局部示例值只用于说明版式">
      <WarningOutlined className="mock-notice-icon" />
      <span className="mock-notice-text">示例块 · 仅说明用</span>
    </span>
  );
}
