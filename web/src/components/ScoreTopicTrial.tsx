type Row = Record<string, unknown>;

export function ScoreTopicTrial({data}: {data: Row}) {
  const groups = Array.isArray(data.scoreGroups) ? data.scoreGroups as Row[] : [];
  const evidence = Array.isArray(data.scoreEvidence) ? data.scoreEvidence as Row[] : [];
  const pct = (n: unknown) => typeof n === "number" ? `${n.toFixed(2)}%` : "无有效评分";
  return <div className="metric-result" role="status" aria-label="低评分主题试跑结果">
    <p>{String(data.scope ?? "")}</p>
    {typeof data.total === "number" && <>
      <p>总行数 {data.total} · 有效 {String(data.valid)} · 低评分 {String(data.low)} · 低评分率 {pct(data.low_pct)}
        · 未填 {String(data.blank)} · 格式错 {String(data.format_error)} · 越界 {String(data.out_of_range)}
        · 证据不足 {String(data.unknown)}</p>
      {!!groups.length && <details open><summary>按主题核对（最多显示 8 个）</summary>
        <ul>{groups.slice(0,8).map((row,i)=><li key={i}>
          {String(row.topicLabel)} · 有效 {String(row.valid)} · 低评分 {String(row.low)} · {pct(row.low_pct)}
        </li>)}</ul>
      </details>}
      {!!evidence.length && <details open><summary>低评分证据（最多显示 12 条）</summary>
        <ul>{evidence.slice(0,12).map((row,i)=><li key={i}>
          {String(row.topic ?? "（缺主题）")} · 主表第 {String(row.sourceRow)} 行
        </li>)}</ul>
      </details>}
    </>}
  </div>;
}
