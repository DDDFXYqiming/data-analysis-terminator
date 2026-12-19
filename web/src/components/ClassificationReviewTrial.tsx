type Row = Record<string, unknown>;
const stateLabels = {
  candidates:"差异候选", matched:"与字典一致", unmatched:"规则未命中", unmapped:"未维护建议",
  conflicts:"字典冲突", duplicateRules:"字典重复", missingKey:"缺规则键", invalidPeriod:"无有效账期",
  missingObserved:"原分类待补", invalidObserved:"原分类无效", invalidRule:"建议分类无效",
} as const;

export function ClassificationReviewTrial({data}: {data: Row}) {
  const rows = (key: string) => Array.isArray(data[key]) ? data[key] as Row[] : [];
  const display = (value: unknown) => value == null || value === "" ? "—" : String(value);
  const flows = rows("flowRows");
  const evidence = rows("reviewRows");
  return <div className="metric-result" role="status" aria-label="分类核对试跑结果">
    <p>{display(data.scope)}</p>
    {typeof data.totalRows === "number" && <>
      <p>本范围 {data.totalRows} 条 · {Object.entries(stateLabels)
        .filter(([key]) => !["invalidObserved", "invalidRule"].includes(key) || Number(data[key]) > 0)
        .map(([key, label])=>`${label} ${display(data[key])}`).join(" · ")}</p>
      {!!flows.length && <details open><summary>原分类 → 字典建议</summary>
        <ul>{flows.slice(0, 8).map((r,i)=><li key={i}>
          {display(r.period)} · {display(r.original)} → {display(r.suggested)} · {display(r.count)} 条
        </li>)}</ul></details>}
      {!!evidence.length && <details open><summary>复核位置（最多显示 12 条）</summary>
        <ul>{evidence.slice(0, 12).map((r,i)=><li key={i}>
          {display(r.period)} · 主表第 {display(r.sourceRow)} 行 · {display(r.reason)}
          {r.dictionaryRows ? ` · 字典第 ${display(r.dictionaryRows)} 行` : ""}
        </li>)}</ul></details>}
    </>}
  </div>;
}
