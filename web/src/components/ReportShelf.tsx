import { useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { DownOutlined, UpOutlined } from "@ant-design/icons";
import { reducedMotion } from "../motion";
import { shelfLayout, type ShelfOrder } from "../reportShelf";

interface Props {
  samples: boolean;
  compact: boolean;
  selected: boolean;
  count: number;
  search: string;
  order: ShelfOrder;
  children: ReactNode;
}

export default function ReportShelf({ samples, compact, selected, count, search, order, children }: Props) {
  const name = samples ? "示例报告" : "我的报告";
  const viewport = useRef<HTMLDivElement>(null);
  const position = useRef({ index: 0, beforeSearch: 0, search, order });
  const [layout, setLayout] = useState(() => shelfLayout(0, 1, count, samples, compact));
  const [row, setRow] = useState(0);
  const { visible, last, step, columns } = layout;

  useLayoutEffect(() => {
    const el = viewport.current!;
    const saved = position.current;
    if (saved.order !== order) saved.index = saved.beforeSearch = 0;
    if (saved.search !== search) {
      if (!saved.search) saved.beforeSearch = saved.index;
      saved.index = search ? 0 : saved.beforeSearch;
    }
    saved.order = order;
    saved.search = search;
    function measure() {
      const height = el.getBoundingClientRect().height;
      if (!height) return; // hidden workspace or collapsed mobile tab
      const cols = Number(getComputedStyle(el).getPropertyValue("--shelf-columns"));
      const next = shelfLayout(height, cols, count, samples, compact);
      const start = Math.min(next.last, Math.floor(saved.index / cols));
      el.style.setProperty("--shelf-rows", String(next.visible));
      el.scrollTop = start * next.step;
      setRow(start);
      setLayout(next);
    }
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    return () => observer.disconnect();
  }, [compact, count, order, samples, search, selected]);

  function move(by: number) {
    const el = viewport.current!;
    const next = Math.max(0, Math.min(last, row + by));
    if (el.contains(document.activeElement)) el.focus({ preventScroll: true });
    el.scrollTo({ top: next * step, behavior: reducedMotion() ? "instant" : "smooth" });
  }

  return <section hidden={!count} className="report-shelf" data-examples={samples || undefined} data-selected={selected || undefined}
    data-tight={step < 74 || undefined} aria-label={name}
    onKeyDown={event => {
      if (!last || event.ctrlKey || event.metaKey || event.altKey || event.defaultPrevented) return;
      const delta: Record<string, number> = { ArrowUp: -1, ArrowDown: 1, PageUp: -visible, PageDown: visible, Home: -last, End: last };
      if (Object.prototype.hasOwnProperty.call(delta, event.key)) {
        event.preventDefault();
        move(delta[event.key]);
      }
    }}>
    <div className="shelf-heading">
      <h2>{name} <span>{count}</span></h2>
      {last > 0 && <div className="shelf-pager">
        <span aria-live="polite">{row * columns + 1} – {Math.min(count, (row + visible) * columns)}</span>
        <button type="button" aria-label={`${name}上一屏`} title="上一屏" aria-disabled={!row} onClick={() => row && move(-visible)}><UpOutlined /></button>
        <button type="button" aria-label={`${name}下一屏`} title="下一屏" aria-disabled={row >= last} onClick={() => row < last && move(visible)}><DownOutlined /></button>
      </div>}
    </div>
    <div className="report-grid" ref={viewport} tabIndex={last > 0 ? 0 : -1} aria-label={name} role="group"
      onScroll={event => {
        const el = event.currentTarget;
        if (!step || !el.clientHeight) return;
        const start = Math.min(last, Math.max(0, Math.round(el.scrollTop / step)));
        position.current.index = start * columns;
        setRow(start);
      }}>
      {children}
    </div>
  </section>;
}
