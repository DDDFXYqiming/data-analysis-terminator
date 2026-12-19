import { Alert, Button, Space } from "antd";
import type { components } from "../api-types.gen";

type FindingReview = components["schemas"]["FindingReview"];
type Reason = components["schemas"]["FindingGap"]["reason"];

const formats = { binding: "绑定", markdown: "Markdown", html: "HTML", docx: "Word", xlsx: "XLSX" };
const artifactLabels = { verified: "回读相符", mismatch: "发现差异", manual: "未自动核对" };

const reasons: Record<Reason, string> = {
  insufficient_data: "可用数据不足",
  prompt_missing: "未配置分析提示词",
  model_missing: "未配置模型服务",
  model_unavailable: "模型服务不可用",
  model_empty: "模型未返回有效内容",
};

export default function ReportFindingsNotice({ review, onModelSettings, onRerun }: {
  review?: FindingReview | null;
  onModelSettings?: () => void;
  onRerun?: () => void;
}) {
  const checks = review?.checks ?? [];
  const artifacts = review?.artifactChecks ?? [];
  if (!review || (!review.missing.length && !checks.length && !artifacts.length)) return null;
  const { expected, missing } = review;
  const labels = { invalid_reference: "引用错误", missing_data: "缺少数据", manual_review: "待人工核实" };
  const alertTitle = missing.length
    ? `本次报告有 ${missing.length} / ${expected} 处模型核心发现未生成`
    : "文件已生成，内容有待核对项";
  const modelIssue = missing.some(item => item.reason.startsWith("model_"));
  const artifactGroup = (chart: boolean) => {
    const items = artifacts.filter(item => (item.kind === "chart") === chart);
    if (!items.length) return null;
    const verified = items.filter(item => item.status === "verified").length;
    return <Alert
      type={verified === items.length ? "info" : "warning"}
      showIcon
      title={`${chart ? "已设置核对的图表数据" : "已设置核对的表"}：${verified} 项回读相符，${items.length - verified} 项待核对`}
      description={<details>
        <summary>{`查看${chart ? "图表数据" : "工作表"}回读明细（${items.length} 项）`}</summary>
        <p>{chart ? "只核对成品中可读取的图表标签和数值，不核对图片、图形外观或文字口径。"
          : "只核对明确绑定的表和工作表，各按自己的配置行数；不核对整份报告或文字口径。"}</p>
        <ul>{items.map((item, i) => <li key={i}>
          <strong>{artifactLabels[item.status]} · {formats[item.format]}</strong>
          {" / "}{item.sectionTitle ? item.sectionTitle + " / " : ""}{item.table}
          {item.sheet ? " ↔ " + item.sheet : ""}
          {item.file ? " / " + item.file : ""}
          {item.rows > 0 ? `（配置 ${item.rows} ${chart ? "个点" : "行"}）` : ""}：{item.reason}
        </li>)}</ul>
      </details>}
    />;
  };
  return <>
    {!!(missing.length || checks.length) && <Alert
      type="warning"
      showIcon
      title={alertTitle}
      description={<>
        <div>已生成的文件及统计仍可查看。补齐后重新生成，历史成品不受影响。</div>
        {!!missing.length && <details>
          <summary>查看缺失小节和原因</summary>
          <ul>{missing.map(item => (
            <li key={JSON.stringify([item.sectionId, item.metric])}>
              <strong>{item.sectionTitle || item.sectionId}</strong>：{reasons[item.reason]}
            </li>
          ))}</ul>
        </details>}
        {!!checks.length && <details>
          <summary>查看成品核对清单（{checks.length} 项）</summary>
          <ul>{checks.map(item => (
            <li key={JSON.stringify([item.sectionId, item.block, item.metric, item.reference, item.kind])}>
              <strong>{labels[item.kind]} · {item.sectionTitle || item.sectionId}</strong>
              {item.block ? ` / ${item.block}` : ""}
              {item.metric ? ` / ${item.metric}` : ""}
              {item.reference ? ` / ${item.reference}` : ""}：{item.reason}
            </li>
          ))}</ul>
        </details>}
        {(onRerun || (onModelSettings && modelIssue)) && <Space wrap>
          {onModelSettings && modelIssue && <Button size="small" onClick={onModelSettings}>检查模型连接</Button>}
          {onRerun && <Button size="small" onClick={onRerun}>重新核对并生成</Button>}
        </Space>}
      </>}
    />}
    {artifactGroup(false)}
    {artifactGroup(true)}
  </>;
}
