type Tally = {total: number; valid: number; overdue: number; within_limit: number; excluded: number;
  denominator: number; overdue_pct: number | null};
type Breakdown = Tally & {key: string | number | null; label: string};
type Rules = {start_field: string; end_field: string; status_field: string | null; status_values: string[];
  month_field: string | null; flag_field: string | null; limit_hours: number; denominator: string; timezone: string;
  slot_hours: number; scope: string; target_month: string | null; region_field: string | null; category_field: string | null};
type Cross = Tally & {month: string | null; region: string | null; category: string | null;
  weekday: number | null; weekday_label: string; slot: string | null};
type ReasonRow = {reason_code: string; reason: string; count: number};

const axisTitles = {month: "月份", region: "省份或地区", category: "分类", weekday: "星期",
  day_type: "周末／工作日", slot: "时段", flag: "原始及时标记"} as const;
type Axis = keyof typeof axisTitles;
const axes = Object.keys(axisTitles) as Axis[];

function values(row: Tally) {
  return <>
    <td>{row.total}</td><td>{row.valid}</td><td>{row.overdue}</td><td>{row.within_limit}</td>
    <td>{row.excluded}</td><td>{row.denominator}</td><td>{row.overdue_pct == null ? "无分母" : row.overdue_pct.toFixed(2) + "%"}</td>
  </>;
}
const valueHeads = ["全量", "有效", "超时", "未超时", "排除", "分母", "超时率"];
const limit = 30;

export function DurationAuditTrial({ data }: {data: Record<string, unknown>}) {
  const totals = data.duration_totals as Tally;
  const rules = data.duration_rules as Rules;
  const reasons = data.exclusion_rows as ReasonRow[];
  const quality = data.time_quality_rows as ReasonRow[];
  const cross = data.cross_rows as Cross[];
  return <section className="metric-result" aria-label="时长超时试跑结果" role="status">
    <strong>时长核对结果</strong>
    <p>全量 {totals.total} · 有效 {totals.valid} · 超时 {totals.overdue} · 未超时 {totals.within_limit} · 排除 {totals.excluded}</p>
    <p>超时率 {totals.overdue_pct == null ? "无分母" : totals.overdue_pct.toFixed(2) + "%"} · 分母 {totals.denominator}（{rules.denominator === "all_rows" ? "全部取数行" : "仅有效时长行"}）</p>
    <p>{rules.start_field} → {rules.end_field} · 严格超过 {rules.limit_hours} 小时 · {rules.timezone}
      {rules.status_field ? ` · ${rules.status_field} 仅计 ${rules.status_values.join("、")}` : " · 不限制业务状态"}</p>
    <p>{rules.scope === "all" ? "取数：全范围" : "取数：方案范围" + (rules.target_month ? " · " + rules.target_month : "")}
      {rules.month_field ? ` · 用 ${rules.month_field} 归月` : " · 由开始时间归月"}，星期和时段按开始时间，每段 {rules.slot_hours} 小时</p>
    <p>排除原因：{reasons.length ? reasons.map(row => `${row.reason} ${row.count}`).join("；") : "无"}</p>
    <details><summary>起止时间质量（不论业务状态）</summary>
      <p>{quality.length ? quality.map(row => `${row.reason} ${row.count}`).join("；") : "没有记录"}</p>
    </details>
    {axes.filter(axis => !(axis === "flag" && !rules.flag_field || axis === "region" && !rules.region_field
      || axis === "category" && !rules.category_field)).map(axis => {
      const rows = data[axis + "_rows"] as Breakdown[];
      return <details key={axis}><summary>按{axisTitles[axis]} · {rows.length} 组</summary>
        {rows.length > limit && <p>首 {limit} 组供试跑查看；指标数据包含全部分组。</p>}
        <table className="sequence-table"><thead><tr><th>{axisTitles[axis]}</th>{valueHeads.map(k=><th key={k}>{k}</th>)}</tr></thead>
          <tbody>{rows.slice(0, limit).map(row => <tr key={JSON.stringify(row.key)}><td>{row.label}</td>{values(row)}</tr>)}</tbody>
        </table>
      </details>;
    })}
    <details><summary>交叉统计（月份＋地区＋分类＋星期＋时段） · {cross.length} 组</summary>
      {cross.length > limit && <p>首 {limit} 组供试跑查看；指标数据包含全部分组。</p>}
      <table className="sequence-table"><thead><tr>{["月份", "地区", "分类", "星期", "时段", ...valueHeads].map(k=><th key={k}>{k}</th>)}</tr></thead>
        <tbody>{cross.slice(0,limit).map((row, index)=><tr key={index}>
          <td>{row.month ?? "未分组"}</td><td>{row.region ?? "未分组"}</td><td>{row.category ?? "未分组"}</td>
          <td>{row.weekday_label}</td><td>{row.slot ?? "未分组"}</td>{values(row)}
        </tr>)}</tbody>
      </table>
    </details>
  </section>;
}
