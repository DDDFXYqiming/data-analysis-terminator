import { Alert, Button } from "antd";
import type { ReportPreview } from "../types";

export function MockNotice({ preview, samples, refreshing, onRefresh }: {
  preview: ReportPreview | null;
  samples: boolean;
  refreshing: boolean;
  onRefresh?: () => void;
}) {
  if (!preview?.mock && !samples) return null;
  return (
    <Alert className="mock-notice" type="warning" showIcon
      title={preview?.mock ? "取数失败，当前显示示例数据" : "当前为版式预览，标有「示例」的数据仅供排版"}
      description={preview?.mock && preview.mock_reason
        ? <div className="mock-notice-reason">{preview.mock_reason}</div>
        : "请勿将示例用于汇报。取数仅更新预览，不生成报告文件。"}
      action={<Button size="small" disabled={!onRefresh} loading={refreshing} onClick={onRefresh}>取真实数据</Button>}
    />
  );
}
