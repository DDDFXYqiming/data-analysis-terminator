import { chartRows } from "../chartData";
import { formatKpi, kpiCard, kpiRowsKey, signedKpi } from "../kpiCard";
import { sparkExtent, sparkPoints, sparkSegments } from "../tableSparklines";
import type { Block } from "../types";
import "./KpiCard.css";

export function KpiCard({ block }: { block: Block }) {
  const cfg = block.config;
  const card = kpiCard(chartRows(block.data, kpiRowsKey(block.data, cfg.rows)), cfg);
  const title = typeof cfg.title === "string" && cfg.title ? <div className="block-subtitle">{cfg.title}</div> : null;
  if (card.problem) return <>{title}<div className="muted" role="status">{card.problem}</div></>;
  const { delta, rate, verdict, unit, current, baseline, now, before, points } = card;
  const display = (n: number | null) => formatKpi(n) + (n === null ? "" : unit);
  const difference = delta === null ? "差额不可算" : [
    delta > 0 ? "↑ 上升" : delta < 0 ? "↓ 下降" : "＝ 持平", signedKpi(delta) + unit,
  ].join(" ");
  const values = points.map(p => p[1]);
  const coords = sparkPoints(values, sparkExtent([values]));
  const last = coords[coords.length - 1];
  return (
    <>{title}<section className="comparison-kpi" aria-label="对照指标卡">
      <div className="comparison-kpi-period">本期 · {current}</div>
      <strong className="comparison-kpi-value">{display(now)}</strong>
      <div className="comparison-kpi-baseline">对比 · {baseline || "无基期"} · {display(before)}</div>
      <div className="comparison-kpi-change">{difference} · {rate === null ? "变化率不可算" : signedKpi(rate) + "%"}
        {verdict && <span className="comparison-kpi-verdict" data-result={verdict}>{verdict}</span>}
      </div>
      {points.length > 0 && <div className="comparison-kpi-trend">
        {coords.length > 0 && <svg viewBox="0 0 100 24" aria-hidden="true">
          {sparkSegments(coords).map((segment, i) => segment.length === 1
            ? <circle key={i} cx={segment[0][0]} cy={segment[0][1]} r="1.7" />
            : <polyline key={i} points={segment.map(point => point.join(",")).join(" ")} />)}
          {cfg.mark_latest !== false && last && <circle className="comparison-kpi-last" cx={last[0]} cy={last[1]} r="2" />}
        </svg>}
        <div className="comparison-kpi-periods">
          <span>{points[0][0]} 至 {points[points.length - 1][0]}</span>
          {cfg.mark_latest !== false && <span>末点 · {display(points[points.length - 1][1])}</span>}
        </div>
        <details>
          <summary>查看各期数值</summary>
          <dl>{points.map(([p, n]) => <div key={p}><dt>{p}</dt><dd>{display(n)}</dd></div>)}</dl>
        </details>
      </div>}
    </section></>
  );
}
