type Numbers = Record<string, number | undefined>;
type Rule = {key: string; window: string; blanks: string; minimum: number; min_chars: number; province_additive: boolean};
type Province = {province: string; group_count: number; count: number; reducible: number; total: number};
type ProvinceOverview = {province: string; province_total_rows: number; province_eligible_rows: number;
  province_group_count: number | null; province_duplicate_rows: number | null; province_excess_rows: number | null;
  province_share_pct: number | null; top_theme: string | null; top_theme_rows: number | null;
  top_theme_share_pct: number | null; status_label: string};
const excludeLabels: Record<string, string> = {
  blank_content: "正文为空（旧版也排除只含掩码的正文）", short_content: "正文未达到最短字数",
  blank_province: "省份为空", blank_grid: "网格为空", unknown_month: "月份无法识别",
};

type SimilarReview = { source_version: number | null; status: "ok" | "empty" | "partial"; threshold: number;
  observed: number; compared: number; exact_copies: number; missing_key: number; short_content: number;
  long_content: number; comparison_omitted: number; candidate_groups: number; candidate_pairs: number; display_omitted: number; note: string; retained_text_bytes?: number;
  work_units?: number; work_limit?: number; limited_partitions?: number; unlocated_limit_rows?: number;
  completed_texts?: number; uncomputed_texts?: number; scope_eligible?: number; scope_excluded?: number;
  work_requested?: number; distance_unit?: string; denominator_unit?: string; normalization?: string; casefold?: boolean };
type SimilarPair = {province: string; grid: string; theme: string; month?: string; anchor_row: number;
  candidate_row: number; similarity: number};

type SimilarDimension = {province: string; theme: string; month: string | null; group_count: number;
  involved_count: number; leave_one_excess: number; candidate_pairs: number; max_similarity: number | null};

type SimilarPartition = {province: string; grid: string; theme: string; month: string | null;
  status: "ok" | "no_match" | "partial"; candidate_pairs: number | null; max_similarity: number | null};

function SimilarReview({ totals, pairs, groups, partitions }: {
  totals: SimilarReview; pairs: SimilarPair[]; groups?: SimilarDimension[]; partitions?: SimilarPartition[];
}) {
  return <section aria-label="脱敏相似候选">
    <h4>相似候选脱敏核对（不计入精确余量）</h4>
    <p>{totals.note}</p>
    <p>{totals.source_version === null ? "ES 当前取数窗口" : `主表 v${totals.source_version}`} ·
      相似阈值 {totals.threshold} · 授权范围内 {totals.observed} 行</p>
    {totals.distance_unit && totals.distance_unit !== "representative" && <p>
      {totals.distance_unit === "utf8_bytes" ? "UTF‑8 字节距离（历史兼容）" : "Unicode 码点距离"} /
      较长文字码点数 · {totals.normalization === "nfc" ? "NFC 归一化" : "不归一化"} ·
      {totals.casefold ? "忽略大小写" : "区分大小写"}</p>}
    {totals.scope_eligible !== undefined && <p>候选范围 {totals.scope_eligible} 行 · 主题筛除 {totals.scope_excluded ?? 0} 行</p>}
    <p>{totals.status === "partial" ? "不完整 · " : ""}已观察 {totals.candidate_groups} 组、{totals.candidate_pairs} 对；
      {totals.completed_texts === undefined ? `参与比较 ${totals.compared} 个不同文本` :
        `进入比较集 ${totals.compared} 个不同文本，完整统计分区的文本 ${totals.completed_texts} 个`}，
      同文副本 {totals.exact_copies} 行未重复参加</p>
    {totals.status === "empty" && <p>当前授权范围没有记录</p>}
    <p>缺分组键 {totals.missing_key} · 空或短正文 {totals.short_content} · 超长 {totals.long_content} ·
      超比较上限 {totals.comparison_omitted} · 未显示证据 {totals.display_omitted}</p>
    {totals.work_units !== undefined && <p>比较工作 {totals.work_units} / {totals.work_limit} ·
      估算已保留文本及分组 {totals.retained_text_bytes} 字节 · 未完成分区 {totals.limited_partitions} ·
      未能定位分区的受限记录 {totals.unlocated_limit_rows}
      {totals.work_requested !== undefined && totals.work_requested !== totals.work_limit && ` · 请求额度 ${totals.work_requested}`}
      {totals.uncomputed_texts !== undefined && ` · 未完成分区的不同文本 ${totals.uncomputed_texts}`}</p>}
    {partitions && <details>
      <summary>各地区、分区代号与主题的比较覆盖（{partitions.length} 个分区）</summary>
      <p>分区代号仅供本次核对，不能跨期关联。</p>
      {!partitions.length && <p>没有可比较的分区；不补零。</p>}
      <ul>{partitions.slice(0, 20).map((row,i) => <li key={i}>
        {row.province} / {row.grid} / {row.theme}{row.month && ` / ${row.month}`}：
        {row.status === "partial" ? "比较未完成，计数和最高分留空" :
          row.status === "no_match" ? "比较完成，候选 0 对" :
            `候选 ${row.candidate_pairs} 对，最高相似度 ${row.max_similarity?.toFixed(3) ?? "—"}`}
      </li>)}</ul>
      {partitions.length > 20 && <p>此处展开前 20 个分区；完整状态以成品为准。</p>}
    </details>}
    {groups && <details>
      <summary>地区与主题汇总（{groups.length} 行，不按证据前 N）</summary>
      {totals.status === "partial" ? <p>未完成比较，不能提供分组全量。</p> :
        <ul>{groups.slice(0, 20).map((row, index) => <li key={index}>
          {row.province} / {row.theme}{row.month && ` / ${row.month}`}：{row.group_count} 组，
          涉及 {row.involved_count} 条不同代表，余 {row.leave_one_excess}，候选 {row.candidate_pairs} 对，
          最高相似度 {row.max_similarity?.toFixed(3) ?? "—"}。
        </li>)}</ul>}
      {groups.length > 20 && <p>试跑仅展开前 20 行，成品可绑定完整行集。</p>}
    </details>}
    {!!pairs.length && <details open><summary>版本内脱敏证据（{pairs.length} 对）</summary><ul>
      {pairs.map(row => <li key={row.candidate_row}>{row.province} / {row.grid} / {row.theme}
        {row.month ? " / " + row.month : ""}：第 {row.anchor_row} ↔ {row.candidate_row} 行，
        相似度 {row.similarity.toFixed(3)}</li>)}
    </ul></details>}
  </section>;
}

export function SimilarityTrialResult({ data }: {data: Record<string, unknown>}) {
  return <SimilarReview totals={data.similar_review as SimilarReview}
    pairs={(data.similar_evidence_rows ?? []) as SimilarPair[]}
    groups={data.similar_dimension_rows as SimilarDimension[] | undefined}
    partitions={data.similar_partition_rows as SimilarPartition[] | undefined}/>;
}

export function DuplicateTrialResult({ data }: {data: Record<string, unknown>}) {
  const rules = data.exact_rules as Rule;
  const totals = data.exact_totals as Numbers;
  const excluded = data.exact_exclusion_rows as {reason: string; count: number}[];
  const provinces = data.province_summary_rows as Province[];
  const overview = data.province_overview_rows as ProvinceOverview[] | undefined;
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
    {rules.province_additive && overview && <details open>
      <summary>全省精确重复与首位有效主题（province_overview_rows）</summary>
      <p>按全省重复涉及量排序，含兜底。省内占比 = 涉及行数 ÷ 本省全部工单；主题占重复 = 主题涉及行数 ÷ 本省重复涉及行数。不推断无上报地区。</p>
      {overview.length ? <ul>{overview.map(row => <li key={row.province}>
        {row.province || "省份为空"}：{row.province_group_count ?? "—"} 组，涉及 {row.province_duplicate_rows ?? "—"} 行，
        余 {row.province_excess_rows ?? "—"}；全省 {row.province_total_rows} 行，可参与 {row.province_eligible_rows} 行
        {row.province_share_pct === null ? "" : `，省内占比 ${row.province_share_pct}%`}。
        {row.top_theme ? `首位 ${row.top_theme} 涉及 ${row.top_theme_rows} 行，占本省重复 ${row.top_theme_share_pct}%` : row.status_label}
      </li>)}</ul> : <p>当前窗口无可定位省份的上报记录</p>}
    </details>}
    {!!rows.length && <details><summary>精确组明细（展示 {rows.length} 组，隐藏正文）</summary><ul>
      {rows.map((row, index) => <li key={index}>
        {row.province || row.provinces || "省份为空"} / {row.grid || "网格为空"}
        {row.month ? " / " + row.month : ""}：{row.count} 行，{row.order_count} 个工单
        {row.time_count === undefined ? "" : `，${row.time_count} 个创建时刻`}，余 {row.reducible}
      </li>)}
    </ul></details>}
    {data.similar_review ?
      <SimilarityTrialResult data={data}/> :
      <p>相似候选 {Number(data.similar_group_count)} 组，仅供复核，不能和精确余量相加。</p>}
  </section>;
}
