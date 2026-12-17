import type { PoolField } from "../useProfile";
import { records } from "../metricEdit";

type Definition = Record<string, unknown>;
const choices: [string,string][] = [
  ["count","记录数"],["sum","求和"],["avg","均值"],["distinct","精确去重"],["min","最小值"],["max","最大值"],
  ["present","有值行数"],["missing","缺失行数"],["valid_pct","有效率"],["weighted_avg","加权平均"],["weighted_sum","加权和"],
  ["weight_total","权重合计"],["pair_missing","权重或值有缺失"],["percentile","分位数"],
  ["var_pop","总体方差"],["var_samp","样本方差"],["stddev_pop","总体标准差"],["stddev_samp","样本标准差"],
  ["key_count","业务键行数"],["key_missing","缺失业务键"],["key_distinct","去重业务键"],["duplicate_groups","重复业务键组"],
  ["extra_rows","超额重复行"],["duplicate_rows","参与重复的行"],["extra_pct","超额重复率"],["duplicate_pct","重复行占比"],
];
const predicates = [["eq","等于"],["ne","不等于"],["in","在列表中"],["lt","小于"],["lte","小于等于"],
  ["gt","大于"],["gte","大于等于"],["is_null","为空"],["not_null","不为空"]];
const keyed = new Set(["key_count","key_missing","key_distinct","duplicate_groups","extra_rows","duplicate_rows","extra_pct","duplicate_pct"]);
const weighted = new Set(["weighted_avg","weighted_sum","weight_total","pair_missing"]);
const integers = new Set(["count","distinct","present","missing","key_count","key_missing","key_distinct","duplicate_groups","extra_rows","duplicate_rows","pair_missing"]);
const strictNumber = (types: string) => /^(?:integer|short|long|number|float|double|decimal)$/u.test(types);
const str = (value: unknown) => String(value ?? "");
const patch = (item: Definition, key: string, value: unknown) => {
  const next = { ...item }; if (value === undefined || value === "") delete next[key]; else next[key] = value; return next;
};

export function SavedAggregateFields({ fields, value, onChange, disabled }: {
  fields: PoolField[]; value: Definition; onChange: (next:Definition)=>void; disabled: boolean;
}) {
  const change=(key:string, option:unknown)=>onChange(patch(value,key,option));
  const input=(item:Definition,key:string,label:string,update:(next:Definition)=>void,type="text",lower?:number,upper?:number)=>
    <label><span>{label}</span><input type={type} aria-label={label} value={str(item[key])} min={lower} max={upper}
      onChange={e=>update(patch(item,key,type==="number"&&e.target.value!==""?Number(e.target.value):e.target.value))}/></label>;
  const select=(item:Definition,key:string,label:string,update:(next:Definition)=>void,options:string[][],empty="不指定")=>
    <label><span>{label}</span><select aria-label={label} value={str(item[key])} onChange={e=>update(patch(item,key,e.target.value))}>
      <option value="">{empty}</option>{options.map(([k,title])=><option key={k} value={k}>{title}</option>)}
    </select></label>;
  const pool=fields.map(f=>[f.name,f.alias||f.name]);
  const dates=fields.filter(f=>["date","datetime"].includes(f.type)).map(f=>[f.name,f.alias||f.name]);
  const updateAt=(items:Definition[],i:number,item:Definition)=>items.map((entry,j)=>i===j?item:entry);
  const parse=(field:string,text:string)=>{
    const type=fields.find(f=>f.name===field)?.type ?? "";
    return strictNumber(type) && text.trim()!=="" && Number.isFinite(Number(text)) ? Number(text)
      : type==="boolean" && ["true","false"].includes(text) ? text==="true" : text;
  };
  const filterRows=(of:unknown, label:string, apply:(items:Definition[])=>void)=>{
    const rows=records(of);
    return <fieldset><legend>{label}</legend>
      {rows.map((row,i)=>{
        const put=(item:Definition)=>apply(updateAt(rows,i,item));
        const needsValue=!["is_null","not_null"].includes(str(row.op));
        return <div className="measure-line" key={i}>
          {select(row,"field",`${label}字段 ${i+1}`,item=>put({...item,value:undefined}),pool)}
          {select(row,"op",`${label}比较 ${i+1}`,item=>put({...item,value:undefined}),predicates)}
          {needsValue && <label>条件值<input aria-label={`${label}值 ${i+1}`}
            value={Array.isArray(row.value)?row.value.join(","):str(row.value)}
            onChange={e=>put({...row,value:row.op==="in"?e.target.value.split(",").map(x=>parse(str(row.field),x.trim())):parse(str(row.field),e.target.value)})}/></label>}
          <button type="button" onClick={()=>apply(rows.filter((_,j)=>i!==j))}>删除条件</button>
        </div>;
      })}
      <button type="button" disabled={!pool.length || rows.length>=16}
        onClick={()=>apply([...rows,{field:pool[0][0],op:"eq",value:""}])}>添加条件</button>
    </fieldset>;
  };
  const measures=records(value.measures), dimensions=records(value.dimensions), sort=records(value.sort);
  const sortFields = [...dimensions,...measures].map(d=>[str(d.key),str(d.label||d.key)]);
  const period=(value.period as Definition|undefined) ?? {};
  return <fieldset className="measure-options" disabled={disabled}>
    <legend>已有聚合参数</legend>
    <p>保留现有的输出名称与字段键，修改统计字段、分组、条件和取数范围后，引用此指标的块一同更新。</p>
    {amountOptions()}
    {dimensions.map((item,i)=><div className="measure-line" key={str(item.key)}>
      {select(item,"field",`分组字段 ${i+1}`,d=>change("dimensions",updateAt(dimensions,i,d)),pool)}
      {dates.some(([name])=>name===item.field) && select(item,"grain",`时间粒度 ${i+1}`,d=>change("dimensions",updateAt(dimensions,i,d)),
        [["day","日"],["week","周"],["month","月"],["quarter","季"],["year","年"],["instant","原值"]])}
    </div>)}
    {measures.map((item,i)=>{
      const op=str(item.op), update=(m:Definition)=>change("measures",updateAt(measures,i,m));
      return <fieldset key={str(item.key)}><legend>{str(item.label || item.key)}</legend>
        {select(item,"op",`计算方式 ${i+1}`,m=>{
          const next=str(m.op), copy={...m};delete copy.precision;
          if (!keyed.has(next)) delete copy.keys; else delete copy.field;
          if (!weighted.has(next)) delete copy.weight;
          if (next!=="percentile") delete copy.percentile;
          update(copy);
        },choices)}
        {!keyed.has(op) && select(item,"field",`统计字段 ${i+1}`,update,pool)}
        {keyed.has(op) && <label>业务键<select multiple aria-label={`业务键 ${i+1}`} value={Array.isArray(item.keys)?item.keys.map(String):[]}
          onChange={e=>update({...item,keys:Array.from(e.target.selectedOptions,o=>o.value)})}>
          {pool.map(([k,l])=><option key={k} value={k}>{l}</option>)}
        </select></label>}
        {weighted.has(op) && select(item,"weight",`权重字段 ${i+1}`,update,pool)}
        {op==="percentile" && input(item,"percentile",`百分位 ${i+1}`,update,"number",0,100)}
        {!integers.has(op) && input(item,"precision",`计算精度 ${i+1}`,update,"number",0,10)}
        {filterRows(item.where,`度量条件 ${i+1}`,where=>update(patch(item,"where",where.length?where:undefined)))}
      </fieldset>;
    })}
    {filterRows(value.filters,"筛选",filters=>change("filters",filters))}
    <fieldset><legend>排序与覆盖范围</legend>
      {sort.map((item,i)=><div className="measure-line" key={i}>
        {select(item,"key",`排序字段 ${i+1}`,d=>change("sort",updateAt(sort,i,d)),sortFields)}
        {select(item,"order",`排序方向 ${i+1}`,d=>change("sort",updateAt(sort,i,d)),[["asc","升序"],["desc","降序"]])}
        <button type="button" onClick={()=>change("sort",sort.filter((_,j)=>i!==j))}>移除此排序</button>
      </div>)}
      <button type="button" disabled={sort.length>=sortFields.length || sort.length>=12}
        onClick={()=>{const key=sortFields.find(([name])=>!sort.some(s=>s.key===name))?.[0];if(key)change("sort",[...sort,{key,order:"asc"}])}}>添加排序</button>
      <label><input type="checkbox" checked={value.full_group_totals===true}
        onChange={e=>change("full_group_totals",e.target.checked)}/>保留全量分组总计</label>
    </fieldset>
    <fieldset><legend>账期范围</legend>
      {select(period,"field","账期字段",p=>change("period",p.field?p:undefined),dates)}
      {input(value,"timezone","统计时区（如 +08:00）",onChange)}
      {!!period.field && <>{input(period,"start","账期起始",p=>change("period",p))}
        {input(period,"end","账期结束",p=>change("period",p))}</>}
    </fieldset>
  </fieldset>;

  function amountOptions() {
    return input(value,"limit","指标取数条数",onChange,"number",1,100000);
  }
}
