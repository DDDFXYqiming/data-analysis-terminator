import { Alert, Button, Space } from "antd";
import type { components } from "../api-types.gen";

type FindingReview = components["schemas"]["FindingReview"];
type Reason = components["schemas"]["FindingGap"]["reason"];
type Check = NonNullable<FindingReview["checks"]>[number];
const reviewGroups = [
  ["fixed_number", "固定数字"],
  ["scope", "口径、期间或业务判断"],
  ["model", "模型研判"],
  ["other", "其他人工待核"],
  ["binding", "缺少数据或绑定问题"],
] as const;
const reviewGroup = (item: Check) => item.kind === "manual_review" ? item.category ?? "other" : "binding";

const preflightLabels = {
  passed: "配置预检通过",
  blocked: "配置预检未通过",
  incomplete: "配置预检未完成",
  failed: "配置预检执行失败",
} as const;

const formats = { binding: "绑定", markdown: "Markdown", html: "HTML", docx: "Word", xlsx: "XLSX" };
const artifactLabels = { verified: "回读相符", mismatch: "发现差异", manual: "未自动核对" };
const artifactGroups = {
  table: { label: "表", details: "工作表", unit: "行",
    scope: "只核对明确绑定的表和工作表，各按自己的配置行数；不核对整份报告或文字口径。" },
  chart: { label: "图表数据", details: "图表数据", unit: "个点",
    scope: "只核对成品中可读取的图表标签和数值，不核对图片、图形外观或文字口径。" },
  overview: { label: "章节概要绑定值", details: "章节概要", unit: "个绑定值",
    scope: "只查成品中可可靠定位的章节概要指标引用；不核对手写解释、统计口径或全文。" },
  prose: { label: "正文绑定值", details: "正文绑定值", unit: "个绑定值",
    scope: "只查正文、发现、表注或图注的标记字段；不核对手写口径、模型解释或图片。" },
};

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
  const ledgerScopes = review?.ledgerScopes ?? [];
  const expected = review?.expected ?? 0;
  const missing = review?.missing ?? [];
  const preflight = review?.preflight;
  const verified = artifacts.filter(item => item.status === "verified").length;
  const manual = checks.filter(item => item.kind === "manual_review").length;
  const needsRerun = Boolean(missing.length || artifacts.some(item => item.status === "mismatch"));
  const labels = { invalid_reference: "引用错误", missing_data: "缺少数据", manual_review: "待人工核实" };
  const alertTitle = missing.length
    ? `本次报告有 ${missing.length} / ${expected} 处模型核心发现未生成`
    : "文件已生成，内容有待核对项";
  const modelIssue = missing.some(item => item.reason.startsWith("model_"));
  const artifactGroup = (kind: keyof typeof artifactGroups) => {
    const group = artifactGroups[kind];
    const items = artifacts.filter(item => (item.kind ?? "table") === kind);
    if (!items.length) return null;
    const verified = items.filter(item => item.status === "verified").length;
    return <Alert
      type={verified === items.length ? "info" : "warning"}
      showIcon
      title={`已设置核对的${group.label}：${verified} 项回读相符，${items.length - verified} 项待核对`}
      description={<details>
        <summary>{`查看${group.details}回读明细（${items.length} 项）`}</summary>
        <p>{group.scope}</p>
        <ul>{items.map((item, i) => <li key={i}>
          <strong>{artifactLabels[item.status]} · {formats[item.format]}</strong>
          {" / "}{item.sectionTitle ? item.sectionTitle + " / " : ""}{item.table}
          {item.sheet ? " ↔ " + item.sheet : ""}
          {item.file ? " / " + item.file : ""}
          {item.rows > 0 ? `（配置 ${item.rows} ${group.unit}）` : ""}：{item.reason}
        </li>)}</ul>
      </details>}
    />;
  };
  return <>
    <Alert showIcon type={preflight === "passed" ? "info" : "warning"}
      title={preflight ? preflightLabels[preflight] : "没有可核对的配置预检记录"}
      description={preflight === "passed" ? "配置预检与成品回读是不同检查，也不判断业务文字。" :
        "不能把本次或旧记录当作配置已核验通过；已有成品及单项回读仍可分开查看。"} />
    {!!(verified || manual) && <p aria-label="成品回读与人工核对计数">
      已配置的成品回读相符 {verified} 项；业务文字待人工核对 {manual} 项。回读相符只表示成品与绑定来源一致。
    </p>}
    {!!(missing.length || checks.length) && <Alert
      type="warning"
      showIcon
      title={alertTitle}
      description={<>
        <div>已生成的文件及统计仍可查看。先按位置核对；只做人工复核不需要重新生成。</div>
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
          {reviewGroups.map(([group, label]) => {
            const items = checks.filter(item => reviewGroup(item) === group);
            if (!items.length) return null;
            return <section key={group} aria-label={label}>
              <h4>{label}（{items.length} 项）</h4>
              <ul>{items.map(item => (
                <li key={JSON.stringify([item.sectionId, item.block, item.metric, item.reference, item.kind])}>
                  <strong>{labels[item.kind]} · {item.sectionTitle || item.sectionId}</strong>
                  {item.block ? ` / ${item.block}` : ""}
                  {item.metric ? ` / ${item.metric}` : ""}
                  {item.reference ? ` / ${item.reference}` : ""}：{item.reason}
                </li>
              ))}</ul>
            </section>;
          })}
        </details>}
        {((onRerun && needsRerun) || (onModelSettings && modelIssue)) && <Space wrap>
          {onModelSettings && modelIssue && <Button size="small" onClick={onModelSettings}>检查模型连接</Button>}
          {onRerun && needsRerun && <Button size="small" onClick={onRerun}>重新核对并生成</Button>}
        </Space>}
      </>}
    />}
    {!!ledgerScopes.length && <Alert type={ledgerScopes.some(s => s.remaining || s.upstream === "limited") ? "warning" : "info"}
      showIcon title="台账成品写入核对" description={<details>
        <summary>查看台账写入范围（{ledgerScopes.length} 项）</summary>
        <p>按成功写出的工作表计数，不替代成品字段回读，也不表示业务全量</p>
        <ul>{ledgerScopes.map((s, i) => <li key={i}>
          <strong>{s.table}</strong>{` · ${s.metric} · ${s.source || "行集未取得"} · 上游实际返回 ${s.returned ?? "未知"} · 筛选后 ${s.filtered ?? "未知"} · 实际写入 ${s.written} 行（${s.pages} 个写入段） · 筛选后剩余 ${s.remaining ?? "未知"}`}
          {s.implicitLimit && Boolean(s.remaining) && " · 旧版默认最多写入 500 行"}
          {s.upstream === "limited" ? " · 上游只返部分结果" : s.upstream === "unknown" ? " · 上游覆盖未知" : " · 源指标声明完整，受统计口径限制"}
        </li>)}</ul>
      </details>}/>}
    {artifactGroup("table")}
    {artifactGroup("chart")}
    {artifactGroup("overview")}
    {artifactGroup("prose")}
  </>;
}
