import { chartCell,chartNumber,type Row } from "./chartData.ts";
import { hasPartialRows } from "./shareCharts.ts";

const text=(x:unknown)=>typeof x==="string"||typeof x==="number"?String(x).trim():"";
export function bulletChart(data:Row,rows:Row[],cfg:Row) {
  const lower=cfg.bullet_direction==="lower",unit=text(cfg.bullet_unit);
  const base={lower,unit,bars:[] as {name:string;actual:number|null;target:number|null;delta:number|null;need:number|null;lo:number|null;hi:number|null;status:string}[],
    min:0,max:0,note:"",problem:""};
  const x=text(cfg.bullet_actual),y=text(cfg.bullet_target),k=text(cfg.bullet_label)||"key";
  if(!x||(!y&&chartNumber(cfg.bullet_fixed_target)===null))return {...base,problem:"请绑定同单位的实绩与目标，或明确指定固定目标"};
  const names=new Set<string>();
  let dropped=0,invalidBands=0;
  const values:typeof base.bars=[];
  const l=text(cfg.bullet_lo),h=text(cfg.bullet_hi);
  for(const r of rows){
    const name=text(chartCell(r,k));
    if(!name||names.has(name)){dropped++;continue}
    names.add(name);
    const actual=chartNumber(chartCell(r,x)),target=y?chartNumber(chartCell(r,y)):chartNumber(cfg.bullet_fixed_target);
    const delta=actual===null||target===null?null:chartNumber(actual-target);
    const need=delta===null?null:Math.max(0,lower?delta:-delta);
    const status=actual===null?"无实绩":target===null?"无目标":need===null?"不可算":need>0?"未达":"达标";
    const rawL=l?chartNumber(chartCell(r,l)):chartNumber(cfg.bullet_fixed_lo);
    const rawH=h?chartNumber(chartCell(r,h)):chartNumber(cfg.bullet_fixed_hi);
    const band=rawL!==null&&rawH!==null&&rawL<=rawH;
    if(!band&&(rawL!==null||rawH!==null))invalidBands++;
    values.push({name,actual,target,delta,need,lo:band?rawL:null,hi:band?rawH:null,status});
  }
  const compare=(a:number|null,b:number|null,desc:boolean)=>a===null?b===null?0:1:b===null?-1:desc?b-a:a-b;
  if(cfg.bullet_sort==="gap")values.sort((a,b)=>compare(a.need,b.need,true));
  else if(cfg.bullet_sort==="delta")values.sort((a,b)=>compare(a.delta,b.delta,false));
  const n=Math.max(1,Math.min(40,Math.trunc(chartNumber(cfg.limit)||40)));
  const bars=values.slice(0,n);
  const endpoints=bars.flatMap(b=>[b.actual,b.target,b.lo,b.hi].filter((v):v is number=>v!==null));
  if(!bars.length||!endpoints.length)return {...base,problem:"没有可用的实绩、目标或区间"};
  const min=Math.min(0,...endpoints),max=Math.max(0,...endpoints);
  if(!Number.isFinite(max-min))return {...base,problem:"实绩与目标范围过大，无法绘制共同数轴"};
  let note=(lower?"越低越好":"越高越好")+" · 色条是实绩，短竖线是目标，浅底是已绑定区间";
  if(values.length>n)note+=" · 仅展示前 "+n+" 行";
  if(dropped)note+=" · 排除 "+dropped+" 条缺少组名或重复组的行";
  if(invalidBands)note+=" · "+invalidBands+" 行区间缺失或颠倒，未绘";
  if(hasPartialRows(data,rows.length)||(chartNumber(data.rows_omitted)??0)>0)note+=" · 仅使用已返回的行";
  return {...base,bars,min,max,note};
}
