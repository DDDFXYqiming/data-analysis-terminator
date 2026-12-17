import { chartRows, chartRowOptions } from "../chartData";
import { calendarGrid, cohortGrid } from "../stateGrid";
import type { Block } from "../types";
import "./stateGrid.css";

export function StateGrid({block}: {block:Block}) {
  const cfg=block.config,data=block.data??{};
  const isCal=cfg.chart_type==="calendar";
  const rows=chartRows(data,typeof cfg.rows==="string"?cfg.rows:chartRowOptions(data)[0]||"rows");
  const model=isCal?calendarGrid(data,rows,cfg):cohortGrid(data,rows,cfg);
  const title=cfg.title?<div className="block-subtitle">{String(cfg.title)}</div>:null;
  if(model.problem)return <>{title}<p className="muted" role="status">{model.problem}</p></>;
  return <>{title}<p className="muted share-chart-note" role="status">{model.note}</p>
    <div className="state-grid-scroll">
      <table className="state-grid" aria-label={isCal?"日历热力图":"留存矩阵"}>
        <thead><tr><th scope="col">{model.col}</th>{model.headers.map(label=><th key={label} scope="col">{label}</th>)}</tr></thead>
        <tbody>{model.body.map(row=><tr key={row.name}><th scope="row">{row.name}</th>
          {row.cells.map((c,i)=>{
            const span=model.high-model.low;
            const strength=c.state==="observed"?(span>0?9+24*((c.value!-model.low)/span):c.value===0?9:23):0;
            return <td className={"state-grid-"+c.state} key={i} title={c.title} data-state={c.state} data-date={isCal?c.sub:undefined}>
              <span className="state-grid-tile" style={strength>0?{backgroundColor:"color-mix(in srgb, var(--brand, #4f46c8) "+strength+"%, transparent)"}:undefined}>
                {isCal&&c.sub&&<small>{c.sub}</small>}{c.label&&<strong>{c.label}</strong>}
                {!isCal&&c.sub&&<small>{c.sub}</small>}
              </span>
            </td>;
          })}
        </tr>)}</tbody>
      </table>
    </div></>;
}
