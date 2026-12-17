import { useState, type ReactNode } from "react";
import { chartRows, chartRowOptions } from "../chartData";
import { flattened, hierarchy, pathLabel, type HierNode } from "../hierarchyChart";
import { groupColors, reportPalette } from "../palette";
import { shareNum } from "../shareCharts";
import type { Block } from "../types";
import "./HierarchyChart.css";

export function HierarchyChart({ block, primary, chart }: { block:Block; primary?:string;
  chart:(option:Record<string,unknown>, onClick:(event:any)=>void)=>ReactNode }) {
  const [focus, setFocus] = useState("[]");
  const cfg=block.config, data=block.data??{};
  const rows=chartRows(data,typeof cfg.rows==="string"?cfg.rows:chartRowOptions(data)[0]||"rows");
  const m=hierarchy(data,rows,cfg);
  const title=cfg.title?<div className="block-subtitle">{String(cfg.title)}</div>:null;
  if(m.problem) return <>{title}<p className="muted" role="status">{m.problem}</p></>;
  const all=flattened(m.root);
  const selected=all.find(x=>x.id===focus&&x.children.length)||m.root;
  const firstColor=String(cfg.color||primary||reportPalette.primaryDeep);
  const colors=[firstColor,...groupColors.filter(c=>c.toLowerCase()!==firstColor.toLowerCase())];
  const pct=(n:number,d:number)=>d>0?shareNum(n/d*100)+"%":"—";
  const scope=m.partial?"占已返回":"占全体";
  const graph=(n:HierNode,color:string):object=>({id:n.id,name:n.name,value:n.value,itemStyle:{color},
    children:n.children.filter(x=>x.value>0).map(x=>graph(x,color))});
  const items=selected.children.filter(x=>x.value>0).map(n=>graph(n,colors[m.root.children.findIndex(x=>x.path[0]===n.path[0])%colors.length]));
  const radial=cfg.chart_type==="sunburst";
  const option={
    tooltip:{renderMode:"richText",formatter:(event:any)=>{
      const n=all.find(x=>x.id===event?.data?.id);
      return n?[n.path.map(pathLabel).join(" / "),shareNum(n.value),"占父级 "+pct(n.value,n.parentValue),
        scope+" "+pct(n.value,m.root.value)].join("\n"):"";
    }},
    series:radial?[{type:"sunburst",data:items,sort:null,radius:[0,"88%"],nodeClick:false,
      itemStyle:{borderWidth:2,borderColor:"#fff"},label:{rotate:"radial",minAngle:12,overflow:"truncate"}}]
      :[{type:"treemap",data:items,sort:false,roam:false,nodeClick:false,breadcrumb:{show:false},
        itemStyle:{borderColor:"#fff",borderWidth:2,gapWidth:2},upperLabel:{show:true,height:22,overflow:"truncate"},label:{overflow:"truncate"}}],
  };
  return <>{title}<div className="hierarchy-toolbar" onClick={event=>event.stopPropagation()}>
    <button type="button" onClick={()=>setFocus("[]")} disabled={!selected.path.length}>全图</button>
    {selected.path.map((p,i)=><button type="button" key={i} disabled={i===selected.path.length-1}
      onClick={()=>setFocus(JSON.stringify(selected.path.slice(0,i+1)))}>{pathLabel(p)}</button>)}
    {selected.path.length>0&&<button type="button" onClick={()=>setFocus(JSON.stringify(selected.path.slice(0,-1)))}>返回上一级</button>}
  </div><div className="muted share-chart-note">{m.partial?"已返回部分合计":"所选数据合计"}：{shareNum(m.root.value)}
    {m.partial&&"（来源截断，不代表源数据全量）"} · {selected.path.length>0&&"当前路径 "+selected.path.map(pathLabel).join(" / ")+" · "}
    小计排除 {m.subtotal} 行 · 负值或无效排除 {m.invalid} 行 · 零值 {m.zero} 行不绘制 · 空路径成员 {m.blanks} 行归未分类</div>
  {items.length?<div className="chart-frame hierarchical-chart">{chart(option,event=>{
    if(all.some(x=>x.id===event?.data?.id&&x.children.length))setFocus(event.data.id);
  })}</div>:<p className="muted" role="status">当前没有正数叶子可绘制。</p>}
  <details className="share-chart-data hierarchy-details" open><summary>核对完整路径与分母</summary>
    <div className="sequence-scroll"><table className="sequence-table"><thead>
      <tr><th>完整路径</th><th>值</th><th>占父级</th><th>{scope}</th></tr></thead><tbody>
      {flattened(selected).map(n=><tr key={n.id}><th scope="row" className="hierarchy-path">
        {n.children.length&&n.value>0?<button type="button" onClick={event=>{event.stopPropagation();setFocus(n.id);}}>
          {n.path.map(pathLabel).join(" / ")}</button>:n.path.map(pathLabel).join(" / ")}
      </th><td>{shareNum(n.value)}</td><td>{pct(n.value,n.parentValue)}</td><td>{pct(n.value,m.root.value)}</td></tr>)}
    </tbody></table></div></details></>;
}
