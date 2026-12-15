import { useState, useEffect } from "react";
import { Button } from "antd";
import { WarningOutlined, UpOutlined, DownOutlined } from "@ant-design/icons";
import type { ReportPreview } from "../types";

/* #84：提示条从两行大横条改为单行细条 + 可收起小胶囊，收起状态 localStorage 记忆 */
const STORAGE_KEY = "dat.previewNoticeCollapsed";

export function MockNotice({ preview, samples, refreshing, onRefresh }: {
  preview: ReportPreview | null;
  samples: boolean;
  refreshing: boolean;
  onRefresh?: () => void;
}) {
  const [collapsed, setCollapsed] = useState(() => {
    try { return localStorage.getItem(STORAGE_KEY) === "1"; } catch { return false; }
  });
  const [expandedDetail, setExpandedDetail] = useState(false);

  useEffect(() => {
    try { localStorage.setItem(STORAGE_KEY, collapsed ? "1" : "0"); } catch { /* ignore */ }
  }, [collapsed]);

  if (!preview?.mock && !samples) return null;

  const isMockFail = preview?.mock === true;
  const shortText = isMockFail
    ? "取数失败，当前显示示例数据"
    : "示例数据仅供排版，勿用于汇报；取数仅更新预览，不生成报告";

  // 收起态：正文角落小胶囊
  if (collapsed) {
    return (
      <button
        className="mock-notice-pill"
        onClick={() => setCollapsed(false)}
        title="展开提示"
      >
        <WarningOutlined /> 示例预览
      </button>
    );
  }

  // 展开态：单行细条
  return (
    <div className="mock-notice-bar">
      <WarningOutlined className="mock-notice-icon" />
      <span className="mock-notice-text">{shortText}</span>
      {isMockFail && preview.mock_reason && (
        <button
          className="mock-notice-detail-toggle"
          onClick={() => setExpandedDetail(v => !v)}
          aria-expanded={expandedDetail}
        >
          {expandedDetail ? <UpOutlined /> : <DownOutlined />} 原因
        </button>
      )}
      {onRefresh && (
        <Button size="small" disabled={refreshing} loading={refreshing} onClick={onRefresh}>
          取真实数据
        </Button>
      )}
      <button
        className="mock-notice-collapse"
        onClick={() => setCollapsed(true)}
        title="收起提示"
        aria-label="收起提示"
      >
        <UpOutlined />
      </button>
      {expandedDetail && isMockFail && preview.mock_reason && (
        <div className="mock-notice-reason">{preview.mock_reason}</div>
      )}
    </div>
  );
}
