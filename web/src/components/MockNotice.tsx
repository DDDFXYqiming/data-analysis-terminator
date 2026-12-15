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

  /*
   * #59：preview.mock 有两种来源 —— 取数失败降级，或用户自己开了「用示例数据预览」开关。
   * 前者是「出事了」，后者是「你要的」，文案不能混：把开关打开说成「取数失败」是撒谎。
   * 后端在显式 mock 时把原因写成 `请求显式要求 mock（?mock=true）`，按它区分。
   */
  const isMockFail = preview?.mock === true && !(preview.mock_reason || "").includes("请求显式要求 mock");
  const isMockChosen = preview?.mock === true && !isMockFail;
  const shortText = isMockChosen
    ? "当前是示例数据预览（由顶栏「示例数据预览」开关开启），不代表真实数据"
    : isMockFail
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
      {onRefresh && !isMockChosen && (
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
