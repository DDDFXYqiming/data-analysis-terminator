import type { Block } from "../types";
import { chartRows, chartRowOptions } from "../chartData";
import { funnelSteps, waterfallSteps } from "../sequenceCharts";
import { shareNum } from "../shareCharts";
import "./SequenceChart.css";

const amount = (v: number | null) => v === null ? "—" : shareNum(v);
const percent = (v: number | null) => v === null ? "—" : shareNum(v) + "%";
const signed = (v: number) => (v > 0 ? "+" : "") + shareNum(v);

export function SequenceChart({ block }: { block: Block }) {
  const cfg = block.config, data = block.data ?? {};
  const rows = chartRows(data, typeof cfg.rows === "string" ? cfg.rows : chartRowOptions(data)[0] || "rows");
  const title = cfg.title ? <div className="block-subtitle">{String(cfg.title)}</div> : null;
  if (cfg.chart_type === "funnel") {
    const m = funnelSteps(data, rows, cfg);
    return <>{title}
      {m.incomplete && <p className="sequence-alert" role="status">观察窗口不足或来源截断，未完成不能直接当流失。</p>}
      {!m.verified && <p className="sequence-alert" role="status">请核对同一批对象、步骤顺序和人数（不能递增）；不计算转化率。</p>}
      <div className="sequence-scroll"><table className="sequence-table"><thead>
        <tr><th>步骤</th><th>剩余人数</th><th>本步流失</th><th>逐步转化</th><th>累计转化</th></tr></thead>
        <tbody>{m.steps.map((step, i) => <tr key={i}><th scope="row">{step.label}</th>
          <td>{amount(step.value)}{m.verified && m.first > 0 && <span className="funnel-track" aria-hidden="true">
            <span style={{width:`${100*(step.value || 0)/m.first}%`}} /></span>}</td>
          <td>{amount(step.dropped)}</td><td>{percent(step.rate)}</td><td>{percent(step.cumulative)}</td>
        </tr>)}</tbody></table></div></>;
  }
  const m = waterfallSteps(data, rows, cfg);
  if (m.problem) return <>{title}<p className="sequence-alert" role="status">{m.problem}</p></>;
  const low = Math.min(0, ...m.steps.flatMap(s=>[s.before,s.after]));
  const high = Math.max(0, ...m.steps.flatMap(s=>[s.before,s.after]));
  const span = Math.max(1, high-low);
  const y = (n: number) => 185-150*(n-low)/span;
  const dx = 566/m.steps.length, w = Math.max(4, dx*.65);
  return <>{title}
    {m.partial && <p className="sequence-alert" role="status">来源不完整，不补造其余；余额只基于已返回变化。</p>}
    {Math.abs(m.difference || 0) > 1e-8 && <p className="sequence-alert" role="status">
      {m.partial ? "已知变动与期末差" : "总额不闭合，差"} {amount(m.difference)}，未补齐。</p>}
    <div className="sequence-scroll"><svg className="waterfall-svg" viewBox="0 0 600 225" role="img" aria-label="期初、增减、期末">
      <line x1="12" x2="588" y1={y(0)} y2={y(0)} className="waterfall-zero" />
      {m.steps.map((s,i)=> {
        const x=17+i*dx, floating=!s.boundary, top=Math.min(y(s.before),y(s.after));
        const next=m.steps[i+1];
        return <g key={i}><rect className={s.boundary ? "boundary" : s.delta >= 0 ? "up" : "down"}
          x={x} y={top} width={w} height={Math.max(1, Math.abs(y(s.after)-y(s.before)))} />
          {next && Math.abs((next.boundary ? next.after : next.before)-s.after)<1e-8 && <line className="waterfall-link"
            x1={x+w} x2={x+dx} y1={y(s.after)} y2={y(s.after)} />}
          <title>{s.label} · {floating ? signed(s.delta) : amount(s.delta)} · 余额 {amount(s.after)}</title>
          {m.steps.length <= 12 && <>
            <text x={x+w/2} y={top-5} textAnchor="middle">{floating ? signed(s.delta) : amount(s.delta)}</text>
            <text x={x+w/2} y="207" textAnchor="middle">{s.label.length>7 ? s.label.slice(0,6)+"…" : s.label}</text>
          </>}
        </g>;
      })}
    </svg></div>
    <details className="share-chart-data"><summary>核对每一步余额</summary><div className="sequence-scroll"><table className="sequence-table"><thead>
      <tr><th>项目</th><th>增减</th><th>起点</th><th>到达余额</th></tr></thead><tbody>
      {m.steps.map((s,i)=><tr key={i}><th scope="row">{s.label}</th><td>{s.boundary ? amount(s.delta) : signed(s.delta)}</td>
        <td>{amount(s.before)}</td><td>{amount(s.after)}</td></tr>)}
    </tbody></table></div></details>
  </>;
}
