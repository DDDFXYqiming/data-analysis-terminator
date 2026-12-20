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

type InversionTally = {observed: number; parseable: number; reversed: number; undetermined: number;
  inversion_pct: number | null; retained_observed: number; retained_parseable: number; retained_reversed: number;
  retained_undetermined: number; retained_inversion_pct: number | null; excluded: number; marker_missing: number};
type InversionGroup = InversionTally & {month: string | null; region: string | null; topic: string | null};
type Evidence = Pick<InversionGroup, "month" | "region" | "topic"> & {
  evidence_key: string; started_at: string; ended_at: string; excluded: boolean;
};
type ReviewRule = {exclude_field: string | null; exclude_values: string | null; evidence_omitted: number};
const rate = (value: number | null) => value === null ? "无可判定事项" : value.toFixed(2) + "%";

function InversionTrial({ data }: {data: Record<string, unknown>}) {
  const totals = data.inversion_totals as InversionTally;
  const groups = data.inversion_rows as InversionGroup[];
  const evidence = data.inversion_evidence as Evidence[];
  const [rule] = data.inversion_rule_rows as ReviewRule[];
  return <div aria-label="倒挂同口径复核">
    <strong>时间倒挂复核：剔除前后</strong>
    <p>剔除前：{totals.observed} 条事项、{totals.parseable} 条可判定、{totals.reversed} 条倒挂
      （{rate(totals.inversion_pct)}）、{totals.undetermined} 条不能判定</p>
    <p>剔除后：{totals.retained_observed} 条事项、{totals.retained_parseable} 条可判定、{totals.retained_reversed} 条倒挂
      （{rate(totals.retained_inversion_pct)}）、{totals.retained_undetermined} 条不能判定</p>
    <p>{rule.exclude_field ? `剔除标记：${rule.exclude_field} 命中 ${rule.exclude_values}，共 ${totals.excluded} 条；无标记保留 ${totals.marker_missing} 条`
      : "未指定剔除标记，前后使用同一批记录"}</p>
    <details><summary>按账期、地区和主题 · {groups.length} 组</summary>
      {groups.length > limit && <p>首 {limit} 组供试跑查看；正式指标数据包含全部分组。</p>}
      <table className="sequence-table"><thead><tr>
        {["账期", "地区", "主题", "可判定（前→后）", "倒挂（前→后）", "不能判定（前→后）", "倒挂率（前→后）"]
          .map(head => <th key={head}>{head}</th>)}
      </tr></thead><tbody>{groups.slice(0, limit).map(row =>
        <tr key={JSON.stringify([row.month, row.region, row.topic])}>
          <td>{row.month ?? "未分组"}</td><td>{row.region ?? "未分组"}</td><td>{row.topic ?? "未分组"}</td>
          <td>{row.parseable} → {row.retained_parseable}</td><td>{row.reversed} → {row.retained_reversed}</td>
          <td>{row.undetermined} → {row.retained_undetermined}</td>
          <td>{rate(row.inversion_pct)} → {rate(row.retained_inversion_pct)}</td>
        </tr>)}</tbody></table>
    </details>
    <details><summary>脱敏证据 · {evidence.length} 条</summary>
      {(rule.evidence_omitted > 0 || evidence.length > limit) &&
        <p>未展示 {rule.evidence_omitted + Math.max(0, evidence.length - limit)} 条，不影响统计。</p>}
      <ul>{evidence.slice(0, limit).map((row, index) => <li key={index}>
        {row.evidence_key} · {row.month ?? "未分组"} / {row.region ?? "未分组"} / {row.topic ?? "未分组"}
        · {row.started_at} → {row.ended_at} · {row.excluded ? "命中剔除" : "保留"}
      </li>)}</ul>
    </details>
  </div>;
}

type LowRun = {low_total: number; rows_returned: number; rows_omitted: number;
  low_upper_inclusive: number; note: string};
type Missing = {region: string | null; role: string; missing_count: number | null;
  observed: number; state: "observed" | "not_configured"};

function QualityEvidence({ data }: {data: Record<string, unknown>}) {
  const low = (data.quality_low_score_summary as LowRun[] | undefined)?.[0];
  const missing = data.quality_region_missing_rows as Missing[] | undefined;
  return <>
    {low && <section aria-label="低分脱敏明细范围">
      <strong>低分明细试跑</strong>
      <p>全量低分 {low.low_total} · 返回 {low.rows_returned} · 未返回 {low.rows_omitted} ·
        低分上界 {low.low_upper_inclusive}（含）</p>
      <p>{low.note} 这是试跑结果，不是下载成品的回读。</p>
    </section>}
    {missing && <details>
      <summary>地区逐列缺失 · {missing.length} 行</summary>
      {missing.length > limit && <p>试跑展示首 {limit} 行，指标行集保留全量。</p>}
      <ul>{missing.slice(0, limit).map(row => <li key={JSON.stringify([row.region, row.role])}>
        {row.region ?? "地区为空"} · {row.role}：{row.state === "not_configured"
          ? "未配置，不计缺失" : `缺失 ${row.missing_count} / 已观察 ${row.observed}`}
      </li>)}</ul>
    </details>}
  </>;
}

export function DurationAuditTrial({ data }: {data: Record<string, unknown>}) {
  const totals = data.duration_totals as Tally;
  const rules = data.duration_rules as Rules;
  const reasons = data.exclusion_rows as ReasonRow[];
  const quality = data.time_quality_rows as ReasonRow[];
  const cross = data.cross_rows as Cross[];
  const cube = (data.quality_summary_rows as Array<{
    count: number; valid_duration: number; overdue: number; valid_score: number | null; low_score: number | null;
  }> | undefined)?.[0];
  const cubeGroups = (data.quality_detail_rows as unknown[] | undefined)?.length ?? 0;
  const distribution = (data.duration_distribution_summary_rows as Array<{
    total: number; valid: number; zero: number | null; overdue: number | null; invalid: number;
    status_label: string; missing_time: number; invalid_time: number; reversed: number; status_excluded: number;
  }> | undefined)?.[0];
  return <section className="metric-result" aria-label="时长超时试跑结果" role="status">
    {data.inversion_totals != null && <InversionTrial data={data} />}
    {cube && <div aria-label="完整多维质量分母">
      <strong>多维质量核对</strong>
      <p>{cubeGroups} 组 · 已录 {cube.count} · 有效时长分母 {cube.valid_duration} · 严格超时 {cube.overdue}</p>
      {cube.valid_score !== null && <p>有效评分分母 {cube.valid_score} · 低评分 {cube.low_score}</p>}
    </div>}
    <QualityEvidence data={data} />
    {distribution && <div aria-label="时长分箱核对">
      <strong>时长分箱：{distribution.status_label}</strong>
      <p>全量分母 {distribution.total} · 有效分母 {distribution.valid} ·
        有效零时长 {distribution.zero ?? "—"} · 严格超时 {distribution.overdue ?? "—"}</p>
      <p>区间左开右闭 (左, 右]；0 单列，末档仅统计超过最后切点。超时严格超过 {rules.limit_hours} 小时，与分箱单位无关。</p>
      <p>全量占比按授权范围全部行数；有效占比按状态合格且起止有效、时长非负的行数。无有效分母时有效各档留空。</p>
      <p>无效 {distribution.invalid}：状态排除 {distribution.status_excluded} · 缺时点 {distribution.missing_time} ·
        坏时点 {distribution.invalid_time} · 倒挂 {distribution.reversed}（每行只记首个排除原因）</p>
    </div>}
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
