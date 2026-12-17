import { useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Button, Input } from "antd";
import { CloseOutlined, SearchOutlined } from "@ant-design/icons";
import { chartShapes, type ChartShape, type ShapeAvailability } from "../chartCapabilities";
import "./ChartConversion.css";

const categories: [string, ChartShape[]][] = [
  ["趋势与对比", ["bar", "barh", "line", "area", "combo", "line_anomaly"]],
  ["占比与贡献", ["pie", "donut", "stack", "stack_pct", "pareto"]],
  ["分布与关联", ["scatter", "histogram", "boxplot", "heat", "calendar"]],
  ["结构与变化", ["funnel", "waterfall", "treemap", "sunburst", "cohort", "bullet"]],
];

const others = chartShapes.filter(s => !categories.some(([, types]) => types.includes(s.value)));
if (others.length) categories.push(["其他", others.map(s => s.value)]);

export default function ChartConversion({ available, current, anchor, back, choose }: {
  available: ShapeAvailability;
  current: ChartShape | null;
  anchor: HTMLElement;
  back: () => void;
  choose: (value: ChartShape | "table") => void;
}) {
  const [search, setSearch] = useState("");
  const panel = useRef<HTMLElement>(null);
  useLayoutEffect(() => {
    const node = panel.current!;
    function place() {
      const rect = anchor.getBoundingClientRect();
      const x = rect.left >= node.offsetWidth + 20 ? rect.left - node.offsetWidth - 6 : rect.right + 6;
      node.style.left = Math.max(12, Math.min(x, innerWidth - node.offsetWidth - 12)) + "px";
      node.style.top = Math.max(12, Math.min(rect.top, innerHeight - node.offsetHeight - 12)) + "px";
    }
    const outside = (e: Event) => {
      if (e.target instanceof Node && !node.contains(e.target)) back();
    };
    const escape = (e: KeyboardEvent) => {
      if (e.key === "Escape") { e.stopPropagation(); back(); anchor.focus({ preventScroll: true }); }
    };
    place();
    window.addEventListener("resize", place);
    document.addEventListener("scroll", place, true);
    document.addEventListener("pointerdown", outside, true);
    document.addEventListener("focusin", outside, true);
    document.addEventListener("keydown", escape, true);
    return () => {
      window.removeEventListener("resize", place);
      document.removeEventListener("scroll", place, true);
      document.removeEventListener("pointerdown", outside, true);
      document.removeEventListener("focusin", outside, true);
      document.removeEventListener("keydown", escape, true);
    };
  }, [anchor, back]);
  const term = search.toLowerCase().trim();
  const sections = categories.map(([name, values]) => ({
    name,
    options: chartShapes.filter(s => values.includes(s.value) && (name + s.label + s.value).toLowerCase().includes(term)),
  })).filter(group => group.options.length);
  const table = current && "转为表格table".includes(term);
  return createPortal(<section ref={panel} role="dialog" aria-label="图表转换" className="shape-chooser" onClick={e => e.stopPropagation()}>
    <header>
      <Button size="small" type="text" aria-label="关闭图表转换" icon={<CloseOutlined />} onClick={back} />
      <strong>图表转换</strong>
      {table && <Button type="link" size="small" onClick={() => choose("table")}>转为表格</Button>}
    </header>
    <Input size="small" allowClear autoFocus aria-label="搜索图表" placeholder="搜索图表或用途"
      prefix={<SearchOutlined />} value={search} onChange={e => setSearch(e.target.value)} />
    <div className="shape-options" key={term}>
      {sections.map(group => <div key={group.name} role="group" aria-label={group.name}>
        <h4>{group.name}</h4>
        <div>{group.options.map(({ label, value }) => {
          const state = available[value];
          return <button type="button" key={value} disabled={!state.enabled} aria-pressed={current === value}
            onClick={() => choose(value)}>
            <span>{label}{current === value && " · 当前"}</span>
            {!state.enabled && <small>{state.reason}</small>}
          </button>;
        })}</div>
      </div>)}
      {!sections.length && !table && <p role="status">没有匹配的图表</p>}
    </div>
  </section>, document.body);
}
