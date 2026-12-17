import { checked, comparisons, condition, measuresFor, numeric, pairs, presets, stats } from "../aggregateMeasures";
import type { PoolField } from "../useProfile";
import "./FileAnalysis.css";

type Values = Record<string, unknown>;
const dates = (f: PoolField) => ["date", "datetime"].includes(f.type);
const supported = (f: PoolField) => numeric(f) || dates(f) || ["string", "keyword", "boolean"].includes(f.type);
const choice = (f: PoolField) => [f.name, f.alias ? `${f.alias} · ${f.name}` : f.name];
const operations = [
  ...presets,
  ["count", "记录数"], ["present", "有值的行数"], ["sum", "求和"], ["avg", "均值"], ["distinct", "精确去重数"],
];
const grains = [["month", "月"], ["day", "日"], ["week", "周（一至日）"], ["quarter", "季"], ["year", "年"]];

export function aggregateParams(fields: PoolField[], draft: Values): Values {
  const op = String(draft.op || "count");
  const field = op === "count" ? undefined : fields.find(f => f.name === draft.column);
  const custom = presets.some(([key]) => key === op) ? measuresFor(fields, draft) : null;
  if (custom?.error) return {};
  if (!custom && ((op !== "count" && !field) || (field && ["sum", "avg"].includes(op) && !numeric(field)))) return {};
  const group = fields.find(f => f.name === draft.group);
  const extras = pairs(draft.extraGroups);
  const names = [group?.name,...extras.map(g=>g.field)];
  const limit = draft.displayLimit === "" || draft.displayLimit === undefined ? undefined : Number(draft.displayLimit);
  if (limit !== undefined && (!Number.isSafeInteger(limit) || limit<1 || limit>100000)) return {};
  if (group && (new Set(names).size!==names.length || extras.some(e=>!fields.some(f=>f.name===e.field)))) return {};
  const filter = fields.find(f => f.name === draft.filter);
  const filters = [];
  if (filter) {
    const predicate = condition(filter, draft.comparison, draft.filterValue);
    if (!predicate) return {};
    filters.push(predicate);
  }
  const label = String(draft.label || "").trim() || operations.find(pair => pair[0] === op)?.[1];
  const unit = String(draft.unit || "").trim();
  const grain = group && dates(group) ? (draft.grain || "month") : undefined;
  const result: Values = {
    measures: custom?.rows ?? [{ key: "value", label, unit, op: op === "present" ? "count" : op, field: field?.name }],
  };
  if (group) {
    result.dimensions = [{ key: "group", field: group.name, label: group.alias || group.name, grain },
      ...extras.map((g,i)=>{
        const f=fields.find(f=>f.name===g.field)!;
        return {key:"group_"+(i+2),field:f.name,label:f.alias||f.name,grain:dates(f)?(g.grain||"month"):undefined};
      })];
    if (limit !== undefined) result.limit=limit;
    if (extras.length || limit !== undefined) result.full_group_totals=true;
    if (draft.order) result.sort = [{ key: custom?.rows[0].key || "value", order: draft.order }];
  }
  if (filters.length) result.filters = filters;
  return result;
}

export function AggregateFields({ fields, draft, change, disabled }: {
  fields: PoolField[];
  draft: Values;
  change: (draft: Values) => void;
  disabled: boolean;
}) {
  const pool = fields.filter(supported);
  const op = String(draft.op || "count");
  const custom = presets.some(([key]) => key === op) ? measuresFor(pool, draft) : null;
  const entries = pairs(draft.entries);
  const extraGroups=pairs(draft.extraGroups);
  const chosen=new Set([draft.group,...extraGroups.map(g=>g.field)]);
  const patchGroup=(i:number,patch:Values)=>change({...draft,extraGroups:extraGroups.map((g,j)=>i===j?{...g,...patch}:g)});
  const up=(i:number)=>{
    const next=[...extraGroups];
    if(i===0){
      const top=next[0];
      next[0]={field:draft.group,grain:draft.grain};
      change({...draft,group:top.field,grain:top.grain,extraGroups:next});
    }else{
      [next[i-1],next[i]]=[next[i],next[i-1]];
      change({...draft,extraGroups:next});
    }
  };
  const scoped = (i: number, patch: Values) => change({ ...draft, entries: entries.map((entry, j) => j === i ? { ...entry, ...patch } : entry) });
  const columns = ["sum", "avg"].includes(op) ? pool.filter(numeric) : pool;
  const filter = pool.find(f => f.name === draft.filter);
  const select = (key: string, label: string, options: string[][], fallback = "", reset: Values = {}) => (
    <label><span>{label}</span>
      <select aria-label={label} disabled={disabled} value={String(draft[key] || fallback)}
        onChange={e => change({ ...draft, ...reset, [key]: e.target.value })}>
        {options.map(([value, text]) => <option key={value} value={value}>{text}</option>)}
      </select>
    </label>
  );
  const input = (key: string, label: string, hint: string) => (
    <label><span>{label}</span>
      <input aria-label={label} disabled={disabled} value={String(draft[key] ?? "")} placeholder={hint}
        maxLength={key === "filterValue" ? 256 : 40} onChange={e => change({ ...draft, [key]: e.target.value })} />
    </label>
  );
  return (
    <div className="file-analysis">
      <p>仅统计当前方案允许的数据。{custom?.note || "计数与去重排除空值，零计入均值。"}</p>
      <div className="file-analysis-grid aggregate-grid">
        {select("op", "统计方式", operations, "count", { unit: "", stats: stats.map(([k]) => k), basis: "both",
          percentiles: "25, 50, 75", keys: [], entries: [{ name: "", method: "count" }] })}
        {!["count", "keys", "conditional"].includes(op) && select("column", "统计字段", [["", columns.length ? "选择字段" : "没有可用字段"], ...columns.map(choice)])}
        {op === "weighted" && select("weight", "权重字段", [["", "选择权重"], ...pool.filter(numeric).map(choice)])}
        {op === "spread" && select("basis", "统计口径", [["both", "总体与样本"], ["pop", "总体"], ["samp", "样本"]], "both")}
        {op === "percentiles" && input("percentiles", "百分位", "如 25, 50, 75, 90.5")}
        {["statistics", "keys"].includes(op) && <fieldset className="measure-options" disabled={disabled}>
          <legend>{op === "keys" ? "业务键（可多选）" : "运算（可多选）"}</legend>
          {(op === "keys" ? pool.map(choice) : stats).map(([v, name]) => {
            const prop = op === "keys" ? "keys" : "stats";
            const list = checked(draft[prop]);
            return <label key={v}><input type="checkbox" checked={list.includes(v)}
              onChange={e => change({ ...draft, [prop]: e.target.checked ? [...list, v] : list.filter(x => x !== v) })} />{name}</label>;
          })}
        </fieldset>}
        {op !== "conditional" && input("label", custom ? "列名前缀" : "结果名称", "可选")}
        {!["keys", "coverage"].includes(op) && input("unit", "结果单位", "可选，如元")}
        {select("group", "按字段分组", [["", "不分组"], ...pool.map(choice).filter(([k])=>!extraGroups.some(g=>g.field===k))], "", { order: "", extraGroups: [], displayLimit: "" })}
        {pool.some(f => f.name === draft.group && dates(f)) && select("grain", "时间粒度", grains, "month")}
        {!!draft.group && select("order", "排序方式", [["", "按分组升序"], ["desc", "统计值从大到小"], ["asc", "统计值从小到大"]])}
        {select("filter", "筛选字段", [["", "不额外筛选"], ...pool.map(choice)], "", { comparison: "eq", filterValue: "" })}
        {filter && select("comparison", "筛选条件", comparisons(filter), "eq")}
        {filter && !["is_null", "not_null"].includes(String(draft.comparison)) &&
          (filter.type === "boolean" ? select("filterValue", "筛选值", [["", "请选择"], ["true", "是"], ["false", "否"]])
          : input("filterValue", "筛选值", dates(filter) ? "如 2026-01-01" : "请输入匹配值"))}
      </div>
      {!!draft.group&&<fieldset className="measure-options" disabled={disabled}>
        <legend>多维分组</legend>
        {extraGroups.map((g,i)=><div className="measure-line" key={i}>
          <select aria-label={"分组维度 "+(i+2)} value={String(g.field||"")}
            onChange={e=>patchGroup(i,{field:e.target.value,grain:undefined})}>
            <option value="">选择分组维度</option>
            {pool.filter(f=>f.name===g.field||!chosen.has(f.name)).map(f=><option value={f.name} key={f.name}>{choice(f)[1]}</option>)}
          </select>
          {pool.some(f=>f.name===g.field&&dates(f))&&<select aria-label={"时间粒度 "+(i+2)} value={String(g.grain||"month")}
            onChange={e=>patchGroup(i,{grain:e.target.value})}>
            {grains.map(([v,label])=><option value={v} key={v}>{label}</option>)}
          </select>}
          <button type="button" disabled={!g.field} aria-label={"上移分组维度 "+(i+2)} onClick={()=>up(i)}>上移</button>
          <button type="button" aria-label={"移除分组维度 "+(i+2)} onClick={()=>change({...draft,extraGroups:extraGroups.filter((_,j)=>i!==j)})}>移除</button>
        </div>)}
        <div className="measure-line">
          <button type="button" disabled={extraGroups.length>=5||extraGroups.some(g=>!g.field)||!pool.some(f=>!chosen.has(f.name))}
            onClick={()=>change({...draft,extraGroups:[...extraGroups,{}]})}>增加分组维度</button>
          <label>展示组数上限 <input type="number" min="1" max="100000" aria-label="展示组数上限"
            value={String(draft.displayLimit??"")} placeholder="不限" onChange={e=>change({...draft,displayLimit:e.target.value})} /></label>
        </div>
        <p className="metric-note">按完整组合汇总再排序、限行；空维度单独成组。全量合计仅适用于可加度量。</p>
      </fieldset>}
      {op === "conditional" && <ConditionalRows entries={entries} pool={pool} disabled={disabled}
        edit={scoped} replace={entries => change({ ...draft, entries })} />}
      {custom?.error && <p role="alert" className="metric-error">{custom.error}</p>}
    </div>
  );
}

function ConditionalRows({ entries, pool, disabled, edit, replace }: {
  entries: Values[]; pool: PoolField[]; disabled: boolean;
  edit: (i: number, patch: Values) => void; replace: (next: Values[]) => void;
}) {
  const options = (items: string[][]) => items.map(([k, v]) => <option key={k} value={k}>{v}</option>);
  return <fieldset disabled={disabled} className="measure-options">
    <legend>局部度量</legend>
    {entries.map((row, i) => {
      const n = i + 1;
      const conditions = pairs(row.conditions);
      const update = (j: number, patch: Values) =>
        edit(i, { conditions: conditions.map((item, k) => j === k ? { ...item, ...patch } : item) });
      return <div className="measure-entry" key={i}>
        <input aria-label={'度量名称 ' + n} maxLength={40} placeholder="度量名称" value={String(row.name || '')}
          onChange={e => edit(i, { name: e.target.value })} />
        <select aria-label={'度量运算 ' + n} value={String(row.method)} onChange={e => edit(i, { method: e.target.value })}>
          {options([['count', '记录数'], ...stats])}
        </select>
        {row.method !== 'count' && <select aria-label={'度量字段 ' + n} value={String(row.column || '')}
          onChange={e => edit(i, { column: e.target.value })}>
          {options([['', '数值字段'], ...pool.filter(numeric).map(choice)])}
        </select>}
        {conditions.map((item, j) => {
          const f = pool.find(v => v.name === item.field);
          const suffix = ' ' + n + '-' + (j + 1);
          return <div key={j} className="measure-line">
            <select aria-label={'条件字段' + suffix} value={String(item.field || '')}
              onChange={e => update(j, { field: e.target.value, value: '', op: 'eq' })}>
              {options([['', '条件字段'], ...pool.map(choice)])}
            </select>
            {f && <select aria-label={'比较' + suffix} value={String(item.op || 'eq')}
              onChange={e => update(j, { op: e.target.value })}>{options(comparisons(f))}</select>}
            {f && !['is_null', 'not_null'].includes(String(item.op)) && (f.type === 'boolean'
              ? <select aria-label={'条件值' + suffix} value={String(item.value || '')}
                  onChange={e => update(j, { value: e.target.value })}>{options([['', '选择'], ['true', '是'], ['false', '否']])}</select>
              : <input aria-label={'条件值' + suffix} placeholder="匹配值" value={String(item.value || '')}
                  onChange={e => update(j, { value: e.target.value })} />)}
            <button type="button" onClick={() => edit(i, { conditions: conditions.filter((_, k) => k !== j) })}>移除条件</button>
          </div>;
        })}
        <div className="measure-line">
          <button type="button" disabled={conditions.length >= 16}
            onClick={() => edit(i, { conditions: [...conditions, {}] })}>加条件</button>
          <button type="button" disabled={entries.length >= 12}
            onClick={() => replace([...entries, { ...row, name: '' }])}>复制度量</button>
          <button type="button" disabled={entries.length === 1}
            onClick={() => replace(entries.filter((_, k) => k !== i))}>删除度量</button>
        </div>
      </div>;
    })}
    <button type="button" disabled={entries.length >= 12} onClick={() => replace([...entries, { method: 'count' }])}>新增度量</button>
  </fieldset>;
}
