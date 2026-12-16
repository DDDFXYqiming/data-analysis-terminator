import { chartRows,chartRowOptions } from "../chartData";
import { bulletChart } from "../bulletChart";
import { shareNum } from "../shareCharts";
import { reportPalette } from "../palette";
import type { Block } from "../types";
import "./bulletChart.css";

export function BulletChart({block,primary}:{block:Block;primary?:string}){
  const cfg=block.config,data=block.data??{};
  const rows=chartRows(data,typeof cfg.rows==="string"?cfg.rows:chartRowOptions(data)[0]||"rows");
  const m=bulletChart(data,rows,cfg);
  const title=cfg.title?<div className="block-subtitle">{String(cfg.title)}</div>:null;
  if(m.problem)return <>{title}<p className="muted" role="status">{m.problem}</p></>;
  const color=String(cfg.color||primary||reportPalette.primaryDeep);
  const span=m.max-m.min;
  const x=(v:number)=>3+(span?294*((v-m.min)/span):0);
  const fmt=(n:number|null)=>n===null?"—":shareNum(n);
  const ticks=span?[m.min,m.min+span/2,m.max]:[0];
  return <>{title}<p className="muted share-chart-note" role="status">{m.note}</p>
    <div className="sequence-scroll"><table className="sequence-table bullet-chart" aria-label="实绩目标子弹图">
      <thead><tr><th scope="col">对象</th><th scope="col">共同数轴{m.unit?"（"+m.unit+"）":""}
        <div className="bullet-scale">{ticks.map(v=><span key={v}>{fmt(v)}</span>)}</div>
      </th><th scope="col">实绩</th><th scope="col">目标</th><th scope="col">实绩减目标</th><th scope="col">待改善量</th>
      <th scope="col">评价</th></tr></thead>
      <tbody>{m.bars.map(b=><tr key={b.name}>
        <th scope="row">{b.name}</th><td>
          <svg width="100%" height="26" viewBox="0 0 300 26" preserveAspectRatio="none" className="bullet-lane" aria-hidden="true">
            <path d="M3 13H297" stroke="currentColor" strokeOpacity=".16" fill="none"/>
            {b.lo!==null&&b.hi!==null&&<rect data-bullet-band="" x={x(b.lo)} y="5" width={Math.max(1,x(b.hi)-x(b.lo))} height="16" rx="2" fill={color} opacity=".13"/>}
            {b.actual!==null&&<rect data-bullet-actual={b.actual} x={Math.min(x(0),x(b.actual))} y="10"
              width={Math.max(1,Math.abs(x(b.actual)-x(0)))} height="6" rx="2" fill={color}/>}
            {b.target!==null&&<line data-bullet-target={b.target} x1={x(b.target)} x2={x(b.target)} y1="4" y2="22" stroke="currentColor" strokeWidth="2" />}
          </svg>
          {b.lo!==null&&b.hi!==null&&<small className="muted">区间 {fmt(b.lo)}–{fmt(b.hi)}</small>}
        </td><td>{fmt(b.actual)}</td><td>{fmt(b.target)}</td><td>{b.delta!==null&&b.delta>0?"+":""}{fmt(b.delta)}</td>
        <td>{fmt(b.need)}</td><td>{b.status}</td>
      </tr>)}</tbody>
    </table></div>
  </>;
}
