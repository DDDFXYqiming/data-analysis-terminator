import { chartCell, isRow, type Row } from "./chartData.ts";

const plain = new Intl.NumberFormat("en-US",{maximumFractionDigits:2});
const currency = new Intl.NumberFormat("en-US",{minimumFractionDigits:2,maximumFractionDigits:2});
const numeric = (v: unknown): v is number => typeof v==="number" && Number.isFinite(v);
function display(value:unknown,signed=false,suffix="",money=false) {
  if (!numeric(value)) return "—";
  const text=(money?currency:plain).format(value).replace(/^-0([.]00)?$/,"0$1");
  return (signed && value>=.005 ? "+" : "") + text + suffix;
}

type Grid = { labels:string[]; cells:unknown[][]; summary?:Set<number> };

function period(rows:Row[],cfg:Row):Grid {
  const pct=cfg.format==="percent", money=cfg.format==="money";
  const pairs=[["prev","环比"],["year","同比"]];
  if (cfg.year_first) pairs.reverse();
  const hasGroup=rows.some(row=>row.group!=null&&row.group!=="全部");
  const labels=hasGroup?["对象","本期","本期值"]:["本期","本期值"];
  for(const [,title] of pairs) {
    if(cfg.base!==false)labels.push(title+"基期",title+"基值");
    if(cfg.delta!==false)labels.push(title+(pct?"差值（百分点）":"差额"));
    labels.push(title+"增幅");
  }
  const cells=rows.map(row=>{
    if(!["period","value","prev_state","year_state"].every(k=>Object.prototype.hasOwnProperty.call(row,k)))
      throw Error("同环比需要已对齐的周期对比结果");
    const states=[...new Set([row.coverage,row.state].filter(x=>x&&x!=="完整"&&x!=="有值"))];
    const current=display(row.value,false,pct?"%":"",money)+(states.length?"（"+states.join("，")+"）":"");
    const line=hasGroup?[row.group,row.period,current]:[row.period,current];
    for(const [prefix] of pairs){
      if(cfg.base!==false)line.push(row[prefix+"_period"],display(row[prefix+"_value"],false,pct?"%":"",money));
      if(cfg.delta!==false)line.push(display(row[prefix+"_delta"],true,"",money));
      const state=row[prefix+"_state"],growth=display(row[prefix+"_pct"],true,"%");
      line.push(state==="可比"?growth:growth+"（"+state+"）");
    }
    return line;
  });
  return {labels,cells};
}

function targets(rows:Row[],data:Row,cfg:Row):Grid {
  if(!["lower","upper"].includes(String(data.direction))||!isRow(data.totals)||!Array.isArray(data.rows))
    throw Error("目标对照需要目标达成结果及方向");
  if(Array.isArray(data.duplicate_keys)&&data.duplicate_keys.length)throw Error("同一分组重复，无法核对目标，请先去重");
  const upper=data.direction==="upper";
  const labels=["对象","实际",upper?"上限":"目标","实际−目标","达成率",upper?"待降低":"待补","状态","单位"];
  const line=(name:unknown,row:Row,total=false)=>{
    const a=row.actual,b=row.target,valid=numeric(a)&&numeric(b);
    const gap=row[total?"total_gap":"gap"],rate=row[total?"total_rate":"rate"];
    const status=!numeric(a)&&!numeric(b)?"缺实际与目标":!numeric(a)?"缺实际":!numeric(b)?"缺目标":
      !numeric(gap)?"缺少缺口":!b?(gap?"零目标·未达":"零目标·达标"):gap?"未达":upper||a===b?"达标":"超额";
    return [name,display(a),display(b),valid?display(a-b,true):"—",
      upper?"不适用":valid&&numeric(rate)&&b?display(rate*100,false,"%"):"不可算",
      valid?display(gap):"—",status,row.unit||cfg.unit];
  };
  const cells=rows.map(row=>line(row.group,row)),t=data.totals;
  const summary=new Set<number>();
  if(rows.length && cfg.total!==false){
    const units=new Set(data.rows.filter(isRow).map(r=>r.unit).filter(Boolean));
    const unit=units.size===1?[...units][0]:cfg.unit;
    summary.add(cells.length);
    cells.push(numeric(t.total_gap)&&units.size<=1&&!data.unit_conflict ? line("总计（完整配对组）",{...t,unit},true)
      : ["总计",null,null,null,null,null,t.total_gap_status||"无可比合计",null]);
    if(numeric(t.per_group_gap)&&t.complete&&units.size<=1&&!data.unit_conflict){
      summary.add(cells.length);
      cells.push(["逐组待改善",null,null,null,null,display(t.per_group_gap),"不抵消",unit]);
    }
  }
  return {labels,cells,summary};
}

function grouped(rows:Row[],original:Row[],cfg:Row,limit:number):Grid {
  const [group,kind,name,value]=["group","kind","name","value"].map((key,i)=>String(cfg[key]||["region","row_kind","store","amount"][i]));
  if(new Set([group,kind,name,value]).size!==4)throw Error("分组、行类型、明细名称和数值需绑定不同列");
  const groups=new Map<unknown,Row[]>(),subs=new Map<unknown,Row>(),totals:Row[]=[];
  const detail=new Set(rows);
  for (const row of original){
    const role=chartCell(row,kind),parent=chartCell(row,group);
    if(role==="total"||role==="总计"){totals.push(row);continue}
    if(!numeric(parent)&&!(typeof parent==="string"&&parent))throw Error("明细或小计缺少分组键");
    if(role==="subtotal"||role==="小计"){
      if(subs.has(parent))throw Error("同一组存在多个小计");
      subs.set(parent,row);
    }else if(role==="detail"||role==="明细"){
      if(detail.has(row)){
        const items=groups.get(parent)??[];
        items.push(row);groups.set(parent,items);
      }
    }else throw Error("需要明确的行类型 detail、subtotal 或 total");
  }
  if(totals.length>1)throw Error("来源包含重复总计");
  const cells:unknown[][]=[],summary=new Set<number>(),top=Number(cfg.top||limit);
  const order=(row:Row)=>{
    const v=chartCell(row,value);
    return numeric(v)?(cfg.sort==="asc"?v:-v):Infinity;
  };
  for(const [parent,items] of groups){
    if(limit<=0)break;
    if(cfg.sort!=="source")items.sort((a,b)=>order(a)-order(b));
    const shown=items.slice(0,Math.min(top,limit));
    limit-=shown.length;
    for(const row of shown)cells.push([parent,chartCell(row,name),display(chartCell(row,value))]);
    if(cfg.subtotal!==false){
      summary.add(cells.length);
      cells.push([parent,"小计（全组）",subs.has(parent)?display(chartCell(subs.get(parent)!,value)):"未提供"]);
    }
  }
  if(cells.length&&cfg.total!==false){
    summary.add(cells.length);
    cells.push(["全部","总计（全量）",totals.length?display(chartCell(totals[0],value)):"未提供"]);
  }
  return {labels:["分组","明细","数值"],cells,summary};
}

const monthLabel=/^(?!0000)[0-9]{4}-(?:0[1-9]|1[0-2])$/;
const own=(row:Row,key:string)=>Object.prototype.hasOwnProperty.call(row,key);

function scalarOrder(left:string,right:string){
  const a=Array.from(left,x=>x.codePointAt(0)!);
  const b=Array.from(right,x=>x.codePointAt(0)!);
  for(let i=0;i<Math.min(a.length,b.length);i++)if(a[i]!==b[i])return a[i]-b[i];
  return a.length-b.length;
}

export function joinMonthLayout(value:unknown):Row|null{
  if(typeof value!=="string"||value.length>8192)return null;
  try { const shape=JSON.parse(value); return isRow(shape)?shape:null; } catch { return null; }
}

function joinedMonths(data:unknown,config:Row,settings:Row){
  const shape=isRow(data)?joinMonthLayout(data._join_view):null;
  if(!isRow(data)||!shape||!isRow(data.rowset_coverage)
      ||data.rowset_coverage.rows!=="complete"||data.complete!==true||data.approximate||data.truncated
      ||data.rows_omitted||data._error||Array.isArray(data.truncatedRowSets)&&data.truncatedRowSets.includes("rows"))
    throw Error("按月展开需要完整的复合键关联结果，请重新取真实数据");
  if(![null,undefined,"","rows"].includes(config.rows as string|null|undefined)||"row_filter" in config||config.table_rank_window)
    throw Error("按月展开仅读取完整关联行集 rows；取消正文行筛选或排名窗口");
  const keys=shape.keys;
  const known=shape.measures;
  const monthKey=settings.month_key;
  const measures=settings.month_measures;
  if(!Array.isArray(keys)||keys.length<2||keys.length>4||typeof monthKey!=="string"||!keys.includes(monthKey)
      ||!Array.isArray(known)||!Array.isArray(measures)||measures.length<1||measures.length>3
      ||measures.some(m=>typeof m!=="string"||!known.includes(m))||new Set(measures).size!==measures.length)
    throw Error("按月展开请选择一个已发布的月份键及 1–3 个关联度量");
  if(!Array.isArray(data.rows))throw Error("未取得关联结果的实际 rows");
  const objects=(keys as string[]).filter(k=>k!==monthKey);
  const groups=new Map<string,{identity:string[];byMonth:Map<string,{index:number;values:(number|null)[]}>}>();
  const months=new Set<string>();
  data.rows.forEach((row,i)=>{
    const index=i+1;
    const month=isRow(row)?row[monthKey]:null;
    if(typeof month!=="string"||month.length!==7||!monthLabel.test(month)||!isRow(row))
      throw Error(`关联结果第 ${index} 行不是明确 YYYY-MM 月份；未猜测期间`);
    const rawIdentity=objects.map(k=>row[k]);
    if(rawIdentity.some(v=>typeof v!=="string"||!v.trim()))
      throw Error(`关联结果第 ${index} 行对象键缺失或非文本，不能旋转`);
    if(measures.some(m=>!own(row,m)||row[m]!==null&&!numeric(row[m])))
      throw Error(`关联结果第 ${index} 行缺少已选度量或值并非数值`);
    const identity=rawIdentity as string[], location=JSON.stringify(identity);
    const group=groups.get(location)??{identity,byMonth:new Map()};
    const prior=group.byMonth.get(month);
    if(prior)throw Error(`第 ${prior.index} 和 ${index} 行的对象月份键重复，未进行汇总`);
    group.byMonth.set(month,{index,values:measures.map(m=>row[m] as number|null)});
    groups.set(location,group);
    months.add(month);
    const width=months.size*measures.length;
    if(width>80||groups.size>2000||width*groups.size>60000)
      throw Error("按月展开的行列超出展示上限，请缩小上游范围或减少度量；未裁剪");
  });
  if(config.limit!=null&&!config.limit_unbounded&&groups.size>Number(config.limit))
    throw Error("正文行数上限不足以展示展开后的完整对象，请调高或选全部返回行；未裁剪");
  const titles=new Map<string,string>();
  if(Array.isArray(config.columns))for(const column of config.columns)if(isRow(column)&&typeof column.key==="string"&&column.label)
    titles.set(column.key,String(column.label));
  const units=isRow(data.units)?data.units:{};
  const dynamic=Array.from(months).sort().flatMap(month=>measures.map((m,index)=>{
    const key=`_month_${month}_${m}`;
    const label=month+" · "+(titles.get(m)??m)+(units[m]?`（${units[m]}）`:"");
    return {key,label,index,month};
  }));
  const columns=[...objects.map(key=>({key,label:titles.get(key)??key})),...dynamic.map(({key,label})=>({key,label}))];
  const ordered=[...groups.values()].sort((a,b)=>{
    for(let i=0;i<a.identity.length;i++){const order=scalarOrder(a.identity[i],b.identity[i]);if(order)return order;}
    return 0;
  });
  return {columns,rows:ordered.map(({identity,byMonth})=>Object.fromEntries([
    ...objects.map((key,i)=>[key,identity[i]]),...dynamic.map(({key,index,month})=>[key,byMonth.get(month)?.values[index]??null]),
  ])),summary:undefined};
}

export function tableView(data:unknown,config:Row,original:Row[],rows:Row[]) {
  const settings=config.table_view;
  if(!isRow(settings)||!settings.mode)return null;
  if(settings.mode==="join_months")return joinedMonths(data,config,settings);
  if(!isRow(data))return null;
  if(data.pivotSeries||config.nested)throw Error("对照列组仅支持普通表格");
  if(config.rows&&!Array.isArray(chartCell(data,String(config.rows))))throw Error("对照表缺少指定行集，请检查来源");
  const limit=config.limit_unbounded ? Math.max(rows.length,1) : Number(config.limit||200);
  const visible=rows.slice(0,limit);
  const grid=settings.mode==="target"?targets(visible,data,settings)
    :settings.mode==="period"?period(visible,settings)
    :settings.mode==="groups"?grouped(rows,original,settings,limit):null;
  if(!grid)throw Error("未知表格展示方式");
  if(settings.mode==="groups" && Array.isArray(config.columns)) {
    const titles=config.columns.filter(isRow);
    [settings.group||"region",settings.name||"store",settings.value||"amount"].forEach((field,i)=>{
      const title=titles.find(c=>c.key===field)?.label;
      if(title&&title!==field)grid.labels[i]=String(title);
    });
  }
  const columns=grid.labels.map((label,i)=>({key:"v"+i,label}));
  return {columns,rows:grid.cells.map(line=>Object.fromEntries(columns.map((c,i)=>[c.key,line[i]]))),summary:grid.summary};
}
