import { chartCell, chartNumber, type Row } from "./chartData.ts";
import { hasPartialRows } from "./shareCharts.ts";

const field = (x:unknown, fallback="") => typeof x==="string" && x.trim() ? x.trim() : fallback;
const clean = (x:number) => Number(x.toPrecision(15));
const count = (x:unknown) => {
  const n=chartNumber(x);return n!==null&&Number.isSafeInteger(n)&&n>=0?n:null;
};
const same=(a:number,b:number)=>Math.abs(a-b)<=8*Number.EPSILON*Math.max(Math.abs(a),Math.abs(b),Number.MIN_VALUE);
export const boxKeys=["box_low","box_q1","box_median","box_q3","box_high"] as const;
export const boxLabels=["下须","Q1","中位数","Q3","上须"] as const;
export function histogram(data:Row, rows:Row[],cfg:Row) {
  const unit=field(cfg.dist_unit);
  const label=(a:number,b:number)=>"["+a+", "+b+")";
  const partial=hasPartialRows(data,rows.length)||(chartNumber(data.rows_omitted)??0)>0;
  const empty={bins:[] as {a:number;b:number;n:number;label:string}[],note:"",problem:"",unit};
  const bad=(problem:string)=>({...empty,problem});
  if(cfg.hist_source==="buckets"){
    const k1=field(cfg.hist_from,"from"), k2=field(cfg.hist_to,"to"), k3=field(cfg.hist_count,"doc_count");
    const inputs=rows.map(r=>[chartNumber(chartCell(r,k1)),chartNumber(chartCell(r,k2)),count(chartCell(r,k3))]);
    if(!inputs.length||inputs.some(([a,b,n])=>a===null||b===null||n===null||a>=b))
      return bad("需要有限、等宽的 [下界, 上界) 区间和非负整数频数，开口桶不绘制");
    const groups=(inputs as number[][]).sort((a,b)=>a[0]-b[0]),start=groups[0][0],w=clean(groups[0][1]-start);
    const steps=Math.round((groups[groups.length-1][1]-start)/w), indexes=new Map<number,number>();
    if(!Number.isFinite(w)||w<=0||!Number.isInteger(steps)||steps<1||steps>80)
      return bad("连续等宽箱最多 80 个，请缩小范围或调整分箱宽度");
    for(const [a,b,n] of groups){
      const i=Math.round((a-start)/w);
      if(i<0||i>=steps||indexes.has(i)||!same(clean(start+i*w),a)||!same(clean(start+(i+1)*w),b))
        return bad("分箱不等宽、不对齐或重复；不会把桶的频数重新分箱");
      indexes.set(i,n);
    }
    const bins=Array.from({length:steps},(_,i)=>{
      const a=clean(start+i*w),b=clean(start+(i+1)*w);
      return {a,b,n:indexes.get(i)??0,label:label(a,b)};
    });
    if(indexes.size!==steps&&(partial||cfg.hist_fill_empty!==true))
      return bad(partial?"来源桶有截断，不能将缺桶当作频数 0":"来源未返回部分区间；仅在确认来源省略空箱时补 0");
    const n=bins.reduce((s,x)=>s+x.n,0);
    const get=(key:string)=>cfg[key]?count(chartCell(data,field(cfg[key]))):null;
    const valid=get("hist_valid_total"),total=get("hist_all_total");
    const out=valid!==null&&valid>=n&&!partial?valid-n:"未提供",missing=valid!==null&&total!==null&&total>=valid?total-valid:"未提供";
    return {...empty,bins,note:"已聚合桶 · 左闭右开 · 范围外 "+out+" · 缺失 "+missing+(partial?" · 来源只返回部分桶":indexes.size!==steps?" · 已按来源口径补空箱":"")};
  }
  const key=field(cfg.hist_value);
  if(!key)return bad("请选择一列原始数值，或切换到已聚合桶");
  const start=chartNumber(cfg.hist_start)??0,w=chartNumber(cfg.hist_width)??10,steps=cfg.hist_bins==null?3:count(cfg.hist_bins);
  if(w<=0||steps===null||steps<1||steps>80)return bad("箱宽要大于 0，箱数须为 1–80 的整数");
  const edges=Array.from({length:steps+1},(_,i)=>clean(start+i*w));
  if(edges.some((v,i)=>!Number.isFinite(v)||(i>0&&v<=edges[i-1])))return bad("分箱边界越界或无法区分，请缩小起点或增加箱宽");
  const bins=edges.slice(0,-1).map((a,i)=>({a,b:edges[i+1],n:0,label:label(a,edges[i+1])}));
  let missing=0,out=0;
  for(const r of rows){
    const x=chartNumber(chartCell(r,key));
    if(x===null){missing++;continue}
    const i=edges.findIndex(b=>x<b)-1;
    if(i<0){out++;continue}
    bins[i].n++;
  }
  return {...empty,bins,note:"原始行 · 左闭右开 · 范围外 "+out+" · 缺失 "+missing+(partial?" · 仅统计已返回行":"")};
}
export function boxOutliers(v:unknown):number[]|null {
  if(v==null || v==="")return [];
  const single=chartNumber(v);
  if(single!==null)return [single];
  if(typeof v==="string"){
    const t=v.trim();
    if(!t)return [];
    if(t.startsWith("[")){try{v=JSON.parse(t)}catch{return null}}
    else v=t.split(/[,，]/).map(s=>s.trim());
  }
  if(!Array.isArray(v))return null;
  const a=v.slice(0,200).map(chartNumber);
  return v.length<=200&&a.every(x=>x!==null)?a as number[]:null;
}
export function boxplot(data:Row,rows:Row[],cfg:Row) {
  const unit=field(cfg.dist_unit);
  const result={groups:[] as {name:string;stats:number[];out:number[];n:number|null}[],errors:[] as string[],note:"",problem:"",unit};
  const fields=boxKeys.map(k=>field(cfg[k])),group=field(cfg.box_label,"key"),outField=field(cfg.box_outliers),nField=field(cfg.box_n);
  if(fields.some(k=>!k)||!rows.length)return {...result,problem:"请绑定组名与来源中的五数；不使用四分位猜测须线"};
  const names=new Set<string>();
  for(const [i,r] of rows.entries()){
    const raw=chartCell(r,group);
    const name=typeof raw==="number"?String(raw):field(raw);
    const stats=fields.map(k=>chartNumber(chartCell(r,k)));
    const out=outField?boxOutliers(chartCell(r,outField)):[];
    const n=nField?count(chartCell(r,nField)):null;
    if(!name||names.has(name)){
      result.errors.push((name||"第 "+(i+1)+" 行")+"："+(name?"组别重复":"缺组名"));continue;
    }
    names.add(name);
    const miss=stats.findIndex(v=>v===null);
    if(miss>=0){result.errors.push(name+"："+boxLabels[miss]+"缺失或不是数值");continue}
    const backwards=stats.findIndex((v,i)=>i>0&&v!<stats[i-1]!);
    if(backwards>=0){result.errors.push(name+"："+boxLabels[backwards]+"小于"+boxLabels[backwards-1]+"，五数顺序不合法");continue}
    if(out===null||out.some(v=>v>=stats[0]!&&v<=stats[4]!)){
      result.errors.push(name+"：异常点字段不是有效区间外数值");continue;
    }
    result.groups.push({name,stats:stats as number[],out,n});
  }
  const partial=hasPartialRows(data,rows.length)||(chartNumber(data.rows_omitted)??0)>0;
  const rule=field(cfg.box_rule,"来源给定");
  result.note="须线："+rule+"；"+(outField?"仅显示来源异常点":"未绑定异常点，不推算")+
    (result.groups.length>80?"；仅展示前 80 组":"")+(partial?"；仅展示已返回的组":"");
  result.groups=result.groups.slice(0,80);
  return result;
}
