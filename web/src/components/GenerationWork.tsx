import type { components } from "../api-types.gen";

type Work = components["schemas"]["GenerationMetricWork"];

const why: Record<Work["reason"],string> = {
  verified: "相同来源、范围和已确认口径",
  snapshot_verified: "同一 ES 数据版本、授权、范围及口径，已核对上一份完整快照统计",
  snapshot_recompute: "未核实可复用的完整快照统计；本次按同一 ES 快照整组重算",
  not_verified: "没有当前范围和口径的可复用结果",
  dependency: "至少一个上游结果需要重算或补齐",
  model: "不能把模型输出当作可复用统计",
  incomplete: "上次结果失败、不完整或仅为近似",
  unavailable: "旧结果不可用、来源缺失或未获授权",
  coverage_unknown: "旧结果明确标记覆盖状态未知",
  raw_sample: "原始样本不从统计回执复用",
};

export default function GenerationWork({rows}: {rows?: Work[]}) {
  if (!rows) return <span>未核对到逐项计算计划，不能保证复用。开始时按当前条件重新核对。</span>;
  const reused = rows.filter(row=>row.work==="reuse");
  const scan = rows.filter(row=>row.work==="scan");
  const rounds = scan[0]?.scanRounds;
  const remaining = rows.length - reused.length - scan.length;
  const model = rows.filter(row=>row.model);
  return <>
    <span>复用统计 {reused.length} 项；逐行统计 {scan.length} 项{rounds !== undefined && `（计划扫描 ${rounds} 轮）`}；其他计算 {remaining} 项</span>
    {model.length > 0 && <div>模型步骤 {model.length} 项；复用统计不等于跳过模型。</div>}
    <div>成品将重新渲染。开始时按实际来源、范围和口径重核。
      {rounds !== undefined && "共享分组超出预算时可能在同一快照补扫。"}</div>
    {!!rows.length && <details className="run-check-details">
      <summary>逐项查看本次计算</summary>
      <ul aria-label="本次生成指标计划">{rows.map(row=><li key={row.metric} data-work={row.work}>
        <strong>{row.metric}</strong>：
        {row.work === "reuse" ? "复用统计" : row.work === "scan" ? "扫描所选范围的全部匹配明细" :
          row.work === "query" ? "重新取数计算" : "按当前上游计算"}
        {row.work === "scan" && row.scanRound !== undefined && `；使用第 ${row.scanRound} 轮读取`}
        {row.work === "scan" && row.reason === "snapshot_recompute" &&
          (row.estimatedRows === undefined ? "；预计读取量暂无法核实" : `；预检约 ${row.estimatedRows.toLocaleString("zh-CN")} 条，开始时重核`)}
        {row.model && "；仍执行模型"}（{row.snapshotNote ? `${row.snapshotNote}；将按同一 ES 快照整组重算` : why[row.reason]}）
      </li>)}</ul>
    </details>}
  </>;
}
