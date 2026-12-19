type Numbers = Record<string, number | undefined>;
type Rule = {key: string; window: string; blanks: string; minimum: number; min_chars: number; province_additive: boolean};
type Province = {province: string; group_count: number; count: number; reducible: number; total: number};
const excludeLabels: Record<string, string> = {
  blank_content: "正文为空（旧版也排除只含掩码的正文）", short_content: "正文未达到最短字数",
  blank_province: "省份为空", blank_grid: "网格为空", unknown_month: "月份无法识别",
};

export function DuplicateTrialResult({ data }: {data: Record<string, unknown>}) {
  const rules = data.exact_rules as Rule;
  const totals = data.exact_totals as Numbers;
  const excluded = data.exact_exclusion_rows as {reason: string; count: number}[];
  const provinces = data.province_summary_rows as Province[];
  const rows = data.exact_rows as {province?: string; provinces: string; grid: string; month?: string;
    count: number; order_count: number; time_count?: number; reducible: number}[];
  return <section className="metric-result" aria-label="精确重复试跑结果" role="status">
    <strong>精确重复（不含相似候选）</strong>
    <p>{rules.key === "province_grid_raw" ? "省份＋网格＋原始正文" : "旧版：网格＋删除空白后的正文"} ·
      {rules.window === "per_month" ? "逐月分组" : "全期合并"} ·
      {rules.blanks === "exclude" ? "排除空键" : "空键单独成组"} ·
      最少 {rules.minimum} 行 · 最短正文 {rules.min_chars} 字</p>
    <p>原始行数 {totals.all_rows} · 参与 {totals.eligible_rows} · 排除 {totals.excluded_rows}</p>
    <p>重复组 {totals.groups} · 涉及行数 {totals.involved_rows} · 每组留一余量 {totals.leave_one_excess}</p>
    {totals.distinct_orders !== undefined && <p>涉及的不同工单 {totals.distinct_orders} · 不同创建时刻 {totals.distinct_created_times}（空值不算）</p>}
    {!!excluded.length && <p>排除原因：{excluded.map(row=>`${excludeLabels[row.reason] ?? row.reason} ${row.count}`).join("；")}</p>}
    {rules.province_additive ? <details open>
      <summary>逐省合计</summary>
      {provinces.length ? <ul>{provinces.map(row => <li key={row.province}>
        {row.province || "省份为空"}：{row.group_count} 组，涉及 {row.count} 行，余 {row.reducible}；原始 {row.total} 行
      </li>)}</ul> : <p>没有符合条件的重复组</p>}
    </details> : <p>旧版组可以跨省，省级展示不能相加成全国精确余量。</p>}
    {!!rows.length && <details><summary>精确组明细（展示 {rows.length} 组，隐藏正文）</summary><ul>
      {rows.map((row, index) => <li key={index}>
        {row.province || row.provinces || "省份为空"} / {row.grid || "网格为空"}
        {row.month ? " / " + row.month : ""}：{row.count} 行，{row.order_count} 个工单
        {row.time_count === undefined ? "" : `，${row.time_count} 个创建时刻`}，余 {row.reducible}
      </li>)}
    </ul></details>}
    <p>相似候选 {Number(data.similar_group_count)} 组，仅供复核，不能和精确余量相加。</p>
  </section>;
}
