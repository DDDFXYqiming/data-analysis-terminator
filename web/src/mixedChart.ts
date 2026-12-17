import { chartCell, chartNumber, type Row } from "./chartData.ts";
import { hasPartialRows } from "./shareCharts.ts";
const name = (x: unknown) => typeof x==="string"||typeof x==="number"?String(x).trim():"";
export type MixedSeries={ field:string; kind:"bar"|"line"; axis:0|1; unit:string; percent:boolean;
  values:(number|null)[] };
export function mixedChart(data:Row, rows:Row[],cfg:Row) {
  const label=name(cfg.mixed_label)||"key";
  const limit=Math.max(1,Math.min(120,Math.trunc(chartNumber(cfg.limit)||120)));
  const base={problem:"",note:"",labels:[] as string[],series:[] as MixedSeries[],threshold:null as number|null,cross:-1};
  if(cfg.chart_type==="pareto"){
    const value=name(cfg.mixed_a)||"count", provided=name(cfg.pareto_rate);
    const by=rows.map(row=>({label:name(chartCell(row,label)),n:chartNumber(chartCell(row,value)),
      cached:provided?chartNumber(chartCell(row,provided)):null}));
    if(!by.length||by.some(x=>!x.label||x.n===null||x.n<0)||new Set(by.map(x=>x.label)).size!==by.length)
      return {...base,problem:"需要不同类别和可加的非负原值；请先核对分类或汇总"};
    by.sort((a,b)=>b.n!-a.n!);
    const sum=by.reduce((total,x)=>total+x.n!,0), explicitField=name(cfg.pareto_total);
    const explicit=explicitField?chartNumber(chartCell(data,explicitField)):null;
    const partial=hasPartialRows(data,rows.length)||(chartNumber(data.rows_omitted)??0)>0;
    const total=explicitField?explicit:cfg.pareto_complete===true&&!partial?sum:null;
    let note="", cumulative:(number|null)[];
    if(provided){
      const values=by.map(x=>x.cached===null?null:x.cached*(cfg.pareto_rate_scale==="ratio"?100:1));
      const bad=values.some((x,i)=>x===null||x<0||x>100||(i>0&&x<values[i-1]!));
      cumulative=bad?by.map(()=>null):values;
      if(bad) note="累计列缺失、越界或不单调，未绘制累计线";
    } else if(total===null||!Number.isFinite(sum)||sum>total+1e-8||total<=0){
      cumulative=by.map(()=>null);
      note=total===0?"总量为零，累计比例不可算":total!==null&&sum>total+1e-8?"类别合计超过指定总量，未绘累计线":"全量未核实，未按榜单归一到 100%";
    }else{
      let running=0;cumulative=by.map(x=>(running+=x.n!)/total*100);
      note=partial?"以显式全量为分母；只画已返回类别":"按全量计算，展示上限不改变分母";
    }
    const target=chartNumber(cfg.pareto_threshold)??80;
    const threshold=target>0&&target<=100?target:null;
    const cross=threshold===null?-1:cumulative.findIndex(x=>x!==null&&x+1e-8>=threshold);
    if(threshold!==null&&cumulative.some(x=>x!==null)){
      note+=(note?"；":"")+(cross>=0&&cross<limit?`${threshold}% 首次达标：${by[cross].label}（前 ${cross+1} 类）`:
        `${threshold}% 未在可见范围内达标`);
    }
    return {...base,labels:by.slice(0,limit).map(x=>x.label),note,threshold,cross:cross<limit?cross:-1,series:[
      {field:value,kind:"bar" as const,axis:0 as const,unit:name(cfg.mixed_a_unit),percent:false,values:by.slice(0,limit).map(x=>x.n)},
      {field:"累计占比",kind:"line" as const,axis:1 as const,unit:"%",percent:true,values:cumulative.slice(0,limit)}]};
  }
  const entries=rows.map(row=>({label:name(chartCell(row,label)),row})).filter(x=>x.label);
  if(!entries.length||new Set(entries.map(x=>x.label)).size!==entries.length)
    return {...base,problem:"标签缺失或同标签有多行，请绑定按标签汇总的数据"};
  const shown=entries.slice(0,limit);
  const series=["a","b"].flatMap((k,i)=>{
    const field=name(cfg["mixed_"+k]);if(!field)return [];
    const scale=cfg["mixed_"+k+"_scale"], percent=scale==="ratio"||scale==="percent";
    const kind:MixedSeries["kind"]=(cfg["mixed_"+k+"_kind"]||(i===0?"bar":"line"))==="line"?"line":"bar";
    const axis:MixedSeries["axis"]=(cfg["mixed_"+k+"_axis"]||(i===0?"left":"right"))==="right"?1:0;
    const values=shown.map(({row})=>{
      const n=chartNumber(chartCell(row,field));return n===null?null:chartNumber(n*(scale==="ratio"?100:1));
    });
    return [{field,kind,axis,unit:percent?"%":name(cfg["mixed_"+k+"_unit"]),percent,values}];
  });
  if(series.length!==2||series[0].field===series[1].field)
    return {...base,problem:"请分别绑定两条不同的数值序列"};
  if(series[0].axis===series[1].axis&&(series[0].unit!==series[1].unit||series[0].percent!==series[1].percent))
    return {...base,problem:"同一坐标轴的单位不一致，请将不同单位的序列分到另一侧"};
  const fixed=cfg.mixed_fixed_percent===true;
  let note=entries.length>shown.length?"按输入顺序只展示前 "+shown.length+" 类":"";
  if(fixed&&series.some(s=>s.percent&&s.values.some(v=>v!==null&&(v<0||v>100))))
    note+=(note?"；":"")+"有数值超出 0–100%，请核对比例尺度或关闭固定轴";
  return {...base,labels:shown.map(x=>x.label),series,note};
}
