import { chartCell, chartNumber, type Row } from "./chartData.ts";
import { hasPartialRows, shareNum } from "./shareCharts.ts";

type Status="observed"|"pending"|"missing"|"outside";
type Cell={state:Status,value?:number,label:string,sub?:string,title:string};
export const weeks=["周日","周一","周二","周三","周四","周五","周六"];
const DAY=86400000;
const asDate=(v:unknown)=>{
  if(typeof v!=="string"||!/^\d{4}-\d{2}-\d{2}$/.test(v)||Number(v.slice(0,4))<2||v.startsWith("9999"))return null;
  const t=Date.parse(v+"T00:00:00Z");
  return Number.isFinite(t)&&new Date(t).toISOString().slice(0,10)===v?t:null;
};
const iso=(t:number)=>new Date(t).toISOString().slice(0,10);
const field=(v:unknown,fallback:string)=>typeof v==="string"&&v.trim()?v.trim():fallback;
const number=(v:unknown)=>{
  const n=chartNumber(v);
  return n!==null&&Number.isSafeInteger(n)&&n>=0?n:null;
};
const state=(x:Status)=>x==="pending"?"待观察":x==="missing"?"缺记录":"";
const info=(data:Row,rows:Row[])=>hasPartialRows(data,rows.length)||(chartNumber(data.rows_omitted)??0)>0;
const empty={headers:[] as string[],body:[] as {name:string,cells:Cell[]}[],low:0,high:0,problem:"",note:"",col:""};
export function calendarGrid(data:Row,rows:Row[],cfg:Row) {
  const dateKey=field(cfg.cal_date,"date"),valueKey=field(cfg.cal_value,"value");
  const found=rows.map(r=>[asDate(chartCell(r,dateKey)),chartNumber(chartCell(r,valueKey))] as const);
  const valid=found.flatMap(([t])=>t===null?[]:[t]).sort((a,b)=>a-b);
  const invalid=found.length-valid.length;
  const start=cfg.cal_from?asDate(cfg.cal_from):valid[0],end=cfg.cal_to?asDate(cfg.cal_to):valid[valid.length-1];
  const cutoff=cfg.cal_cutoff?asDate(cfg.cal_cutoff):asDate(data.observation_end)??asDate(new Date().toISOString().slice(0,10));
  if(start==null||end==null||cutoff==null||end<start||end-start>365*DAY)
    return {...empty,problem:"需要有效日期；可选范围最多 366 天，起点不能晚于终点"};
  let duplicates=0;
  const sum=new Map<number,number|null>();
  for(const [t,x] of found){
    if(t===null||t<start||t>end||t>cutoff||x===null)continue;
    if(sum.has(t))duplicates++;
    const before=sum.has(t)?sum.get(t):0;
    const total=before==null?null:chartNumber(before+x);
    sum.set(t,total);
  }
  const values=[...sum.values()].filter((v):v is number=>v!==null);
  const col0=cfg.cal_week==="sun"?0:1;
  const first=start-((new Date(start).getUTCDay()-col0+7)%7)*DAY;
  const body=[];
  for(let t=first;t<=end;t+=DAY*7){
    const cells:Cell[]=[];
    for(let i=0;i<7;i++){
      const d=t+DAY*i,date=iso(d),x=sum.get(d);
      const status:Status=d<start||d>end?"outside":d>cutoff?"pending":x==null?"missing":"observed";
      const label=status==="observed"?shareNum(x!):state(status);
      cells.push({state:status,value:status==="observed"?x!:undefined,label,sub:status==="outside"?undefined:date,
        title:status==="outside"?"范围外":date+" · "+label});
    }
    body.push({name:iso(t),cells});
  }
  return {...empty,headers:[...weeks.slice(col0),...weeks.slice(0,col0)],body,
    col:"周起始",low:values.length?Math.min(...values):0,high:values.length?Math.max(...values):0,
    note:"同日有效数值求和 · 观察截止 "+iso(cutoff)+" · 0、缺记录、待观察分开"+
      (duplicates?" · 合并同日 "+duplicates+" 行":"")+(invalid?" · 排除无效日期 "+invalid+" 行":"")+(info(data,rows)?" · 来源截断，仅按已返回记录":"")};
}
function month(x:unknown){
  return typeof x==="string"&&/^\d{4}-(0[1-9]|1[0-2])$/.test(x)&&!x.startsWith("0000")?x:"";
}
export function cohortGrid(data:Row,rows:Row[],cfg:Row) {
  const C=field(cfg.cohort_group,"cohort"),A=field(cfg.cohort_age,"age"),D=field(cfg.cohort_size,"cohort_size"),
    R=field(cfg.cohort_count,"retained"),S=field(cfg.cohort_status,"observation_status");
  const counts=cfg.cohort_display==="count";
  type Observed={all:number|null;kept:number|null;status:unknown};
  const groups=new Map<string,Map<number,Observed[]>>();
  const ages=new Set<number>();
  let invalid=0;
  for(const r of rows){
    const c=month(chartCell(r,C)),a=number(chartCell(r,A));
    if(!c||a===null){invalid++;continue}
    ages.add(a);
    const m=groups.get(c)??new Map<number,Observed[]>();
    groups.set(c,m);
    const col=m.get(a)??[];
    m.set(a,col);
    col.push({all:number(chartCell(r,D)),kept:number(chartCell(r,R)),status:chartCell(r,S)});
  }
  if(!groups.size||!ages.size)return {...empty,problem:"需要入组月份与相对月龄、原组人数、回访人数和观察状态"};
  const columns=[...ages].sort((a,b)=>a-b).slice(0,24);
  let conflict=0,high=0,unknown=0;
  const body=[...groups.entries()].sort(([a],[b])=>a.localeCompare(b)).slice(0,60).map(([g,group])=>{
    const sizes=new Set([...group.values()].flat().flatMap(x=>x.all===null?[]:[x.all]));
    const n=sizes.size===1?[...sizes][0]:null;
    if(sizes.size>1)conflict++;
    return {name:g+(n===null?"（人数未核实）":"（"+n+" 人）"),cells:columns.map((age):Cell=>{
      const rows=group.get(age),x=rows?.length===1?rows[0]:undefined;
      if(x?.status==="pending")return {state:"pending",label:"待观察",title:g+" · 第 "+age+" 月 · 待观察"};
      const valid=x?.status==="complete"&&n!==null&&n>0&&x.all===n&&x.kept!==null&&x.kept<=n;
      if(!valid){
        if(rows)unknown++;
        return {state:"missing",label:"缺记录",title:g+" · 第 "+age+" 月 · 缺记录"};
      }
      const v=counts?x!.kept!:x!.kept!/n!*100;
      high=Math.max(high,v);
      const label=shareNum(v)+(counts?"":"%"),sub=x!.kept+"/"+n;
      return {state:"observed",value:v,label,sub,title:g+" · 第 "+age+" 月 · "+label+"（"+sub+"）"};
    })};
  });
  return {...empty,headers:columns.map(a=>"第 "+a+" 月"),body,col:"入组期",high:counts?high:100,
    note:(counts?"回访人数":"留存率")+ " · 每格保留“回访人数/入组人数” · 待观察不进入色阶"+
      (invalid?" · 无效入组/月龄 "+invalid+" 行":"")+(conflict?" · "+conflict+" 组原人数冲突":"")+
      (unknown?" · "+unknown+" 格来源重复、无效或状态不明":"")+
      (ages.size>24||groups.size>60?" · 最多展示 60 组 × 24 月龄":"")+(info(data,rows)?" · 仅展示已返回结果":"")};
}
