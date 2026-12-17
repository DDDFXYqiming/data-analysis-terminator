import { chartCell, isRow, type Row } from "./chartData";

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

export function tableView(data:unknown,config:Row,original:Row[],rows:Row[]) {
  const settings=config.table_view;
  if(!isRow(data)||!isRow(settings)||!settings.mode)return null;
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
