import { DownOutlined } from "@ant-design/icons";
import { EvidenceParagraphBlock } from "./EvidenceParagraphFields";
import { chartAxes, chartMarks, facetBinding, placedFacetPoints, markBinding } from "../chartMarks";
import { rankingTable, sampleTable } from "../businessRules";
import { createContext, useContext } from "react";
import { OrderEvidence, OrderEvidenceLink, type OrderAnchor } from "./ReadingOrderEvidence";
import {
  ARCHIVE_ORDER_COUNT as ORDER_COUNT,
  ARCHIVE_ORDER_BINDING_INVALID, archiveOrderBinding, orderBindingLabel, orderNumberAmount, storedOrderNumber,
} from "../archiveOrderBinding";
const ORDER_STORES = "history_store_complaints", ORDER_TREND = "archive_rollforward_series";
import { findingItems, findingText, numberedPreview, numberedToken, pendingProse, prosePreview } from "../findings";
import { previewCopy, ReferenceNotes } from "./ReferenceNotes";
import { METRIC_OPTIONAL_TYPES } from "./blockChoices";
import { matrixRows } from "../matrixRows";
import { floatingTooltip } from "../floatingTooltip";
import { aggregateCoverage } from "../aggregateCoverage";
import { rowChildrenOf, rowRatios } from "../blockRows";
import { minimumRowWidth, packCanvasRow, readableCanvasWidth, resizeCanvasRow, ROW_GAP, rowContentWidth } from "../canvasRowLayout";
import { Fragment, memo, useEffect, useLayoutEffect, useMemo, useRef, useState, type PointerEvent as ReactPointerEvent } from "react";
import ReactEChartsCore from "echarts-for-react/lib/core";
import * as echarts from "echarts/core";
import { BarChart, BoxplotChart, CustomChart, HeatmapChart, LineChart, PieChart, ScatterChart, SunburstChart, TreemapChart } from "echarts/charts";
import { GridComponent, TooltipComponent, VisualMapComponent, MarkLineComponent, MarkPointComponent } from "echarts/components";
import { SVGRenderer } from "echarts/renderers";
import { chartAvailability, chartShapeOf } from "../chartCapabilities";
import { facetMarks, lineSeriesField, longSeries } from "../longSeries";
import { chartMatrix } from "../chartMatrix";
import { chartCell, chartNumber, chartRowOptions, chartRows, chartRowsKey, isRow } from "../chartData";
import { reducedMotion, panelTime } from "../motion";
import { DetailPanel, detailSource } from "./TableDetails";
import { PROVINCE_COLUMN, provinceCells } from "../tableProvinces";
import { TableHeaders } from "./TableHeaders";
import { tableView } from "../tableViews";
import { tableData } from "../tableData";
import { mergeSpans } from "../tableMerge";
import { tableNoteIsRepeated, tableNotes } from "../tableNotes";
import { barCell, barRange } from "../tableDataBars";
import { NumberDisplayContext } from "../numberDisplayContext";
import { displayAlert, displayLabel, displayLink, displayRule, templateWan, type ColumnDisplay } from "../numberDisplay";
import { directionLegend, directionRule, matchRange, rangeLegend, rangeRule, tableMark } from "../tableCellMarks";
import type { Block } from "../types";
import { sparkColumn, sparkEnds, sparkExtent, sparkPoints, sparkSegments, sparkValues, type SparkPoint } from "../tableSparklines";

function DataChart({ option, block, onClick }: {
  option: Record<string, any>; block: Block; onClick?: (event: any) => void;
}) {
  // The wrapper's debounced size sensor otherwise redraws a second time after the dock stops.
  const sensor = useRef<ResizeObserver | null>(null);
  useLayoutEffect(() => () => sensor.current?.disconnect(), []);
  const followFrame = (chart: echarts.ECharts) => {
    sensor.current?.disconnect();
    const element = chart.getDom();
    sensor.current = new ResizeObserver(() => {
      if (chart.isDisposed() || !element.clientWidth || !element.clientHeight) return;
      if (element.clientWidth !== chart.getWidth() || element.clientHeight !== chart.getHeight()) {
        chart.resize({ width: element.clientWidth, height: element.clientHeight, silent: true, animation: { duration: 0 } });
      }
    });
    sensor.current.observe(element);
  };
  const { title: _title, ...shape } = block.config;
  const series = option.series.map((s: { type: string; name?: string }) => [s.type, s.name]);
  const motion = {
    animation: !reducedMotion(),
    animationDuration: panelTime,
    animationDurationUpdate: panelTime,
    animationEasing: "cubicInOut",
    animationEasingUpdate: "cubicInOut",
  };
  return (
    <ReactEChartsCore autoResize={false} onChartReady={followFrame}
      key={JSON.stringify([block.metric, shape, series, option.yAxis?.length])}
      echarts={echarts} option={{ ...option, ...motion, tooltip: floatingTooltip(option.tooltip) }} onEvents={onClick ? { click: onClick } : undefined}
      style={{ height: "var(--plot-size, 100%)", width: "var(--plot-size, 100%)" }} opts={{ renderer: "svg" }}
    />
  );
}

echarts.use([
  BoxplotChart, CustomChart,
  BarChart,
  HeatmapChart,
  LineChart,
  PieChart,
  ScatterChart,
  SunburstChart,
  TreemapChart,
  GridComponent,
  TooltipComponent,
  VisualMapComponent,
  MarkLineComponent,
  MarkPointComponent,
  SVGRenderer,
]);
import { palette, reportPalette, groupColors, alpha } from "../palette";
import { HintIcon } from "./HintIcon";
import { KpiCard } from "./KpiCard";
import { SequenceChart } from "./SequenceChart";
import { HierarchyChart } from "./HierarchyChart";
import { MixedChart } from "./MixedChart";
import { DistributionChart } from "./DistributionChart";
import { StateGrid } from "./StateGrid";
import { BulletChart } from "./BulletChart";
import { donutShares, shareNum, stackShares } from "../shareCharts";
import { bubbleDiameter, pairedPoints, type Point } from "../pairedPoints";
import "./ShareChart.css";

const SERIES = [
  reportPalette.primaryDeep,
  reportPalette.primary,
  reportPalette.inkTertiary,
  "#B4B8C1",
  "#D8DAE0",
];

export interface Theme {
  primary_color?: string;
  font_family?: string;
  name?: string;
}

const C = {
  hairline: palette.hairline,
  hairlineSoft: palette.hairlineSoft,
  ink: palette.ink,
  inkSecondary: palette.inkSecondary,
  inkTertiary: reportPalette.inkTertiary,
  primarySoft: alpha(reportPalette.primary, 0.14),
};

interface BlockRendererProps {
  block: Block;
  theme?: Theme;
  columnNotes?: Record<string, string>;
  loading?: boolean;
  editingTable?: boolean;
  interactive?: boolean;
  onRatiosChange?: (ratios: number[]) => void;
  childHandle?: (index: number, label: string) => React.ReactNode;
  onRemoveChild?: (index: number) => void;
}

function fmt(value: unknown, format?: string): string {
  if (value === null || value === undefined || value === "") return "—";
  const num = Number(value);
  switch (format) {
    case "int":
      return Number.isNaN(num) ? String(value) : Math.round(num).toLocaleString("en-US");
    case "float":
      return Number.isNaN(num) ? String(value) : num.toFixed(2);
    case "pct":
    case "pct2":
    case "percent2":
    case "percent":
      return Number.isNaN(num) ? String(value) : `${num.toFixed(2)}%`;
    case "pct1":
    case "percent1":
      return Number.isNaN(num) ? String(value) : `${num.toFixed(1)}%`;
    case "hours":
      return Number.isNaN(num) ? String(value) : num.toFixed(1);
  }
  if (typeof value === "number" && !Number.isInteger(value)) {
    return String(Number(value.toFixed(2)));
  }
  if (typeof value === "number" && Math.abs(value) >= 10000) {
    return value.toLocaleString("en-US");
  }
  return String(value);
}

function pick(row: unknown, key: string): unknown {
  let cur: any = row;
  for (const part of key.split(".")) {
    if (cur == null) return undefined;
    if (Array.isArray(cur) && /^\d+$/.test(part)) cur = cur[Number(part)];
    else if (typeof cur === "object") cur = cur[part];
    else return undefined;
  }
  return cur;
}

function pickPair(row: any, key: string): unknown {
  if (row && typeof row === "object" && key in row) return row[key];
  const prefix = "by_value_";
  if (key.startsWith(prefix)) {
    const label = key.slice(prefix.length);
    const list = row?.by_value ?? row?.by_second ?? row?.by_new ?? [];
    if (Array.isArray(list)) {
      const hit = list.find((x: any) => String(x.key) === label);
      return hit ? hit.count : 0;
    }
  }
  return pick(row, key);
}

function thresholdValue(raw: unknown): number {
  if (raw !== null && typeof raw === "object") {
    const obj = raw as Record<string, unknown>;
    for (const k of ["avg", "value", "count", "rate"]) {
      if (typeof obj[k] === "number") return obj[k] as number;
    }
    return NaN;
  }
  return Number(raw);
}

function BlockRowLayout({
  block,
  theme,
  loading,
  interactive,
  onRatiosChange,
  onRemoveChild,
  childHandle,
  columnNotes,
}: BlockRendererProps) {
  const children = useMemo(() => rowChildrenOf(block), [block]);
  const initial = rowRatios(block, children.length);
  const [preview, setPreview] = useState<number[] | null>(null);
  const [width, setWidth] = useState(0);
  const [limited, setLimited] = useState(false);
  const ratios = preview ?? initial;
  const root = useRef<HTMLDivElement>(null);
  const stopDrag = useRef<(() => void) | null>(null);
  const minima = useMemo(() => children.map(readableCanvasWidth), [children]);
  const layout = packCanvasRow(minima, ratios, width);
  const totalWeight = ratios.reduce((sum, ratio) => sum + ratio, 0);
  const fluidRow = !interactive && layout.lines === 1 && width >= minimumRowWidth(minima);
  const split = layout.lines === 1 && layout.spare > 1 && interactive && onRatiosChange;
  const previousLayout = useRef<{ lines: number; cells: Map<HTMLElement, [number, number]> }>(null);
  const movement = useRef<Animation[]>([]);
  useLayoutEffect(() => {
    const element = root.current;
    if (!element) return;
    const read = () => {
      const available = rowContentWidth(element);
      // In reading mode flexbox can divide a single line without a React render per pixel.
      if (available > 0) setWidth(!interactive && available >= minimumRowWidth(minima) ? minimumRowWidth(minima) : available);
    };
    read();
    const observer = new ResizeObserver(read);
    observer.observe(element);
    return () => observer.disconnect();
  }, [interactive, minima]);
  useLayoutEffect(() => {
    const cells = new Map(Array.from(root.current?.querySelectorAll<HTMLElement>(":scope > .block-row-cell") ?? [],
      el => [el, [el.offsetLeft, el.offsetTop] as [number, number]]));
    const previous = previousLayout.current;
    previousLayout.current = { lines: layout.lines, cells };
    if (!previous || previous.lines === layout.lines || reducedMotion() || stopDrag.current) return;
    movement.current.forEach(a => a.cancel());
    movement.current = [...cells].flatMap(([el, [left, top]]) => {
      const old = previous.cells.get(el);
      if (!old || (left === old[0] && top === old[1])) return [];
      return [el.animate([{ translate: `${old[0] - left}px ${old[1] - top}px` }, { translate: "0 0" }],
        { duration: panelTime, easing: getComputedStyle(el).getPropertyValue("--ease").trim() || "ease" })];
    });
  }, [layout.lines, width]);
  useEffect(() => () => stopDrag.current?.(), [block, interactive, width]);
  if (!children.length) return null;
  let offset = 4;
  const positions = layout.widths.slice(0, -1).map(cell => (offset += cell + ROW_GAP, offset - ROW_GAP / 2));
  const startDrag = (index: number, event: ReactPointerEvent) => {
    if (!split || !onRatiosChange || !root.current || event.button !== 0 || stopDrag.current) return;
    event.preventDefault();
    event.stopPropagation();
    const target = event.currentTarget as HTMLElement;
    const zoom = root.current.getBoundingClientRect().width / Math.max(root.current.offsetWidth, 1);
    const { pointerId } = event;
    let lastX = event.clientX;
    let current = initial;
    let aborted = false;
    target.setPointerCapture(pointerId);
    const move = (e: PointerEvent) => {
      if (aborted || e.pointerId !== pointerId || e.clientX === lastX) return;
      const update = resizeCanvasRow(current, index, (e.clientX - lastX) / zoom, minima, width);
      current = update.result;
      lastX = e.clientX;
      setLimited(update.limited);
      setPreview(current);
    };
    const key = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      e.stopPropagation();
      e.preventDefault();
      aborted = true;
      setPreview(null);
      setLimited(false);
      // Keep capture until the physical pointer is released; otherwise its final
      // click can open the parent card's inspector under the moving divider.
    };
    const cancel = () => {
      target.removeEventListener("pointermove", move);
      target.removeEventListener("pointerup", end);
      target.removeEventListener("lostpointercapture", cancel);
      target.removeEventListener("pointercancel", cancel);
      document.removeEventListener("keydown", key, true);
      if (target.hasPointerCapture(pointerId)) target.releasePointerCapture(pointerId);
      stopDrag.current = null;
      setPreview(null);
      setLimited(false);
    };
    const end = (e: PointerEvent) => {
      move(e);
      cancel();
      if (!aborted && Math.abs(current[index] - initial[index]) > 1e-7) onRatiosChange(current);
    };
    stopDrag.current = cancel;
    target.addEventListener("pointermove", move);
    target.addEventListener("pointerup", end);
    target.addEventListener("lostpointercapture", cancel);
    target.addEventListener("pointercancel", cancel);
    document.addEventListener("keydown", key, true);
  };
  return (
    <div ref={root} data-lines={layout.lines}
      className={"block-row-layout" + (interactive ? " interactive" : "")}>
      {children.map((child, index) => (
        <div className="block-row-cell" key={index} data-column={index} data-readable-width={minima[index]} data-sample-block={child.sample === true}
          style={fluidRow ? { flex: `${100 * ratios[index] / totalWeight} 1 0px`, minWidth: minima[index] }
            : width ? { flexBasis: Math.floor(layout.widths[index] * 100) / 100 } : undefined}>
          {childHandle?.(index, String(child.config.title || child.metric || child.type))}
          {interactive && onRemoveChild && children.length > 1 && (
            <button type="button" className="block-row-remove"
              aria-label={`移除并排第 ${index + 1} 块`}
              title="移除此块，剩下的一块恢复独占一行"
              onClick={(event) => { event.stopPropagation(); onRemoveChild(index); }}>×</button>
          )}
          {/* Wait for column widths so ECharts never initializes at full-row width. */}
          {width > 0 && renderBlock(child, theme, loading, columnNotes)}
        </div>
      ))}
      {split && positions.map((position, index) => (
        <button type="button" key={`split-${index}`} className="block-row-splitter"
          style={{ insetInlineStart: position - 8 }}
          role="separator" aria-orientation="vertical" aria-valuenow={Math.round(position / width * 100)}
          onClick={e => e.stopPropagation()}
          onBlur={() => setLimited(false)}
          onKeyDown={e => {
            if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
            e.preventDefault();
            e.stopPropagation();
            const update = resizeCanvasRow(initial, index, e.key === "ArrowLeft" ? -12 : 12, minima, width);
            setLimited(update.limited);
            if (Math.abs(update.result[index] - initial[index]) > 1e-7) onRatiosChange?.(update.result);
          }}
          aria-label={`调整第 ${index + 1} 和第 ${index + 2} 块宽度`}
          title="拖动或按左右方向键调整宽度"
          onPointerDown={(event) => startDrag(index, event)}
        />
      ))}
      {limited && <span className="row-resize-note" role="status">已到最小可读宽度</span>}
    </div>
  );
}

function FieldsBlock({ block }: { block: Block }) {
  const policy = useContext(NumberDisplayContext);
  const cfg = block.config as any;
  const data = (block.data ?? {}) as any;
  const items: any[] = cfg.items ?? [];
  return (
    <div className="kpi-row">
      {items.map((item, idx) => {
        let raw = pick(data, item.key);
        if (raw && typeof raw === "object" && !Array.isArray(raw)) {
          raw = (raw as any)[item.pick ?? "count"];
        }
        const isAccent =
          item.key === "mom_pct" ||
          item.key === "growth" ||
          String(item.label ?? "").includes("环比");
        const legacy = item.format ?? (isAccent ? "percent" : undefined);
        const {rule} = displayRule(policy, block.metric, item.number_display as ColumnDisplay | undefined, legacy);
        let display: string;
        if (rule) {
          display = displayLabel(raw, {...rule, sign: rule.sign ?? (isAccent && typeof raw === "number" && raw > 0)}, legacy);
        } else if (isAccent && raw !== null && raw !== undefined && raw !== "") {
          const n = Number(raw);
          display = Number.isNaN(n)
            ? String(raw)
            : `${n > 0 ? "+" : ""}${n.toFixed(2)}%`;
        } else {
          display = fmt(raw, item.format);
        }
        return (
          <div className="kpi-cell" key={idx}>
            <div className={"kpi-value" + (isAccent ? " accent" : "")}>
              {display}
            </div>
            <div className="kpi-label">{item.label ?? item.key}</div>
          </div>
        );
      })}
    </div>
  );
}

function TableSpark({ points, latest, title }: { points: SparkPoint[]; latest: string; title: string }) {
  return <span className="table-spark" title={title}>
    <svg viewBox="0 0 100 24" aria-hidden="true">
      {sparkSegments(points).map((segment, i) => segment.length === 1
        ? <circle key={i} cx={segment[0][0]} cy={segment[0][1]} r="2" />
        : <polyline key={i} points={segment.map(point => point.join(",")).join(" ")} />)}
    </svg>
    <span>{latest}</span>
  </span>;
}

export const TableEditing = createContext(false);

function LedgerOnlyTable({ block, children }: { block: Block; children: React.ReactNode }) {
  const editing = useContext(TableEditing);
  const [expanded, setExpanded] = useState(false);
  return <div className="ledger-only-table">
    <div className="ledger-only-notice">
      <strong>仅台账 · {String(block.config.ledger_sheet || "未指定工作表")}</strong>
      {!!block.config.title && <span>{String(block.config.title)}</span>}
      {editing && children && <button type="button" aria-expanded={expanded} aria-label="台账预览"
        onClick={event => { event.stopPropagation(); setExpanded(!expanded); }}><DownOutlined /></button>}
    </div>
    {expanded && children}
  </div>;
}

function TableBlock({ block, columnNotes }: { block: Block; columnNotes?: Record<string, string> }) {
  const numberPolicy = useContext(NumberDisplayContext);
  const cfg = block.config as any;
  const table = tableData(block);
  const [expanded, setExpanded] = useState<{ticket:string; index:number}>();
  const source = detailSource(block);
  const requested = Array.isArray(cfg.detail_fields) && cfg.detail_fields.length > 0 && !cfg.table_view?.mode && !table.rankWindow;
  const ticket = requested && JSON.stringify(cfg.detail_fields)===JSON.stringify(source?.selected) ? source?.ticket : undefined;
  const indexes = new Map(ticket ? table.originalRows.map((row,i)=>[row,i] as const) : []);
  let presentation;
  try {
    presentation = tableView(block.data, cfg, table.originalRows, table.filteredRows);
  } catch (error) {
    return <div role="alert">{String(error instanceof Error ? error.message : error)}</div>;
  }
  let columns: typeof table.columns = presentation?.columns ?? (block.data?.pivotSeries ? table.columns : table.columns.filter(c => !c.header_hidden));
  if (table.rankWindow && !table.rankWindow.rows.length) return <>
    {cfg.title && <div className="block-subtitle">{String(cfg.title)}</div>}
    <p className="table-notes" role="status">{table.rankWindow.note}</p>
  </>;
  if (table.invalidFilter) return <div role="alert">表格筛选条件无效，请检查 row_filter 的列名、运算符和取值。</div>;
  const pivot = block.data?.pivotSeries;
  const sampleView=!block.sample&&!presentation ? sampleTable(block.data,cfg,block.metric) : undefined;
  const businessRank=!block.sample&&!presentation&&!sampleView?.rows ? rankingTable(block.data,cfg) : undefined;
  if(businessRank?.column)columns=[businessRank.column,...columns];
  const sourceRows = sampleView?.rows ?? businessRank?.rows ?? (presentation ? table.filteredRows : pivot ? table.rows.filter(row => row.pivot_kind !== "汇总") : table.rows);
  const limit = cfg.limit_unbounded || table.rankWindow ? sourceRows.length : Number(cfg.limit ?? (pivot ? 2000 : 200));
  const rows: typeof table.rows = presentation ? presentation.rows : !columns.length ? [] : pivot
    ? [...sourceRows.slice(0, limit), ...table.rows.filter(row => row.pivot_kind === "汇总")]
    : sourceRows.slice(0, limit);
  const omitted = ["groups", "join_months"].includes(cfg.table_view?.mode) ? 0 : Math.max(0, sourceRows.length - limit);
  if (cfg.province_column && !presentation && !pivot) columns = [...columns, {key: PROVINCE_COLUMN, label:"主要省份"}];
  const displayRules = columns.map(c=>displayRule(numberPolicy, block.metric, c.number_display as ColumnDisplay | undefined, typeof c.format === "string" ? c.format : undefined).rule);
  const cellLabel = (value: unknown, index: number) => {
    const legacy = typeof columns[index].format === "string" ? columns[index].format as string : undefined;
    const rule = displayRules[index];
    return rule ? displayLabel(value, rule, legacy) : fmt(value, legacy);
  };
  // The body supplement is rendered and checked by AuthoredNote; keep the old editable ledger-only preview.
  const notes = tableNotes(block, columns, columnNotes, Boolean(cfg.ledger_only) || typeof cfg.note !== "string");
  const provinceValues = cfg.province_column ? provinceCells(block, rows) : undefined;
  const cellValue = (row: typeof rows[number], key: string) =>
    key === PROVINCE_COLUMN ? provinceValues?.get(row) : chartCell(row, key) ?? (key.startsWith("by_value_") ? pickPair(row, key) : undefined);
  const ranges = columns.map(c => c.threshold == null && c.data_bar
    ? barRange(c.data_bar, rows.map(row => cellValue(row, c.key))) : null);
  const autoBars = columns.some((c, i) => ranges[i] && (c.data_bar as { mode: string }).mode === "auto");
  const marks = columns.map(c => c.threshold == null ? rangeRule(c.cell_mark) ?? directionRule(c.cell_mark) : null);
  const trends = columns.map(c => sparkColumn(c));
  const mergeOn = columns.map((c, ci) => Boolean(c.merge) && !trends[ci]);
  const mergeKeys = [...new Set(columns.filter((_, ci) => mergeOn[ci]).map((c) => c.key))];
  const mergeMap = mergeKeys.length ? mergeSpans(rows, mergeKeys) : {};
  const coveredRows = columns.map((_, ci) => {
    if (!mergeOn[ci]) return null;
    const spans = mergeMap[columns[ci].key] || {};
    const covered = new Set<number>();
    for (const start of Object.keys(spans)) {
      const from = Number(start) + 1;
      const to = Number(start) + spans[Number(start)];
      for (let r = from; r < to; r += 1) covered.add(r);
    }
    return covered;
  });
  const spanOf = (ci: number, ri: number) =>
    mergeOn[ci] ? (mergeMap[columns[ci].key] || {})[ri] : undefined;
  const sequences = trends.map(rule => rule ? rows.map(row => sparkValues(row, rule)) : []);
  const scales = trends.map((rule, i) => rule?.scale === "column" ? sparkExtent(sequences[i]) : null);
  const trendLegend = columns.flatMap((column, i) => {
    const rule = trends[i];
    if (!rule) return [];
    return [<p key={i}>{String(column.label ?? column.key)}趋势：{rule.scale === "column"
      ? "展示行共用刻度，可对比绝对高低" : "逐行刻度，只比较各行自身走势"}
      {rule.order === "latest_desc" && !cfg.table_order ? "；按末值降序，空值在末尾" : ""}。</p>];
  });
  const legends = columns.flatMap((column, i) => {
    const rule = marks[i];
    if (!rule) return [];
    const title = String(column.label ?? column.key);
    if (rule.mode === "direction") return [<p key={i}>{title}：{directionLegend(rule)}</p>];
    return [<p key={i}>{title}区间（按原数值）：
      {rangeLegend(rule).map((level, band) => {
        const hit = rows.find(row => matchRange(rule, cellValue(row, column.key)) === band);
        const sample = hit && fmt(cellValue(hit, column.key), typeof column.format === "string" ? column.format : undefined);
        return <span key={band} className={`data-mark is-${level.tone}`}>
          {level.bounds} {level.text}{sample ? `（例：${sample}）` : ""}
        </span>;
      })}
    </p>];
  });
  return (
    <>
      {cfg.title && (
        <div className="block-subtitle">
          {cfg.title}
        </div>
      )}
      <div className="block-scroll">
      <table className="block-table" data-width={columns.length >= 6 ? "wide" : "compact"}>
        <TableHeaders columns={ticket ? [...columns,{key:"",label:"核对"}] : columns}/>
        <tbody>
          {!rows.length && (
            <tr><td colSpan={columns.length || 1}>{block.metric && block.data == null ? "尚未取数" :
              typeof block.data?._error === "string" ? block.data._error :
              cfg.empty_text ?? (cfg.rows && block.data && !(cfg.rows in block.data) ?
                `未返回「${cfg.rows}」数据，请核对数据行映射。` : "当前范围没有符合条件的记录。")}</td></tr>
          )}
          {rows.map((row, ri) => {
            const index = indexes.get(row);
            const open = ticket && index !== undefined && expanded?.ticket === ticket && expanded.index === index;
            return <Fragment key={ri}>
            <tr className={presentation?.summary?.has(ri) ? "table-summary" : undefined}>
              {columns.map((c, ci) => {
                if (coveredRows[ci]?.has(ri)) return null;
                const mergeSpan = spanOf(ci, ri);
                const rule = trends[ci];
                if (rule) {
                  const seq = sequences[ci][ri];
                  const ends = sparkEnds(seq);
                  if (!ends) return <td key={ci} rowSpan={mergeSpan}>无趋势数据</td>;
                  const extent = rule.scale === "column" ? scales[ci] : sparkExtent([seq]);
                  const title = `首值 ${cellLabel(ends.firstValue, ci)}（${rule.fields[ends.first]}）；末值 ${cellLabel(ends.lastValue, ci)}（${rule.fields[ends.last]}）`;
                  return <td key={ci} rowSpan={mergeSpan}><TableSpark points={sparkPoints(seq, extent)} latest={cellLabel(ends.lastValue, ci)} title={title} /></td>;
                }
                const raw = cellValue(row, c.key);
                if (c.threshold !== undefined && c.threshold !== null) {
                  const n = thresholdValue(raw);
                  const bad = !Number.isNaN(n) && n < Number(c.threshold);
                  return (
                    <td key={ci} rowSpan={mergeSpan}>
                      <span className={bad ? "th-bad" : "th-ok"}>
                        {bad
                          ? String(c.threshold_text ?? "异常")
                          : String(c.threshold_ok_text ?? "正常")}
                      </span>
                    </td>
                  );
                }
                const label = cellLabel(raw, ci);
                const mark = tableMark(raw, marks[ci]);
                const shown = mark?.plus && !label.startsWith("+") ? `+${label}` : label;
                const field = c.key === "base" ? "valid" : c.key === "converted" ? "complaints" : c.key === "pct" ? "rate" : undefined;
                const group = chartCell(row,"group");
                const amount = chartNumber(raw);
                const basis: OrderAnchor|undefined = !block.sample && !presentation && !pivot && !mergeSpan && field && amount!==null && !mark
                  && cfg.rows==="groupRows" && typeof group==="string"
                  ? block.metric===ORDER_STORES ? {label:group,storeLabel:group,expected:{field,value:amount}}
                    : (block.metric===ORDER_TREND || block.metric===ORDER_COUNT) && /^\d{4}-(?:0[1-9]|1[0-2])$/.test(group)
                    ? {label:group,month:group,expected:{field,value:amount}} : undefined : undefined;
                const link = displayLink(raw, displayRules[ci]);
                const content = basis ? <OrderEvidenceLink target={basis}>{shown}</OrderEvidenceLink>
                  : link ? <a href={link} target="_blank" rel="noreferrer">{shown}</a>
                  : mark ? <>{shown}<span className={`data-mark is-${mark.tone}`}>{mark.text}</span></> : shown;
                const painted = displayAlert(raw,displayRules[ci])
                  ? <span className="th-bad" title="超出显示阈值">{content}</span> : content;
                const cell = barCell(raw, ranges[ci]);
                if (!cell) return <td key={ci} rowSpan={mergeSpan}>{painted}</td>;
                return <td key={ci} rowSpan={mergeSpan} className="data-bar-cell">
                  <div className="data-bar-track">
                    <span aria-hidden="true" className="data-bar-zero" style={{ left: `${cell.zero}%` }} />
                    {cell.width > 0 && <span aria-hidden="true" className={`data-bar-fill${cell.negative ? " is-negative" : ""}`}
                      style={{ left: `${cell.left}%`, width: `${cell.width}%` }} />}
                    <span className="data-bar-value">{painted}{cell.overflow && <small>（{cell.overflow}）</small>}</span>
                  </div>
                </td>;
              })}
              {ticket && <td><button className="detail-link" disabled={index===undefined} aria-expanded={!!open}
                aria-label={`${open?"收起":"查看"}第${ri+1}行明细`}
                onClick={e=>{e.stopPropagation();setExpanded(open || index===undefined ? undefined : {ticket,index});}}>
                {open?"收起":"明细"}</button></td>}
            </tr>
            {open && <tr><td colSpan={columns.length+1}>
              <DetailPanel key={ticket+index} ticket={ticket} index={index} close={()=>setExpanded(undefined)}/>
            </td></tr>}
            </Fragment>;
          })}
        </tbody>
      </table>
      {(sampleView?.note||sampleView?.review)&&<p className="muted" role="status">{sampleView.note||sampleView.review}</p>}
      {businessRank?.note&&<p className="muted" role="status">{businessRank.note}</p>}
      {businessRank?.review&&<p className="muted" role="status">{businessRank.review}</p>}
      </div>
      {requested && !ticket && <p className="table-notes">{!source && block.data?.engine==="duckdb"
        ? "未获明细权限或当前来源不支持下钻。" : "未加载明细。请保存配置后重新取数。"}</p>}
      {table.rankWindow && <p className="table-notes" role="note">{table.rankWindow.note}</p>}
      {omitted > 0 && cfg.show_limit_note !== false && <p className="table-notes" role="note">
        共 {sourceRows.length} 条，{table.orderNote}展示前 {limit} 条。
      </p>}
      {autoBars && <p className="table-notes">数据条自动范围按本表当前显示的数值行计算（含显示的小计）。</p>}
      {legends.length > 0 && <div className="table-notes" role="note">{legends}</div>}
      {trendLegend.length > 0 && <div className="table-notes" role="note">{trendLegend}</div>}
      {notes.length > 0 && (
        <div className="table-notes" role="note">
          {notes.map((line, index) => <p key={index}>{line}</p>)}
        </div>
      )}
    </>
  );
}

function HeatBlock({ block, theme }: { block: Block; theme?: Theme }) {
  const cfg = block.config, data = block.data ?? {};
  const rows = chartRows(data, chartRowsKey(data, cfg.rows));
  const matrix = chartMatrix(data, rows, cfg);
  const title = cfg.title && <div className="block-subtitle">{String(cfg.title)}</div>;
  if (!matrix.rows.length) return <>{title}<div className="muted" role="status">{matrix.note}</div></>;
  const primary = String(cfg.color || theme?.primary_color || SERIES[0]);
  const cells = matrix.values.flatMap((row, y) => row.flatMap((value, x) => value === null ? [] : [[x, y, value]]));
  const option = {
    grid: { left: 80, right: 24, top: 30, bottom: 72, containLabel: true },
    tooltip: { position: "top", renderMode: "richText", formatter: ({data: [x,y,n]}: {data:number[]}) =>
      `${matrix.rows[y]} · ${matrix.cols[x]}：${shareNum(n)}${matrix.unit}` },
    xAxis: { type: "category", name: matrix.colLabel, nameLocation: "middle", nameGap: 25,
      data: matrix.cols, splitArea: { show: true }, axisLabel: { fontSize: 10, rotate: matrix.cols.length > 7 ? 28 : 0 } },
    yAxis: { type: "category", name: matrix.rowLabel, inverse: true,
      data: matrix.rows, splitArea: { show: true }, axisLabel: { fontSize: 10 } },
    visualMap: { min: matrix.min, max: matrix.max, calculable: true, orient: "horizontal", left: "center", bottom: 4,
      formatter: (v: number) => shareNum(v) + matrix.unit, inRange: { color: ["#eef2ff", primary] } },
    series: [{ type: "heatmap", data: cells, label: { show: true, fontSize: 9,
      formatter: ({value}: {value:number[]}) => shareNum(value[2]) + (matrix.unit === "%" ? "%" : "") },
      itemStyle: { borderColor: "#fff", borderWidth: 1 } }],
  };
  const layout = isRow(data._wordMatrixLayout) ? data._wordMatrixLayout : null;
  return <>{title}<div className="muted share-chart-note">{matrix.note}</div>
    {layout && <p className="muted" role="status">按保存配置的 Word 图数：{String(layout.count)} 幅{layout.note ? " · "+String(layout.note):""}</p>}
    <div className="chart-frame dense-chart"><DataChart option={option} block={block} /></div></>;
}

function FacetLines({ block, labels, groups, values, colors, unit, seriesField }: {
  block: Block; labels: string[]; groups: string[]; values: (number|null)[][]; colors: string[]; unit: string; seriesField:string;
}) {
  const cfg = block.config, opts = isRow(cfg.chart_options) ? cfg.chart_options : {};
  const shared = opts.facet_scale !== "independent";
  const finite = values.flat().filter((v): v is number => v !== null);
  const min = finite.length ? Math.min(...finite) : 0, max = finite.length ? Math.max(...finite) : 1;
  const pad = (max-min) * .16 || Math.max(Math.abs(min)*.12, 1);
  const placed=placedFacetPoints(block,facetBinding(block,seriesField),{labels,groups,values,problem:""});
  return <>
    {cfg.title && <div className="block-subtitle">{String(cfg.title)}</div>}
    <div className="muted share-chart-note">{shared ? "共享量轴" : "各分面独立量轴"}{unit && ` · ${unit}`}；缺期断开</div>
    <div style={{display:"grid", gridTemplateColumns:"repeat(auto-fit,minmax(min(100%,230px),1fr))",gap:12}}>
      {groups.map((group,i) => {
        const explicit=placed.filter(p=>p.series===group);
        const points = facetMarks(values[i], String(opts.facet_marks ?? "")).filter(p=>!explicit.some(m=>m.i===p.i));
        const option = {
          grid: {left: 30,right: 24,top: 32,bottom: 40,containLabel:true},
          tooltip: {trigger:"axis", valueFormatter:(v:number|null)=>v==null?"缺报":shareNum(v)+unit},
          xAxis: { type:"category", data:labels, axisLabel:{rotate:labels.length > 5 || labels.some(x=>x.length>8)?25:0,
            fontSize:9, overflow:"truncate", width:84} },
          yAxis: { type:"value", scale:true, ...(shared ? {min:min-pad,max:max+pad}:{}),
            axisLabel:{fontSize:9,formatter:(v:number)=>shareNum(v)+unit} },
          series: [{name:group,type:"line",data:values[i],connectNulls:false,itemStyle:{color:colors[i % colors.length]},
            markPoint:{symbol:"circle",symbolSize:5,data:[...points.map(({i,value,change})=>({
              coord:[labels[i],value],value,label:{show:true,position:"top",formatter:shareNum(value)+unit+change},
            })),...explicit.map(({i,value,change,number})=>({
              coord:[labels[i],value],value,symbol:"diamond",symbolSize:9,itemStyle:{color:"#a21d45"},
              label:{show:true,position:i===0 ? "topRight" : i===labels.length-1 ? "topLeft":"top",
                formatter:number+" · "+shareNum(value)+unit+(change==null?"":" · "+shareNum(change)+"%")},
            }))]}}],
        };
        return <section aria-label={`分面 ${group}`} key={group}>
          <strong>{group}</strong><div className="chart-frame" style={{height:190}}>
            <DataChart option={option} block={block}/>
          </div>
          {explicit.map(p=><div className="muted share-chart-note" key={p.number}>
            标记 {p.number} · {p.series} / {p.label}：{shareNum(p.value)}{unit}
            {p.hasChange && ("；变化率 "+(p.change==null?"—":shareNum(p.change)+"%"))}{p.note && "；"+p.note}
          </div>)}
        </section>;
      })}
    </div>
  </>;
}

function PairedChart({ block, theme }: { block: Block; theme?: Theme }) {
  const cfg = block.config, data = block.data ?? {};
  const title = cfg.title ? <div className="block-subtitle">{String(cfg.title)}</div> : null;
  const xv = String(cfg.scatter_x || ""), yv = String(cfg.scatter_y || "");
  if (!xv || !yv || xv === yv) return <>{title}<div role="status" className="muted">请选择两个不同的数值字段作为 X、Y。</div></>;
  const rows = chartRows(data, typeof cfg.rows === "string" ? cfg.rows : chartRowOptions(data)[0] || "rows");
  const { shown, accepted, rejected, partial, sized, scale, clipped } = pairedPoints(rows, cfg);
  const groups = [...new Set(shown.map(p => p.group))].sort();
  const primary = String(cfg.color || theme?.primary_color || SERIES[0]);
  const colors = [primary, ...groupColors.filter(c => c.toLowerCase() !== primary.toLowerCase())];
  const unit = String(cfg.scatter_unit || "");
  const sizeText = (p: Point) => p.size === null ? "缺失" : p.size < 0 ? `${shareNum(p.size)}${unit}（负值，不编码）` :
    `${shareNum(p.size)}${unit}${p.size > scale ? "（截顶）" : ""}`;
  const option = {
    grid: { left: 58, right: 45, top: 30, bottom: 56, containLabel: true },
    xAxis: { type: "value", scale: true, boundaryGap: ["5%", "5%"], name: xv, nameLocation: "middle", nameGap: 30 },
    yAxis: { type: "value", scale: true, boundaryGap: ["8%", "8%"], name: yv },
    tooltip: { trigger: "item", renderMode: "richText", formatter: ({ data }: { data: { sample: Point } }) => {
      const p = data.sample;
      return [p.name || p.group, `${xv}：${shareNum(p.x)} · ${yv}：${shareNum(p.y)}`,
        sized ? "大小：" + sizeText(p) : "", `同坐标 ${p.overlap} 条`].filter(Boolean).join("\n");
    } },
    series: groups.map((group, i) => ({
      name: group, type: "scatter",
      itemStyle: { color: colors[i % colors.length], opacity: .74 },
      data: shown.filter(p => p.group === group).map(p => ({
        value: [p.x, p.y], sample: p,
        symbol: !sized || (p.size !== null && p.size > 0) ? "circle" :
          p.size === null ? "emptyDiamond" : p.size === 0 ? "emptyCircle" : "rect",
        symbolRotate: p.size !== null && p.size < 0 ? 45 : 0,
        symbolSize: sized ? bubbleDiameter(p.size, scale) : 8,
      })),
    })),
  };
  const legend = scale > 0 ? [scale / 9, scale * 4 / 9, scale] : [];
  return <>{title}
    <div className="paired-axis-label">有效配对 {accepted} 行 · 排除 {rejected} 行
      {partial ? ` · 按输入顺序仅显示前 ${shown.length} 行` : ""}</div>
    {!shown.length ? <div className="muted" role="status">当前没有有效数值对。</div> : <>
      {groups.length > 1 && <div className="chart-legend">{groups.map((g, i) =>
        <span className="chart-legend-item" key={g}><span className="chart-legend-dot"
          style={{ background: colors[i % colors.length] }} />{g}</span>)}</div>}
      <div className="chart-frame paired-chart"><DataChart option={option} block={block} /></div>
      {sized && <><div className="paired-size-legend">{legend.map(n => <span key={n}>
        <svg width="26" height="26" viewBox="0 0 36 36" aria-hidden="true"><circle cx="18" cy="18" r={bubbleDiameter(n, scale)/2} /></svg>
        {shareNum(n)}{unit}</span>)}</div>
        <div className="muted share-chart-note">面积按正数原值编码，极小点保留可见标记。
          空心圆为零，空心菱形为缺失，实心菱形为负值。{clipped ? ` ${clipped} 个截顶。` : ""}</div></>}
      <details className="share-chart-data"><summary>查看已展示配对</summary>
        <table className="paired-details-table"><thead><tr><th>X</th><th>Y</th><th>样本</th>{sized && <th>大小</th>}<th>同坐标条数</th></tr></thead>
          <tbody>{shown.map((p, i) => <tr key={i}><td>{shareNum(p.x)}</td><td>{shareNum(p.y)}</td>
            <td>{p.name || p.group}</td>{sized && <td>{sizeText(p)}</td>}<td>{p.overlap}</td></tr>)}</tbody></table></details>
    </>}
  </>;
}

function ShareChart({ block, theme }: { block: Block; theme?: Theme }) {
  const cfg = block.config as any, data = block.data ?? {};
  const rows = chartRows(data, cfg.rows ?? (chartRowOptions(data)[0] || "rows"));
  const label = String(cfg.label || "key"), value = String(cfg.value || "count");
  const limit = Number(cfg.limit) || 0;
  const title = cfg.title && <div className="block-subtitle">{cfg.title}</div>;
  const opts = cfg.chart_options ?? {};
  const primary = cfg.color || opts.color || theme?.primary_color || SERIES[0];
  const colors = [primary, ...groupColors.filter(c => c.toLowerCase() !== String(primary).toLowerCase())];
  if (Array.isArray(cfg.value) && cfg.value.length !== 1) {
    return <>{title}<div role="status" className="muted">请选择一个可加的数值字段</div></>;
  }
  if (cfg.chart_type === "stack_pct") {
    const { groups, items, partial, limited } = stackShares(data, rows, label, String(cfg.group ?? ""), value, limit);
    if (!items.length) return <>{title}<div role="status" className="muted">请配置类别、系列和可加数值。</div></>;
    const option = {
      grid: { left: 55, right: 16, top: 16, bottom: 38 },
      tooltip: { trigger: "axis", renderMode: "richText", formatter: (args: any[]) => {
        const item = items[args[0]?.dataIndex];
        if (!item) return "";
        if (item.problem) return `${item.label} · ${item.problem}`;
        return [`${item.label} · 组内总数 ${shareNum(item.total)}`, ...groups.flatMap(group => {
          const n = item.values.get(group);
          return n === undefined ? [] : [`${group}：${shareNum(n)}（${shareNum(n/item.total*100)}%）`];
        })].join("\n");
      } },
      xAxis: { type: "category", data: items.map(x => x.label) },
      yAxis: { type: "value", min: 0, max: 100, axisLabel: { formatter: "{value}%" } },
      series: groups.map((group, i) => ({
        type: "bar", stack: "share", name: group, itemStyle: { color: colors[i % colors.length] },
        data: items.map(row => row.problem ? null : (row.values.get(group) ?? 0) / row.total * 100),
      })),
    };
    return <>{title}
      <div className="chart-legend">{groups.map((g, i) => <span className="chart-legend-item" key={g}>
        <span className="chart-legend-dot" style={{ background: colors[i % colors.length] }} />{g}</span>)}</div>
      <div className="muted share-chart-note">{partial ? "数据可能截断，只展示已返回分项的构成。" : "按每个类别自身总数计算，图例不改变分母。"}
        {limited && " 展示上限按完整类别计算。"}</div>
      <div className="chart-frame"><DataChart option={option} block={block} /></div>
      {items.some(item => item.problem) && <div role="status" className="muted share-chart-note">
        {items.filter(item => item.problem).map(item => `${item.label}：${item.problem}`).join("；")}
      </div>}
      <details className="share-chart-data"><summary>查看各组原数与占比</summary>
        {items.map(item => <div key={item.label}><strong>{item.label}</strong>
          {item.problem ? ` · ${item.problem}` : <>
            {" · 组内总数 " + shareNum(item.total)}
            <ul>{groups.filter(g => item.values.has(g)).map(g => <li key={g}>
              {g}：{shareNum(item.values.get(g)!)}（{shareNum(item.values.get(g)! / item.total * 100)}%）
            </li>)}</ul></>}
        </div>)}</details></>;
  }
  const percent = value === "share_pct" || opts.donut_basis === "percent";
  const donut = donutShares(data, rows, label, value, limit, percent, opts.donut_complete === true, String(opts.donut_total || ""));
  if (donut.problem) return <>{title}<div className="muted" role="status">{donut.problem}</div></>;
  const unit = String(opts.unit || cfg.unit || "");
  const note = percent ? "仅有全体占比，原始总量未知。" : donut.partial ? "全量未知，仅按已返回数据计算构成。" : "中心显示全量，灰色扇区为未单列部分。";
  const option = {
    tooltip: { trigger: "item", renderMode: "richText", formatter: (item: any) => {
      const p = donut.items[item.dataIndex];
      return p ? `${p.name}：${percent ? "" : shareNum(p.amount) + unit + " · "}${shareNum(p.share)}%` : "";
    } },
    series: [{ type: "pie", radius: ["51%", "77%"], center: ["50%", "50%"], stillShowZeroSum: false,
      label: { show: false },
      data: donut.items.map((p, i) => ({ name: p.name, value: p.share,
        itemStyle: { color: p.rest ? reportPalette.inkTertiary : colors[i % colors.length] } })),
    }],
  };
  return <>{title}<div className="chart-frame share-ring">
    <DataChart option={option} block={block} />
    <div className="share-ring-center"><strong>{donut.center === null ? "—" : shareNum(donut.center) + unit}</strong>
      <span>{donut.center === null ? "全量未知" : "总量"}</span></div></div>
    <div className="chart-legend">{donut.items.map((p, i) => <span className="chart-legend-item" key={p.name}>
      <span className="chart-legend-dot" style={{ background: p.rest ? reportPalette.inkTertiary : colors[i % colors.length] }} />
      {p.name} {shareNum(p.share)}%</span>)}</div><div className="muted share-chart-note">{note}</div></>;
}

function StackBlock({ block, theme }: { block: Block; theme?: Theme }) {
  const cfg = block.config as any;
  const data = (block.data ?? {}) as any;
  const rows = Array.isArray(data[cfg.rows ?? "items"]) ? data[cfg.rows ?? "items"] : data.rows ?? [];
  const labelKey = String(cfg.label ?? "key");
  const valueKey = String(cfg.value ?? "count");
  const groupKey = String(cfg.group ?? "");
  const labels: string[] = [];
  const groups: string[] = [];
  const values = new Map<string, Map<string, number>>();
  for (const row of rows) {
    const label = String(pick(row, labelKey) ?? "");
    if (!label) continue;
    if (!labels.includes(label)) labels.push(label);
    const cell = groupKey ? pick(row, groupKey) : "数量";
    const pairs: [string, number][] = Array.isArray(cell)
      ? cell.map((item: any) => [String(item?.key ?? "数量"), Number(item?.count ?? 0)])
      : [[String(cell ?? "数量"), Number(pick(row, valueKey) ?? 0)]];
    for (const [group, raw] of pairs) {
      const name = group || "数量";
      if (!groups.includes(name)) groups.push(name);
      const byLabel = values.get(name) ?? new Map<string, number>();
      byLabel.set(label, (byLabel.get(label) ?? 0) + (Number.isFinite(Number(raw)) ? Number(raw) : 0));
      values.set(name, byLabel);
    }
  }
  const primary = String(cfg.color || theme?.primary_color || SERIES[0]);
  const colors = [primary, ...SERIES];
  const option = {
    grid: { left: 58, right: 24, top: 34, bottom: 32 },
    tooltip: { trigger: "axis" },
    legend: groups.length > 1 ? { top: 0 } : undefined,
    xAxis: { type: "category", data: labels, boundaryGap: false },
    yAxis: { type: "value" },
    series: groups.map((group, index) => ({
      name: group,
      type: "line",
      stack: "total",
      data: labels.map((label) => values.get(group)?.get(label) ?? 0),
      areaStyle: { opacity: 0.18 },
      itemStyle: { color: colors[index % colors.length] },
      lineStyle: { color: colors[index % colors.length] },
    })),
  };
  return (
    <>
      {cfg.title && <div className="block-subtitle">{cfg.title}</div>}
      {labels.length ? (
        <div className="chart-frame">
          <DataChart option={option} block={block} />
        </div>
      ) : (
        <div className="muted" style={{ fontSize: 12, padding: "24px 0" }}>请检查分组、标签和数值字段。</div>
      )}
    </>
  );
}

function ChartBlock({
  block,
  theme,
  loading,
}: {
  block: Block;
  theme?: Theme;
  loading?: boolean;
}) {
  const evidence = useContext(OrderEvidence);
  const chartEvidence = useRef<HTMLDivElement>(null);
  const cfg = block.config as any;
  const data = (block.data ?? {}) as any;
  const currentShape = chartShapeOf(block);
  const availability = chartAvailability(block)[currentShape];
  if (!availability.enabled) {
    return (
      <div className="chart-unavailable" role="status">
        {cfg.title && <div className="block-subtitle">{cfg.title}</div>}
        <div className="chart-unavailable-title">当前图表形态不可用</div>
        <div className="chart-unavailable-reason">{availability.reason}</div>
        <div className="chart-unavailable-help">可切回表格，或在“图表转换”里选择当前数据支持的图形。</div>
      </div>
    );
  }
  if (cfg.chart_type === "bullet") return <BulletChart block={block} primary={theme?.primary_color} />;
  if (["calendar", "cohort"].includes(String(cfg.chart_type))) return <StateGrid block={block} />;
  if (["histogram", "boxplot"].includes(String(cfg.chart_type))) return <DistributionChart block={block}
    primary={theme?.primary_color} chart={option => <DataChart option={option} block={block} />} />;
  if (["combo", "pareto"].includes(String(cfg.chart_type))) return <MixedChart block={block}
    primary={theme?.primary_color} chart={(option)=><DataChart option={option} block={block} />} />;
  if (["treemap", "sunburst"].includes(String(cfg.chart_type))) return <HierarchyChart block={block}
    primary={theme?.primary_color} chart={(option,onClick)=><DataChart option={option} block={block} onClick={onClick} />} />;
  if (cfg.chart_type === "scatter") return <PairedChart block={block} theme={theme} />;
  if (["funnel", "waterfall"].includes(String(cfg.chart_type))) return <SequenceChart block={block} />;
  if (["stack_pct", "donut"].includes(String(cfg.chart_type))) return <ShareChart block={block} theme={theme} />;
  if (String(cfg.chart_type ?? "bar") === "heat") return <HeatBlock block={block} theme={theme} />;
  if (String(cfg.chart_type ?? "bar") === "stack") return <StackBlock block={block} theme={theme} />;
  const configuredColor = cfg.color || cfg.chart_options?.color;
  const blockColor = typeof configuredColor === "string" ? configuredColor.trim() : "";
  const primary = blockColor || theme?.primary_color || SERIES[0];
  const primarySoft = (() => {
    if (!primary) return C.primarySoft;
    const h = primary.replace("#", "");
    if (h.length !== 6) return C.primarySoft;
    const r = parseInt(h.slice(0, 2), 16);
    const g = parseInt(h.slice(2, 4), 16);
    const b = parseInt(h.slice(4, 6), 16);
    if ([r, g, b].some((n) => Number.isNaN(n))) return C.primarySoft;
    return `rgba(${r}, ${g}, ${b}, 0.14)`;
  })();
  const chartType = cfg.chart_type ?? "bar";
  const legacy = ["stack", "heat", "line_anomaly"].includes(chartType) || (chartType === "area" && cfg.group);
  const rowsKey = legacy ? cfg.rows ?? "points" : chartRowsKey(data, cfg.rows);
  const source = legacy ? data[rowsKey] ?? data.points ?? data.items : chartRows(data, rowsKey);
  const rows = Array.isArray(source) ? source : [];
  const labelKey = String(cfg.label ?? "key");
  const valueKeys: string[] = (Array.isArray(cfg.value) ? cfg.value : [cfg.value])
    .map((v: unknown) => String(v ?? "").trim())
    .filter((v: string, i: number, all: string[]) => v && all.indexOf(v) === i);
  if (!valueKeys.length) valueKeys.push("count");
  const valueKey = valueKeys[0];
  const limit = Number(cfg.limit);
  const order = legacy ? undefined : cfg.chart_options?.value_order;
  const ordered = order === "asc" || order === "desc";
  const shown = !ordered && limit > 0 ? rows.slice(0, limit) : rows;
  const lineChoice = chartType === "line" ? lineSeriesField(cfg.chart_options?.series_field, cfg.group) : null;
  if (lineChoice?.problem) return <div role="status" className="chart-unavailable">{lineChoice.problem}</div>;
  const splitField = lineChoice?.field || (chartType === "bar" ? cfg.chart_options?.series_field : undefined);
  const series = splitField
    ? [primary, ...groupColors.filter((color) => color.toLowerCase() !== primary.toLowerCase())]
    : [primary, ...SERIES.slice(1)];
  const split = splitField ? longSeries(rows, labelKey, splitField, valueKey, chartType === "line",
    limit, order, cfg.chart_options?.sort_series) : null;
  if (split && (split.problem || valueKeys.length !== 1 || splitField === labelKey || splitField === valueKey)) {
    return <div role="status" className="chart-unavailable">{split.problem || "请分别选择标签、系列和一个数值字段"}</div>;
  }
  if (split && chartType === "line" && cfg.chart_options?.line_layout === "facet")
    return <FacetLines block={block} labels={split.labels} groups={split.groups} values={split.values}
      colors={series} seriesField={String(splitField)} unit={String(cfg.chart_options?.unit || cfg.unit || (valueKey === "share_pct" ? "%" : ""))}/>;
  const numerator = split ? undefined : cfg.chart_options?.numerator;
  const seriesTotals: Map<string, number>[] = valueKeys.map(() => new Map<string, number>());
  const labelOrder: string[] = [];
  const entries: [string, number][] = [];
  if (legacy) {
    for (const row of shown) {
      entries.push([String(pick(row, labelKey) ?? ""), Number(pick(row, valueKey) ?? 0)]);
    }
  } else if (!split) {
    for (const row of shown) {
      const label = chartCell(row, labelKey);
      if ((typeof label !== "string" && typeof label !== "number") || !String(label).trim()) continue;
      const name = String(label);
      const cells: (number | null)[] = [];
      for (const key of valueKeys) {
        let value = chartNumber(chartCell(row, numerator || key));
        if (value === null) { cells.push(null); continue; }
        if (numerator) {
          const base = chartNumber(row.count);
          if (base === null) { cells.push(null); continue; }
          value = base ? value / base * 100 : 0;
        }
        cells.push(value);
      }
      if (cells.every((v) => v === null)) continue;
      if (!labelOrder.includes(name)) labelOrder.push(name);
      cells.forEach((value, i) => {
        if (value === null) return;
        const totals = seriesTotals[i];
        totals.set(name, (totals.get(name) ?? 0) + value);
      });
    }
  }
  let labels: string[];
  if (split) {
    labels = split.labels;
  } else if (legacy) {
    let points = entries;
    if (ordered) {
      points = points.slice().sort((a, b) => order === "asc" ? a[1] - b[1] : b[1] - a[1]);
      if (limit > 0) points.splice(limit);
    }
    labels = points.map(([label]) => label);
    seriesTotals[0] = new Map(points);
  } else {
    labels = labelOrder;
    if (ordered) {
      const first = seriesTotals[0];
      labels = labels.slice().sort((a, b) =>
        order === "asc" ? (first.get(a) ?? 0) - (first.get(b) ?? 0) : (first.get(b) ?? 0) - (first.get(a) ?? 0));
      if (limit > 0) labels = labels.slice(0, limit);
    }
  }
  const seriesKeys = split?.groups ?? valueKeys;
  const seriesValues = split?.values ?? seriesTotals.map((totals) => labels.map((label) => totals.has(label) ? totals.get(label)! : null));
  const values = seriesValues[0];
  const dualAxis = (() => {
    if (split || valueKeys.length < 2) return false;
    const median = (arr: (number | null)[]) => {
      const abs = arr.filter((v): v is number => v !== null)
        .map((v) => Math.abs(v)).filter((v) => v > 0).sort((a, b) => a - b);
      if (!abs.length) return 0;
      return abs[Math.floor(abs.length / 2)];
    };
    const a = median(seriesValues[0]);
    const b = median(seriesValues[1]);
    if (!a || !b) return false;
    return Math.max(a, b) / Math.min(a, b) >= 20;
  })();
  const points: [string, number][] = labels.map((label, i) => [label, values[i] ?? 0]);

  const isLine = chartType === "line" || chartType === "line_anomaly" || chartType === "area";
  const isPie = chartType === "pie";
  const canReadTrend = evidence && isLine && !block.sample && (block.metric===ORDER_TREND || block.metric===ORDER_COUNT)
    && rowsKey==="groupRows" && labelKey==="group" && valueKey==="pct";
  const orderMonths = canReadTrend ? labels.filter(label=>/^\d{4}-(?:0[1-9]|1[0-2])$/.test(label)) : [];
  const knowMonth = (month: string, source: HTMLElement) => {
    if (evidence && orderMonths.includes(month)) evidence({label:month,month},source);
  };
  const isBarh = chartType === "barh" || chartType === "bar" && ["true", "1", "yes"].includes(String(cfg.chart_options?.vertical ?? "").toLowerCase());
  const pct = valueKey === "share_pct" || Boolean(numerator) || ["1", "true", "yes"].includes(String(cfg.chart_options?.pct).toLowerCase());
  const binding = markBinding(block);
  const axes = chartAxes(binding ? cfg.chart_axes : null);
  const notes = block.sample ? [] : chartMarks(cfg.chart_annotation, binding).flatMap((point, i) => {
    const index = labels.indexOf(point.label);
    return index >= 0 && Number.isFinite(values[index]) ? [{ ...point, number: i + 1, value: values[index] }] : [];
  });
  const unit = axes.unit || cfg.chart_options?.unit || cfg.unit || (pct ? "%" : "");
  const axisBase = axes.value || ((!isLine && (cfg.chart_options?.xlabel || cfg.xlabel)) || cfg.chart_options?.ylabel || cfg.ylabel || cfg.chart_options?.unit || cfg.unit || (pct ? "占比(%)" : ""));
  const axisLabel = axes.unit && axisBase && !axisBase.includes(axes.unit) ? axisBase + "（" + axes.unit + "）" : axisBase || axes.unit;
  const rawShare = (isPie || chartType === "bar") && valueKey === "share_pct" && !numerator;
  const formatValue = (value: unknown) => split && (value == null || value === "-") ? "缺失" : (rawShare ? Number(value).toFixed(2) : Number(value).toLocaleString("en-US")) + unit;
  const pieData: { name: string; value: number; itemStyle?: { color: string } }[] = isPie
    ? points.map(([name, value]) => ({ name, value })) : [];
  const pieValues = values.filter((v): v is number => v !== null);
  if (isPie && rawShare && unit === "%" && pieValues.length && pieValues.every((v) => v >= 0)) {
    const gap = 100 - pieValues.reduce((sum, v) => sum + v, 0);
    if (gap > Math.max(0.01, values.length * 0.005) + 1e-9) {
      let name = "其余";
      for (let i = 1; labels.includes(name); i++) name = i === 1 ? "其余（未展示）" : `其余（未展示 ${i}）`;
      pieData.push({ name, value: Number(gap.toFixed(2)), itemStyle: { color: "#b4b8c1" } });
    }
  }

  const option: any = isPie
    ? {
        tooltip: {
          trigger: "item",
          ...(rawShare && {
            renderMode: "richText",
            formatter: (p: { name: string; value: number }) => `${p.name}: ${formatValue(p.value)}`,
          }),
          textStyle: { fontSize: 12, fontFamily: "Inter" },
        },
        series: [
          {
            type: "pie",
            stillShowZeroSum: false,
            radius: ["48%", "70%"],
            data: pieData,
            color: series,
            itemStyle: { borderColor: palette.canvas, borderWidth: 1 },
            label: {
              fontSize: 11,
              fontFamily: "Inter",
              color: C.inkSecondary,
              formatter: pct ? (p: { name: string; value: number }) => `${p.name}\n${formatValue(p.value)}` : "{b}\n{d}%",
            },
            labelLine: { lineStyle: { color: C.hairline } },
          },
        ],
      }
    : {
        grid: { left: axes.category && isBarh ? 79 : 56, right: dualAxis ? 64 : notes.length ? 34 : 24,
          top: seriesKeys.length > 1 ? 52 : notes.length ? 35 : 28, bottom: axes.category && !isBarh ? 49 : 28 },
        tooltip: {
          trigger: "axis",
          textStyle: { fontSize: 12, fontFamily: "Inter" },
          valueFormatter: formatValue,
        },
        xAxis: {
          type: "category",
          data: labels,
          ...(axes.category ? { name: axes.category, nameLocation: "middle", nameGap: 27,
            nameTextStyle: { color: C.inkSecondary, fontSize: 11 } } : {}),
          boundaryGap: !isLine,
          axisLine: { lineStyle: { color: C.hairline } },
          axisLabel: { fontSize: 11, color: C.inkTertiary, fontFamily: "Inter" },
          axisTick: { show: false },
        },
        yAxis: dualAxis
          ? [
              {
                type: "value",
                name: axisLabel,
                scale: isLine,
                splitLine: { lineStyle: { color: C.hairlineSoft } },
                axisLabel: { fontSize: 11, color: C.inkTertiary, fontFamily: "Inter", formatter: (v: number) => v.toLocaleString("en-US") },
              },
              {
                type: "value",
                name: valueKeys[1],
                scale: true,
                splitLine: { show: false },
                axisLabel: { fontSize: 11, color: C.inkTertiary, fontFamily: "Inter", formatter: (v: number) => v.toLocaleString("en-US") },
              },
            ]
          : {
              type: "value",
              name: axisLabel,
              scale: isLine,
              splitLine: { lineStyle: { color: C.hairlineSoft } },
              axisLabel: {
                fontSize: 11,
                color: C.inkTertiary,
                fontFamily: "Inter",
                formatter: (v: number) => v.toLocaleString("en-US"),
              },
            },
        series: seriesValues.map((data, i) => ({
          name: split || seriesKeys.length > 1 ? seriesKeys[i] : undefined,
          type: isLine ? "line" : "bar",
          data,
          smooth: false,
          symbol: "circle",
          symbolSize: 5,
          yAxisIndex: dualAxis && i === 1 ? 1 : 0,
          itemStyle: { color: series[i % series.length], borderRadius: isLine ? 0 : [3, 3, 0, 0] },
          lineStyle: { width: 2, color: series[i % series.length] },
          areaStyle: chartType === "area" ? { color: primarySoft } : undefined,
          ...(i === 0 && notes.length ? { markPoint: {
            symbol: "diamond", symbolSize: 17, silent: true, itemStyle: { color: "#a21d45" },
            label: { show: true, color: "#fff", fontSize: 9, formatter: "{b}" },
            data: notes.map(note => ({ name: String(note.number), coord: [note.label, note.value] })),
          } } : {}),
          label: cfg.chart_options?.values
            ? {
                show: true,
                position: "top",
                fontSize: 11,
                fontFamily: "Inter",
                color: C.inkSecondary,
                formatter: (p: any) => formatValue(p.value),
              }
            : { show: false },
        })),
      };

  if (isBarh) {
    const categoryAxis = option.xAxis;
    option.xAxis = option.yAxis;
    option.yAxis = { ...categoryAxis, inverse: true };
    if (notes.length) option.series[0].markPoint.data = notes.map(note =>
      ({ name: String(note.number), coord: [note.value, note.label] }));
  }
  if (chartType === "line_anomaly") {
    const anomalyRows = (data.anomaly_rows ?? data.rows ?? []) as any[];
    const anomalies = anomalyRows.filter((row) => row?.kind).map((row) => {
      const label = String(row.month ?? row.key ?? "");
      return {
        name: `${row.kind}${row.amplitude ? ` ${row.amplitude}` : ""}`,
        value: [label, Number(row.count ?? seriesTotals[0]?.get(label) ?? 0)],
      };
    }).filter((point) => labels.includes(String(point.value[0])));
    if (anomalies.length) {
      option.series.push({
        type: "scatter",
        name: "异常",
        data: anomalies,
        symbolSize: 12,
        itemStyle: { color: "#dc2626" },
        z: 5,
      });
    }
  }

  return (
    <>
      {cfg.title && (
        <div className="block-subtitle">
          {cfg.title}
        </div>
      )}
      {labels.length === 0 ? (
        <div className="muted" style={{ fontSize: 12, padding: "24px 0" }}>
          {loading ? (
            <>
              取数中…
              <HintIcon text="这个指标要跑一次真实模块，可能需要十几秒。" />
            </>
          ) : block.metric && block.data == null ? "尚未取数" : shown.length ? (
            `请检查 ${rowsKey} 的标签和数值字段：没有可绘制的数据。`
          ) : (
            `数据行 ${rowsKey} 暂无数据`
          )}
        </div>
      ) : (
        <>
          {(split || seriesKeys.length > 1) && (
            <div className="chart-legend">
              {seriesKeys.map((key, i) => (
                <span className="chart-legend-item" key={key}>
                  <span className="chart-legend-dot" style={{ background: series[i % series.length] }} />
                  {key}
                </span>
              ))}
            </div>
          )}
          <div className={dualAxis || (isBarh && labels.length > 8) ? "chart-frame dense-chart" : "chart-frame"}
            ref={chartEvidence} tabIndex={orderMonths.length?-1:undefined}>
            <DataChart option={option} block={block} onClick={orderMonths.length ? event=>{
              if(event.componentType==="series" && chartEvidence.current)knowMonth(String(event.name),chartEvidence.current);
            } : undefined}/>
          </div>
          {!!notes.length && <ul aria-label="图中人工标记" className="muted" style={{ fontSize: 12 }}>
            {notes.map(note => <li key={note.label}>标记 {note.number} · {note.label}：{note.note || "人工标记"}</li>)}
          </ul>}
          {!!orderMonths.length&&<div className="order-evidence-months" aria-label="趋势月份的数字依据">
            {orderMonths.map(month=><OrderEvidenceLink key={month} target={{month,label:month}}>{month}</OrderEvidenceLink>)}
          </div>}
          {split && (
            <div className="muted" style={{ fontSize: 12 }}>
              同组重复值求和{seriesValues.some((arr) => arr.includes(null)) ? " · 缺失留空，不计为零" : ""}
              {labels.length > 20 ? " · 类别较多，建议缩小展示范围" : ""}
            </div>
          )}
        </>
      )}
    </>
  );
}

function CatalogBlock({ block }: { block: Block }) {
  const cfg = block.config as any;
  const items: any[] = cfg.items ?? [];
  return (
    <div>
      {cfg.title && (
        <div className="block-subtitle">
          {cfg.title}
        </div>
      )}
      {items.map((it, i) => (
        <div className="catalog-item" key={i}>
          <span className="catalog-icon">{i + 1}</span>
          <div>
            <div className="cat-name">{it.name}</div>
            {it.formula && <div className="cat-desc">{it.formula}</div>}
            {(it.note ?? it.desc) && (
              <div className="cat-desc">
                {it.note ?? it.desc}
              </div>
            )}
          </div>
        </div>
      ))}
    </div>
  );
}

function RankedBlock({ block }: { block: Block }) {
  const cfg = block.config as any;
  const data = (block.data ?? {}) as any;
  let items: any[] = data.items ?? data.rows ?? [];
  if (!Array.isArray(items)) items = [];
  const limit = Number(cfg.limit ?? items.length);
  const shown = items.slice(0, limit);
  const max = Math.max(...shown.map((r) => Number(r.count ?? 0)), 1);
  return (
    <>
      {cfg.title && (
        <div className="block-subtitle">
          {cfg.title}
        </div>
      )}
      <div className="ranked-list">
        {shown.map((r, i) => (
          <div className="ranked-row" key={i}>
            <span className="rank-name">{r.key ?? r.name}</span>
            <span className="rank-bar">
              <i style={{ width: `${(Number(r.count ?? 0) / max) * 100}%` }} />
            </span>
            <span className="rank-count">
              {Number(r.count ?? 0).toLocaleString("en-US")}
            </span>
          </div>
        ))}
      </div>
    </>
  );
}

function TextBlock({ block }: { block: Block }) {
  const policy = useContext(NumberDisplayContext);
  const archive = useContext(OrderEvidence);
  const cfg = block.config as any;
  const data = (block.data ?? {}) as any;
  if (block.type === "summary") {
    const err = typeof data._error === "string" ? data._error : "";
    if (!data.text && err) {
      return (
        <div className="template-text" style={{ color: "#868a97" }}>
          {err}
        </div>
      );
    }
    const text = data.text || cfg.empty_text || "";
    return <div className="template-text">{text}</div>;
  }
  const text = String(cfg.text ?? "");
  const value = (token:string,key:string,kind?:string) => {
    const v = pick(data,key);
    if (v === undefined || v === null || v === "") return token;
    if (kind) return templateWan(v, kind, policy, block.metric) ?? fmt(v, kind);
    return String(v);
  };
  const scalarToken = /\{([A-Za-z_][A-Za-z0-9_.]*)(?::([a-z][a-z0-9_]*))?\}/g;
  const prose = prosePreview(block, "text", text);
  const numbered = numberedPreview(block, text);
  const numberLabel = (token: string) => numbered?.values[token] ?? "〔保存后核对编号〕";
  const copyTokens = new RegExp(numberedToken().source + "|" + scalarToken.source, "g");
  const body = (copy: string) => pendingProse(copy.replace(copyTokens, (token, key, kind) =>
    key ? value(token, key, kind) : numberLabel(token)));
  const renderBody = (content: React.ReactNode) => <div className="template-text">
    {content}
    <ReferenceNotes issues={prose?.issues ?? numbered?.issues ?? []} />
  </div>;
  if(!archive)return renderBody(previewCopy(prose) ?? body(text));
  const bound=archiveOrderBinding(block);
  if(bound)return renderBody(bound.map((part,i)=>{
    if(part.state==="literal")return part.text.replace(numberedToken(), numberLabel);
    if(part.state==="other")return body(part.text);
    if(part.state!=="ready")return <span key={i} aria-label={part.text}>{part.text}</span>;
    return <OrderEvidenceLink key={i} target={{label:orderBindingLabel[part.field],
      expected:{field:part.field,value:part.amount}}}>{part.text}</OrderEvidenceLink>;
  }));
  const typed=storedOrderNumber(block);
  if(!typed.attached)return renderBody(previewCopy(prose) ?? body(text));
  const b=typed.binding;
  if(!b)return renderBody(<>{body(text)} <span role="status">{ARCHIVE_ORDER_BINDING_INVALID}</span></>);
  return renderBody(<>{body(text.slice(0,b.start))}<OrderEvidenceLink target={{
    label:"已选门店 · "+orderBindingLabel[b.field],month:b.month,store:b.store,
    expected:{field:b.field,value:orderNumberAmount(b.text,b.field)!,datasetVersion:b.datasetVersion,
      valid:b.valid,complaints:b.complaints},
  }}>{b.text}</OrderEvidenceLink>{body(text.slice(b.start+b.text.length))}</>);
}

function PairsLongBlock({ block }: { block: Block }) {
  const cfg = block.config;
  const child = String(cfg.sub_name || "by_value");
  const outer = Array.isArray(block.data?.buckets) ? block.data.buckets.filter(isRow) : [];
  const rows = (Number(cfg.outer_limit) ? outer.slice(0, Number(cfg.outer_limit)) : outer).flatMap(group => {
    const nested = group[child];
    const subs = isRow(nested) && Array.isArray(nested.buckets) ? nested.buckets.filter(isRow) : [];
    return (Number(cfg.inner_limit) ? subs.slice(0, Number(cfg.inner_limit)) : subs).map(row => {
      const total = Number(group.doc_count) || 1;
      return [group.key, row.key, row.doc_count, Number(row.doc_count) / total * 100];
    });
  }).slice(0, Number(cfg.limit ?? 60));
  const labels = [cfg.outer_label || "名称", cfg.sub_label || "子项", cfg.count_label || "数量", cfg.share_label || "组内占比"];
  return <>
    {Boolean(cfg.title) && <div className="block-subtitle">{String(cfg.title)}</div>}
    <table className="block-table">
      <thead><tr>{labels.map((label, i) => <th key={i}>{String(label)}</th>)}</tr></thead>
      <tbody>{rows.map((row, i) => <tr key={i}>
        {row.map((v, col) => <td key={col}>{fmt(v, col === 3 ? "pct2" : col === 2 ? "int" : undefined)}</td>)}
      </tr>)}</tbody>
    </table>
  </>;
}

function PairsBlock({ block }: { block: Block }) {
  const cfg = block.config as any;
  const data = (block.data ?? {}) as any;
  let rows: any[] = data.items ?? [];
  if (!Array.isArray(rows)) rows = [];
  const columns: any[] = cfg.columns ?? [];
  const limit = Number(cfg.limit ?? rows.length);
  const shown = rows.slice(0, limit);
  return (
    <>
      {cfg.title && (
        <div className="block-subtitle">
          {cfg.title}
        </div>
      )}
      <table className="block-table">
        <thead>
          <tr>
            {columns.length > 0 ? (
              columns.map((c, i) => <th key={i}>{c.label ?? c.key}</th>)
            ) : (
              <>
                <th>名称</th>
                <th>数量</th>
              </>
            )}
          </tr>
        </thead>
        <tbody>
          {shown.map((r, ri) => (
            <tr key={ri}>
              {columns.length > 0 ? (
                columns.map((c: any, ci: number) => {
                  const raw = pickPair(r, String(c.key));
                  if (c.threshold !== undefined && c.threshold !== null) {
                    const n = thresholdValue(raw);
                    const bad = !Number.isNaN(n) && n < Number(c.threshold);
                    const label = bad ? c.threshold_text : c.threshold_ok_text;
                    return (
                      <td key={ci}>
                        <span className={bad ? "th-bad" : "th-ok"}>
                          {label ?? (bad ? "异常" : "正常")}
                        </span>
                      </td>
                    );
                  }
                  return <td key={ci}>{fmt(raw, c.format)}</td>;
                })
              ) : (
                <>
                  <td>{r.key}</td>
                  <td>{fmt(r.count, "int")}</td>
                </>
              )}
            </tr>
          ))}
        </tbody>
      </table>
    </>
  );
}

function StatsBlock({ block }: { block: Block }) {
  const policy = useContext(NumberDisplayContext);
  const cfg = block.config as any;
  const data = (block.data ?? {}) as any;
  const items: any[] = cfg.items ?? [
    ["count",cfg.count_label || "数量"],["avg","平均值"],["50.0","中位数(P50)"],["95.0","P95"],["max","最大值"],
  ].map(([key,label])=>({key,label:cfg.labels?.[key] ?? label}));
  return <>
    {cfg.title && <div className="block-subtitle">{cfg.title}</div>}
    <div className="kpi-row">
      {items.map((item,i)=>{
        const slots=[data,data.stats,data.percentiles];
        const slot=slots.find(s=>s && Object.prototype.hasOwnProperty.call(s,item.key));
        if (!slot) return null;
        const raw=slot[item.key];
        const legacy=item.format || (item.key==="count" ? "int" : "hours");
        const {rule}=displayRule(policy,block.metric,item.number_display ?? cfg.number_display,legacy);
        return <div className="kpi-cell" key={i}>
          <div className="kpi-value">{rule ? displayLabel(raw,rule,legacy) : fmt(raw,legacy)}</div>
          <div className="kpi-label">{item.label ?? item.key}</div>
        </div>;
      })}
    </div>
  </>;
}

function FindingsBlock({ block }: { block: Block }) {
  const rows = findingItems(block).map((item, index) => findingText(block, item, index));
  const texts = rows.map(previewCopy).filter(Boolean);
  return <div className="findings-box">
    <strong>{String(block.config.title || "核心发现")}</strong>
    {block.config.paragraph ? <div>{texts.join(" ")}</div> :
      <ul style={{margin:"4px 0",paddingInlineStart:20}}>{texts.map((text,i) => <li key={i}>{text}</li>)}</ul>}
    {rows.map((row, index) => <ReferenceNotes key={index} issues={row.issues}
      at={`第 ${index + 1} 条 · ${row.metric || "无指标"}`} />)}
  </div>;
}

function ScopeBlock({ block }: { block: Block }) {
  const preview = block.data?._scopePreview as {text: string; values: Record<string, string>} | undefined;
  const template = String(block.config.text ?? preview?.text ?? block.data?.scope ?? block.data?.text ?? block.config.empty_text ?? "");
  const prose = prosePreview(block, "text", template);
  const values = preview?.values;
  let unresolved = false;
  const text = template.replace(/\{[a-zA-Z_][a-zA-Z0-9_.]*(?::[a-z][a-z0-9_]*)?\}/g, token => {
    const value = values?.[token];
    if (value) return value;
    unresolved = true;
    return "—";
  });
  return <div className="scope-copy">
    <span>数据范围与口径</span>
    <p>{(previewCopy(prose) ?? pendingProse(text)) || "本节暂无口径说明。"}</p>
    {prose ? <ReferenceNotes issues={prose.issues} /> :
      unresolved && <small>部分引用暂无结果，修改引用后保存并重新取数。</small>}
  </div>;
}

function SupplementalTable({ block }: { block: Block }) {
  const cfg = block.config as Record<string, any>;
  const data = block.data ?? {};
  let headers: string[], rows: (string | number)[][], footer: (string | number)[] | undefined;
  if (block.type === "matrix") {
    ({ headers, rows, footer } = matrixRows(data, cfg));
  } else if (block.type === "count") {
    headers = ["指标", "数量"];
    const count = data.doc_count ?? data.total ?? data.value;
    rows = count == null ? [] : [[String(cfg.label ?? "计数"), Number(count)]];
  } else {
    const cols: Record<string, string>[] = Array.isArray(cfg.columns) ? cfg.columns : [];
    headers = cols.map(col => col.label ?? "");
    const specs: Record<string, string>[] = Array.isArray(cfg.rows_map) ? cfg.rows_map : [];
    rows = block.data && cols.length ? specs.map(spec => cols.map(col => {
      const bucket = data[spec.name] as { doc_count?: number } | undefined;
      return fmt(col.key === "count" ? bucket?.doc_count ?? 0 : spec[col.key], col.format);
    })) : [];
  }
  const cells = (row: (string | number)[]) => row.map((cell, i) =>
    <td key={i}>{typeof cell === "number" ? fmt(cell, "int") : cell}</td>);
  return <>
    {cfg.title && <div className="block-subtitle">{String(cfg.title)}</div>}
    {rows.length ? <div className="block-scroll"><table className="block-table supplemental">
      <thead><tr>{headers.map((h,i) => <th key={i}>{h}</th>)}</tr></thead>
      <tbody>{rows.map((row, i) => <tr key={i}>{cells(row)}</tr>)}
        {footer && <tr className="table-summary">{cells(footer)}</tr>}
      </tbody>
    </table></div> : <p className="muted">{String(cfg.empty_text || "暂无数据，核对指标与取数范围。")}</p>}
    {cfg.note && <small>{String(cfg.note)}</small>}
  </>;
}

function AuthoredNote({ block, slot }: { block: Block; slot: "lead" | "note" | "tail" }) {
  const source = block.config[slot];
  if (typeof source !== "string" || !source) return null;
  const prose = prosePreview(block, slot, source);
  if (block.type === "table" && slot === "note" && tableNoteIsRepeated(block))
    return <ReferenceNotes issues={prose?.issues ?? []} />;
  return <div className="table-notes" role="note">
    {slot === "note" && "注："}{previewCopy(prose) ?? pendingProse(source)}
    <ReferenceNotes issues={prose?.issues ?? []} />
  </div>;
}

export default memo(function BlockRenderer(props: BlockRendererProps) {
  const { block, theme, loading, columnNotes } = props;
  if (block.config.delivery_mode === "hidden") return <div className="ledger-only-notice">
    <strong>暂不输出</strong><div className="muted">{String(block.config.title || "此内容")}保留在方案中</div>
  </div>;
  const inner = block.type === "row"
    ? <BlockRowLayout {...props} />
    : renderBlock(block, theme, loading, columnNotes);
  if (inner === null) {
    return <div className="muted" style={{ fontSize: 12 }}>此内容暂不支持画布预览，原配置已保留。</div>;
  }
  if (!METRIC_OPTIONAL_TYPES.has(block.type) && !String(block.metric ?? "").trim()) {
    return (
      <div className="block-empty-metric">
        <span>这个块还没有绑定指标。</span>
        <span className="block-empty-metric-hint">选中这个块，在右侧「属性」里选一个指标。</span>
      </div>
    );
  }
  const authoredNotes = !block.config.ledger_only && (block.type === "table" || block.type === "chart");
  const content = authoredNotes ? <>
    <AuthoredNote block={block} slot="lead" />
    {inner}
    <AuthoredNote block={block} slot="note" />
    <AuthoredNote block={block} slot="tail" />
  </> : inner;
  if (block.sample !== true) return content;
  return (
    <div className="block-sample">
      <div className="block-sample-badge">示例</div>
      {content}
    </div>
  );
});

function renderBlock(block: Block, theme?: Theme, loading?: boolean, columnNotes?: Record<string, string>) {
  switch (block.type) {
    case "scope":
      return <ScopeBlock block={block} />;
    case "matrix":
    case "filters":
    case "count":
      return <SupplementalTable block={block} />;
    case "enum":
      return <div className="template-text">{String(block.data?._enumText || block.config.empty_text || "暂无数据。")}</div>;
    case "fields":
      return <FieldsBlock block={block} />;
    case "kpi":
      return <KpiCard block={block} />;
    case "table": {
      const coverage = aggregateCoverage(block.data) || ((block.data?.calendarSeries || block.data?.rankSeries || block.data?.pivotSeries || block.data?.scopeSeries) ? String(block.data.scope || "") : "");
      const table = <>{coverage && <p className="trial-result-note">{coverage}</p>}
        <TableBlock block={block} columnNotes={columnNotes} /></>;
      return block.config.ledger_only ? <LedgerOnlyTable block={block}>{table}</LedgerOnlyTable> : table;
    }
    case "chart":
      return block.config.delivery_mode === "ledger"
        ? <LedgerOnlyTable block={block}>{null}</LedgerOnlyTable>
        : <ChartBlock block={block} theme={theme} loading={loading} />;
    case "catalog":
      return <CatalogBlock block={block} />;
    case "ranked":
      return <RankedBlock block={block} />;
    case "summary":
    case "template":
    case "text":
      return <TextBlock block={block} />;
    case "pairs": {
      const table = <PairsBlock block={block} />;
      return block.config.ledger_only ? <LedgerOnlyTable block={block}>{table}</LedgerOnlyTable> : table;
    }
    case "pairs_long": {
      const table = <PairsLongBlock block={block}/>;
      return block.config.ledger_only ? <LedgerOnlyTable block={block}>{table}</LedgerOnlyTable> : table;
    }
    case "stats":
      return <StatsBlock block={block} />;
    case "evidence_paragraphs":
      return <EvidenceParagraphBlock block={block} />;
    case "findings":
      return <FindingsBlock block={block} />;
    default:
      return null;
  }
}
