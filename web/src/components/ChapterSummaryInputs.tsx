import { Button, Select } from "antd";
import { useMemo } from "react";
import { sourceReason } from "../projectionInput";
import type { ModuleSchema } from "../types";

export type SummarySources = Record<string, string>;
export type SummaryPicks = Record<string, string[]>;

const fieldLabels: Record<string, string> = {
  items: "分组明细", points: "分期明细", top_coverage: "前 N 个主题构成（不是标签覆盖率）",
  "label_coverage.sample_size": "标签口径的全部记录数", "label_coverage.matched_count": "真实标签命中量",
  "label_coverage.matched_pct": "真实标签命中率（除以全部记录）",
  covered_count: "前 N 主题合计（非标签覆盖率）", "label_coverage.rows": "按标签状态分行",
  share_all_pct: "占全部记录", share_hit_pct: "占已命中记录", display_covered_count: "前 N 个展示主题合计",
  index_total: "全部记录数", hit_total: "已识别记录数", total: "结果总数",
};
const fieldTitle = (field: string) => Object.prototype.hasOwnProperty.call(fieldLabels, field) ? `${fieldLabels[field]} · ${field}` : field;

export function ChapterSummaryInputs({
  definitions, modules, owner, local, locked, sources, picks, initialSources, initialPicks, onChange,
}: {
  definitions: Record<string, Record<string, unknown>>; modules: ModuleSchema[]; owner: string;
  local: boolean; locked: boolean; sources: SummarySources; picks: SummaryPicks;
  initialSources: SummarySources; initialPicks: SummaryPicks;
  onChange: (sources: SummarySources, picks: SummaryPicks) => void;
}) {
  const schemas = useMemo(() => new Map(modules.map(module => [module.name, module])), [modules]);
  const options = useMemo(() => Object.keys(definitions).filter(id => id !== owner).map(id => {
    const problem = definitions[id].module === "aggregate" ? "先组合为具体结果行集"
      : sourceReason(id, owner, definitions, schemas, local, undefined, true);
    const title = definitions[id].title;
    return { value: id, label: (typeof title === "string" && title && title !== id ? `${title}（${id}）` : id)
      + (problem ? ` · ${problem}` : ""), disabled: !!problem };
  }), [definitions, schemas, owner, local]);
  const bind = (alias: string, metric: string) => {
    const next = Object.fromEntries(Object.entries(picks).filter(([key]) => key !== alias));
    if (initialSources[alias] === metric && initialPicks[alias]?.length) next[alias] = initialPicks[alias];
    onChange({ ...sources, [alias]: metric }, next);
  };
  return <>
    <p className="metric-note">图表和摘要可以选同一个指标。再选择使用哪组结果，别把榜单子集当成全部记录。</p>
    {Object.entries(sources).map(([alias, metric]) => {
      const module = schemas.get(String(definitions[metric]?.module));
      const aliasPicks = picks[alias] ?? [];
      const keys = [...new Set([
        ...Object.keys(module?.result_schema?.scalars ?? {}), ...Object.keys(module?.result_schema?.rowSets ?? {}),
        ...(module?.output_fields ?? []), ...aliasPicks,
      ])].filter(key => !["buckets", "payload", "raw", "debug", "query", "id"].includes(key) || aliasPicks.includes(key));
      const changed = initialSources[alias] !== metric;
      return <div className="metric-param" key={alias}>
        <label>来源：{alias}
          <Select aria-label={alias + "的上游指标"} disabled={locked} value={metric} size="small" showSearch
            style={{width: "100%"}} optionFilterProp="label" options={options}
            onChange={mid => bind(alias, mid)}/>
        </label>
        <label>使用的结果字段或行集
          <Select mode="tags" size="small" aria-label={alias + "的取数字段"} disabled={locked}
            style={{width: "100%"}} showSearch optionFilterProp="label" value={aliasPicks}
            options={keys.map(value => ({ value, label: fieldTitle(value) }))}
            placeholder={changed ? "请选择新来源的结果字段" : "不限制字段（沿用当前上游）"}
            onChange={(value: string[]) => {
              const next = Object.fromEntries(Object.entries(picks).filter(([key]) => key !== alias));
              if (value.length) next[alias] = value;
              onChange(sources, next);
            }}/>
        </label>
        {changed && !aliasPicks.length && <p className="metric-note">选好字段后才能保存或试跑，不会默认使用新来源的全部结果。</p>}
        <Button type="link" size="small" disabled={locked} aria-label={"移除来源 " + alias}
          onClick={() => onChange(Object.fromEntries(Object.entries(sources).filter(([key]) => key !== alias)),
            Object.fromEntries(Object.entries(picks).filter(([key]) => key !== alias)))}>移除</Button>
      </div>;
    })}
    <label>新增摘要来源
      <Select<string | null> aria-label="新增摘要来源" size="small" value={null} disabled={locked || Object.keys(sources).length >= 100}
        showSearch optionFilterProp="label" style={{width: "100%"}} placeholder="选择本方案已保存的指标"
        options={options.filter(option => !Object.values(sources).includes(option.value))}
        onChange={metric => {
          if (typeof metric !== "string") return;
          let alias = metric;
          for (let n = 2; Object.prototype.hasOwnProperty.call(sources, alias); n++) alias = `${metric}_${n}`;
          bind(alias, metric);
        }}/>
    </label>
  </>;
}

type PreviewFilter = [join: string, op: string, field: string];
type SearchScope = {
  metric: string; matchedDocuments?: number | null; filters: PreviewFilter[];
  ranking: {fields?: string[]; limit?: number | null; includesOrExcludes?: boolean; depth: number;
    unlistedBucketDocuments?: number; countErrorBound?: number; filters?: PreviewFilter[]}[];
};
type PreviewSource = {
  alias: string; metric: string; scope: "all" | "configured"; selection: "legacy" | "picked"; included: boolean;
  fields: {field: string; kind: string; count?: number; summarySampled?: number; value?: number}[];
  searches: SearchScope[];
  coverage?: Record<string, number | string>;
};
export type SummaryInputsResult = {
  summaryInputs: true; sources: PreviewSource[]; period: string; periodKind: string; numbers: number; minimum: number;
  skippedEnhancements: string[];
};

const operators: Record<string, string> = {
  term: "精确匹配", terms: "匹配一组选项", exists: "必须有值", range: "范围",
  match: "文本匹配", match_phrase: "短语匹配", wildcard: "通配匹配", regexp: "正则匹配", prefix: "前缀匹配",
};
const bounds: Record<string, string> = {gt: "大于", gte: "大于或等于", lt: "小于", lte: "小于或等于"};
function filterLabel([join, op, field]: PreviewFilter) {
  const prefix = join === "must_not" ? "排除：" : join === "should" ? "候选匹配：" : "";
  const operation = op.startsWith("range:") ? `范围（${op.slice(6).split(",").map(key => bounds[key]).join("、")}）` : operators[op];
  return prefix + (field ? field + " · " + operation : "高级筛选（内容已隐藏）");
}

function SearchScopeRules({ search }: {search: SearchScope}) {
  return <details open>
    <summary>{search.metric} · 真实取数规则</summary>
    {typeof search.matchedDocuments === "number" && <p>筛选后匹配文档：{search.matchedDocuments}，不是榜单已列行数。</p>}
    {search.filters.length > 0 && <p>筛选字段：{search.filters.map(filterLabel).join("；")}（值已脱敏）</p>}
    {search.ranking.length > 0 && <ul>
      {search.ranking.map((rule, index) => <li key={index}>
        {rule.depth > 0 ? "每个上级分组内 · " : ""}
        {rule.filters ? `分组筛选：${rule.filters.map(filterLabel).join("；")}（值已脱敏）` : <>
          {rule.fields?.join(" + ") || "分组"}：{rule.limit == null ? "保留上限未核对" : `最多返回 ${rule.limit} 个分组`}
          {rule.includesOrExcludes ? " · 另有限制参与分组的值（值已脱敏）" : ""}
          {typeof rule.unlistedBucketDocuments === "number" ? ` · 未列入榜单的分组计数 ${rule.unlistedBucketDocuments}` : ""}
          {typeof rule.countErrorBound === "number" && rule.countErrorBound !== 0 ?
            rule.countErrorBound < 0 ? " · 计数误差未知" : ` · 分组计数误差上界 ${rule.countErrorBound}` : ""}
        </>}
      </li>)}
    </ul>}
  </details>;
}

export function ChapterSummaryInputsPreview({ data }: {data: SummaryInputsResult}) {
  const periodNotes: Record<string, string> = {
    upstream: "来自名为“账期”的上游结果，只代表该来源实际返回的月份",
    window: "来自当前试跑时间范围",
    target: "当前只知道方案目标月份，不把它当成累计期",
    unknown: "没有可核对的账期，请检查上游的时间范围",
  };
  const meaning: Record<string, string> = {
    missing: "当前结果没有此字段", empty: "有此字段，当前为空", excluded: "按摘要规则未纳入",
    hidden: "值已脱敏，不显示原文或样本",
  };
  return <section aria-label="章节摘要脱敏输入" className="metric-result" role="status">
    <strong>摘要输入（未调用模型，未保存）</strong>
    <p>账期：{data.period || "未知"} · {periodNotes[data.periodKind]}</p>
    <p>摘要识别到 {data.numbers} 个数字，需要至少 {data.minimum} 个。只显示字段、行数和部分汇总数。</p>
    {!!data.skippedEnhancements.length && <p>以下上游只计算数据，未运行其可选模型解释：{data.skippedEnhancements.join("、")}</p>}
    {!data.sources.length && <p>还没有绑定摘要来源。</p>}
    {data.sources.map(source => <div key={source.alias} className="metric-param">
      <strong>{source.alias} · {source.metric}</strong>
      <p>{source.scope === "all" ? "上游设为全部数据（仍受该指标自身的条件约束）" : "按上游指标配置的筛选、范围与行集"}
        {source.selection === "legacy" ? " · 沿用旧配置，不限制字段" : ""}
        {!source.included ? " · 当前没有纳入摘要的结果" : ""}</p>
      {source.fields.length > 0 && <ul>{source.fields.map(field => <li key={field.field}>
        {fieldTitle(field.field)}：{field.kind === "rows"
          ? `${field.count} 行${typeof field.summarySampled === "number" && field.summarySampled < (field.count ?? 0)
            ? `，摘要列表规则最多选用其中 ${field.summarySampled} 行` : ""}（预览不展示行内容）`
          : field.kind === "aggregate" ? `${field.value}${field.field.endsWith("_pct") ? "%" : ""}` : meaning[field.kind]}
      </li>)}</ul>}
      {source.searches.map(search => <SearchScopeRules key={search.metric} search={search}/>)}
      {!source.searches.length && <p>没有可从该来源核实的 Elasticsearch 筛选或榜单规则。</p>}
      {source.coverage && <p>该来源的覆盖口径：{Object.entries(source.coverage).map(([label, value]) => `${label} ${value}`).join("；")}</p>}
    </div>)}
  </section>;
}
