import type { ReactNode } from "react";
import { chartRows, chartRowOptions } from "../chartData";
import { histogram, boxplot, boxLabels } from "../distributionChart";
import { shareNum } from "../shareCharts";
import { reportPalette } from "../palette";
import type { Block } from "../types";

export function DistributionChart({block,primary,chart}:{block:Block;primary?:string;chart:(option:Record<string,unknown>)=>ReactNode}){
  const cfg=block.config,data=block.data??{};
  const rows=chartRows(data,typeof cfg.rows==="string"?cfg.rows:chartRowOptions(data)[0]||"rows");
  const color=String(cfg.color||primary||reportPalette.primaryDeep);
  const title=cfg.title?<div className="block-subtitle">{String(cfg.title)}</div>:null;
  const note=(text:string)=><div className="muted share-chart-note" role="status">{text}</div>;
  const grid={left:44,right:30,top:32,bottom:38,containLabel:true};
  const fmt=(n:number)=>shareNum(n);
  const unit=(x:string)=>x?" ("+x+")":"";
  if(cfg.chart_type==="histogram"){
    const h=histogram(data,rows,cfg);
    if(h.problem)return <>{title}{note(h.problem)}</>;
    const left=h.bins[0].a,right=h.bins[h.bins.length-1].b;
    const option={
      grid,xAxis:{type:"value",min:left,max:right,splitNumber:Math.min(h.bins.length,8),name:"数值"+unit(h.unit),nameLocation:"middle",nameGap:27},
      yAxis:{type:"value",min:0,minInterval:1,name:"频数"},
      tooltip:{trigger:"item",renderMode:"richText",formatter:(d:{dataIndex:number})=>{
        const item=h.bins[d.dataIndex];
        return item?item.label+unit(h.unit)+"：频数 "+item.n:"";
      }},
      series:[{type:"custom",data:h.bins.map(x=>[x.a,x.b,x.n]),encode:{x:[0,1],y:2},renderItem:(_params:any,api:any)=>{
        const a=api.coord([api.value(0),api.value(2)]),b=api.coord([api.value(1),0]);
        return {type:"rect",shape:{x:a[0],y:a[1],width:Math.max(0,b[0]-a[0]),height:Math.max(0,b[1]-a[1])},
          style:{fill:color,stroke:"white",lineWidth:1}};
      }}],
    };
    return <>{title}{note(h.note)}
      <div className="chart-frame distribution-chart" aria-label="直方图">{chart(option)}</div>
      <details className="share-chart-data"><summary>核对区间和频数</summary><div className="sequence-scroll">
        <table className="sequence-table"><thead><tr><th>区间{unit(h.unit)}</th><th>频数</th></tr></thead>
        <tbody>{h.bins.map(b=><tr key={b.a}><th scope="row">{b.label}</th><td>{b.n}</td></tr>)}</tbody></table>
      </div></details>
    </>;
  }
  const m=boxplot(data,rows,cfg);
  if(m.problem)return <>{title}{note(m.problem)}</>;
  const labels=m.groups.map(g=>g.name);
  const option={
    grid,xAxis:{type:"category",data:labels,axisLabel:{hideOverlap:true}},yAxis:{type:"value",scale:true,name:"数值"+unit(m.unit)},
    tooltip:{trigger:"item",renderMode:"richText",formatter:(p:{seriesIndex:number;dataIndex:number;value:number[]})=>{
      if(p.seriesIndex===1)return labels[p.value[0]]+"：异常点 "+fmt(p.value[1])+unit(m.unit);
      if(p.seriesIndex===2)return labels[p.value[0]]+"：中位数 "+fmt(p.value[1])+unit(m.unit);
      const g=m.groups[p.dataIndex];
      return g?[g.name,...boxLabels.map((s,i)=>s+"："+fmt(g.stats[i])+unit(m.unit)),...(g.n===null?[]:["样本量："+g.n])].join("\\n"):"";
    }},
    series:[
      {type:"boxplot",data:m.groups.map(g=>g.stats),boxWidth:[10,48],itemStyle:{color:"#f2f5ff",borderColor:color,borderWidth:2}},
      {type:"scatter",data:m.groups.flatMap((g,i)=>g.out.map(y=>[i,y])),symbolSize:7,itemStyle:{color:reportPalette.teal}},
      {type:"scatter",data:m.groups.flatMap((g,i)=>g.stats[0]===g.stats[4]?[[i,g.stats[2]]]:[]),symbol:"rect",symbolSize:[20,3],itemStyle:{color}},
    ],
  };
  return <>{title}{note(m.note)}
    {m.errors.length>0&&<ul className="share-chart-note muted" aria-label="无效组">{m.errors.map((e,i)=><li key={i}>{e}</li>)}</ul>}
    {m.groups.length>0&&<div className="chart-frame distribution-chart" aria-label="箱线图">{chart(option)}</div>}
    <details className="share-chart-data"><summary>核对五数和异常点</summary><div className="sequence-scroll">
      <table className="sequence-table"><thead><tr><th>组别</th>{boxLabels.map(k=><th key={k}>{k}{unit(m.unit)}</th>)}
        <th>异常点</th><th>样本量</th></tr></thead><tbody>{m.groups.map(g=><tr key={g.name}>
          <th scope="row">{g.name}</th>{g.stats.map((v,i)=><td key={i}>{fmt(v)}</td>)}
          <td>{g.out.map(fmt).join("、")||"—"}</td><td>{g.n??"—"}</td>
        </tr>)}</tbody></table>
    </div></details>
  </>;
}
