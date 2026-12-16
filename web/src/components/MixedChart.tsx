import type { ReactNode } from "react";
import { chartRows, chartRowOptions } from "../chartData";
import { mixedChart } from "../mixedChart";
import { shareNum } from "../shareCharts";
import { reportPalette } from "../palette";
import type { Block } from "../types";

export function MixedChart({block, primary, chart}: {block:Block;primary?:string;chart:(option:Record<string,unknown>)=>ReactNode}) {
  const cfg=block.config,data=block.data??{};
  const rows=chartRows(data,typeof cfg.rows==="string"?cfg.rows:chartRowOptions(data)[0]||"rows");
  const m=mixedChart(data,rows,cfg);
  const title=cfg.title?<div className="block-subtitle">{String(cfg.title)}</div>:null;
  if(m.problem)return <>{title}<p className="muted" role="status">{m.problem}</p></>;
  const colors=[String(cfg.color||primary||reportPalette.primaryDeep),reportPalette.teal];
  const fixed=cfg.chart_type==="pareto"||cfg.mixed_fixed_percent===true;
  const axes=[0,1].map(axis=>{
    const ss=m.series.filter(s=>s.axis===axis),percent=ss.some(s=>s.percent);
    return {type:"value",position:axis===0?"left":"right", name:ss[0]?.unit||ss.map(s=>s.field).join(" / "),
      show:ss.length>0,scale:!ss.some(s=>s.kind==="bar"),
      min:percent&&fixed?0:undefined,max:percent&&fixed?100:undefined,
      splitLine:{show:axis===0},axisLabel:{formatter:percent?"{value}%":"{value}"}};
  });
  const option={
    grid:{left:60,right:60,top:38,bottom:38,containLabel:true},
    tooltip:{trigger:"axis",renderMode:"richText",formatter:(markers:any[])=>{
      const n=markers[0]?.dataIndex;
      return n===undefined?"":[m.labels[n],...m.series.map(s=>{
        const v=s.values[n];return s.field+"："+(v===null?"缺失":shareNum(v)+s.unit);
      })].join("\n");
    }},
    xAxis:{type:"category",data:m.labels,axisLabel:{hideOverlap:true}},yAxis:axes,
    series:m.series.map((s,i)=>({
      name:s.field,type:s.kind,yAxisIndex:s.axis,data:s.values,itemStyle:{color:colors[i]},
      connectNulls:false,
      ...(cfg.chart_type==="pareto"&&s.axis===1&&m.threshold!==null&&s.values.some(v=>v!==null)?{
        markLine:{silent:true,symbol:"none",lineStyle:{type:"dashed"},data:[{yAxis:m.threshold,name:"目标"}]},
        markPoint:m.cross>=0?{symbol:"circle",symbolSize:14,data:[{coord:[m.cross,s.values[m.cross]],name:"首次达标"}]}:undefined,
      }:{}),
    })),
  };
  return <>{title}
    <div className="chart-legend">{m.series.map((s,i)=><span className="chart-legend-item" key={s.field}>
      <span className="chart-legend-dot" style={{background:colors[i]}} />{s.field} · {s.kind==="bar"?"柱":"线"} · {s.axis===0?"左轴":"右轴"}{s.unit?" "+s.unit:""}
    </span>)}</div>
    {m.note&&<div className="muted share-chart-note" role="status">{m.note}</div>}
    <div className="chart-frame mixed-chart">{chart(option)}</div>
    <details className="share-chart-data"><summary>核对数值和坐标轴</summary><div className="sequence-scroll">
      <table className="sequence-table"><thead><tr><th>类别</th>
        {m.series.map(s=><th key={s.field}>{s.field}</th>)}</tr></thead><tbody>{m.labels.map((label,i)=><tr key={label}>
          <th scope="row">{label}</th>{m.series.map(s=><td key={s.field}>{s.values[i]===null?"缺失":shareNum(s.values[i]!)+s.unit}</td>)}
        </tr>)}</tbody></table></div></details>
  </>;
}
