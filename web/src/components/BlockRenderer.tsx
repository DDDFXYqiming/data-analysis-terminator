import ReactEChartsCore from "echarts-for-react/lib/core";
import * as echarts from "echarts/core";
import { BarChart, LineChart, PieChart } from "echarts/charts";
import { GridComponent, TooltipComponent } from "echarts/components";
import { SVGRenderer } from "echarts/renderers";
import { chartCell, chartNumber, chartRows, chartRowsKey } from "../chartData";
import { tableData } from "../tableData";
import type { Block } from "../types";

echarts.use([
  BarChart,
  LineChart,
  PieChart,
  GridComponent,
  TooltipComponent,
  SVGRenderer,
]);
import { palette, alpha } from "../palette";
import { HintIcon } from "./HintIcon";

const SERIES = [
  palette.primaryDeep,
  palette.primary,
  palette.inkTertiary,
  "#B4B8C1",
  "#D8DAE0",
];

/** profile 的主题。后端 preview 接口返回 render.theme。 */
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
  inkTertiary: palette.inkTertiary,
  /*
   * 主色用 `primaryDeep`：这里的用途是柱状/折线的**填充**，会挨着白色背景。
   * 更深的那支对比度更稳；`primary` 留给大面积背景与渐变（见 palette 注释）。
   */
  primary: palette.primaryDeep,
  primarySoft: alpha(palette.primary, 0.14),
  warn: palette.warn,
  teal: palette.teal,
};

function fmt(value: unknown, format?: string): string {
  if (value === null || value === undefined || value === "") return "—";
  const num = Number(value);
  switch (format) {
    case "int":
      return Number.isNaN(num) ? String(value) : Math.round(num).toLocaleString("en-US");
    case "float":
      return Number.isNaN(num) ? String(value) : num.toFixed(2);
    case "percent":
      return Number.isNaN(num) ? String(value) : `${num.toFixed(2)}%`;
    case "percent1":
      return Number.isNaN(num) ? String(value) : `${num.toFixed(1)}%`;
    case "hours":
      return Number.isNaN(num) ? String(value) : num.toFixed(1);
  }
  // 没声明 format 时：数值去掉浮点噪声（6.420000000000001 → 6.42），大整数加千分位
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

/**
 * pairs 类 block 的列键形如 by_value_及时 / by_value_超时：
 * 真实数据里是 by_value 数组 [{"key":"及时","count":123}, ...]，
 * 要按标签取出对应计数。
 */
function pickPair(row: any, key: string): unknown {
  // 形态一：行里直接带扁平键 by_value_及时=123
  if (row && typeof row === "object" && key in row) return row[key];
  // 形态二：行里是 by_value: [{key:"及时", count:123}, ...]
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

/**
 * 阈值列的取值：配置里 key 可能指向嵌套对象（如 score → {avg: 4.12}），
 * 这时要取出可比较的数字，否则 Number({...}) 得到 NaN，判断永远落空。
 */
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

// ---------- fields（KPI 数字组） ----------
function FieldsBlock({ block }: { block: Block }) {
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
        // 环比是百分数：数据是 17.25，展示成 +17.25%
        let display: string;
        if (isAccent && raw !== null && raw !== undefined && raw !== "") {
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

// ---------- table ----------
function TableBlock({ block }: { block: Block }) {
  const cfg = block.config as any;
  const table = tableData(block);
  const { columns } = table;
  if (table.invalidFilter) return <div role="alert">表格筛选条件无效，请检查 row_filter 的列名、运算符和取值。</div>;
  const rows = columns.length ? table.rows.slice(0, Number(cfg.limit ?? 200)) : [];
  return (
    <>
      {cfg.title && (
        <div className="block-subtitle">
          {cfg.title}
        </div>
      )}
      <div className="block-scroll">
      <table className="block-table">
        <thead>
          <tr>
            {columns.map((c, i) => (
              <th key={i}>{String(c.label ?? c.key)}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {!rows.length && (
            <tr><td colSpan={columns.length || 1}>{cfg.empty_text ?? "暂无数据。"}</td></tr>
          )}
          {rows.map((row, ri) => (
            <tr key={ri}>
              {columns.map((c, ci) => {
                const raw = chartCell(row, c.key) ?? (c.key.startsWith("by_value_") ? pickPair(row, c.key) : undefined);
                if (c.threshold !== undefined && c.threshold !== null) {
                  const n = thresholdValue(raw);
                  const bad = !Number.isNaN(n) && n < Number(c.threshold);
                  return (
                    <td key={ci}>
                      <span className={bad ? "th-bad" : "th-ok"}>
                        {bad
                          ? String(c.threshold_text ?? "异常")
                          : String(c.threshold_ok_text ?? "正常")}
                      </span>
                    </td>
                  );
                }
                return <td key={ci}>{fmt(raw, typeof c.format === "string" ? c.format : undefined)}</td>;
              })}
            </tr>
          ))}
        </tbody>
      </table>
      </div>
    </>
  );
}

// ---------- chart ----------
function ChartBlock({
  block,
  theme,
  loading,
}: {
  block: Block;
  theme?: Theme;
  loading?: boolean;
}) {
  const cfg = block.config as any;
  const data = (block.data ?? {}) as any;
  const blockColor = typeof cfg.color === "string" ? cfg.color.trim() : "";
  const primary = blockColor || theme?.primary_color || SERIES[0];
  const series = [primary, ...SERIES.slice(1)];
  /** 主色的半透明版本，给面积图填充用。默认那条是靛紫的 14%。 */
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
  const numerator = cfg.chart_options?.numerator;
  const seriesTotals: Map<string, number>[] = valueKeys.map(() => new Map<string, number>());
  const labelOrder: string[] = [];
  const entries: [string, number][] = [];
  if (legacy) {
    for (const row of shown) {
      entries.push([String(pick(row, labelKey) ?? ""), Number(pick(row, valueKey) ?? 0)]);
    }
  } else {
    for (const row of shown) {
      const label = chartCell(row, labelKey);
      if ((typeof label !== "string" && typeof label !== "number") || !String(label).trim()) continue;
      const name = String(label);
      /* 先算出这一行每条序列的值；任何一条算不出来就整行跳过，
         否则同一个标签在不同序列里会有不同的行数，图就错位了。 */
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
      /* 全部序列都没值，这一行没有任何可画的，跳过。 */
      if (cells.every((v) => v === null)) continue;
      if (!labelOrder.includes(name)) labelOrder.push(name);
      cells.forEach((value, i) => {
        if (value === null) return;  // 缺值不参与累加，但标签已经记下了
        const totals = seriesTotals[i];
        totals.set(name, (totals.get(name) ?? 0) + value);
      });
    }
  }
  let labels: string[];
  if (legacy) {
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
  /* 缺值的标签留 null：ECharts 会留空位，横轴不会塌。 */
  const seriesValues = seriesTotals.map((totals) => labels.map((label) => totals.has(label) ? totals.get(label)! : null));
  const values = seriesValues[0];
  const dualAxis = (() => {
    if (valueKeys.length < 2) return false;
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
  /* 饼图只画一条序列：饼的每一块是一个标签，不是一条序列。
     配了多条时取第一条，和「饼图只有一维占比」的语义一致。 */
  const points: [string, number][] = labels.map((label, i) => [label, values[i] ?? 0]);

  const isLine = chartType === "line" || chartType === "line_anomaly" || chartType === "area";
  const isPie = chartType === "pie";
  const pct = valueKey === "share_pct" || Boolean(numerator) || ["1", "true", "yes"].includes(String(cfg.chart_options?.pct).toLowerCase());
  const unit = cfg.chart_options?.unit || cfg.unit || (pct ? "%" : "");
  const axisLabel = (!isLine && (cfg.chart_options?.xlabel || cfg.xlabel)) || cfg.chart_options?.ylabel || cfg.ylabel || cfg.chart_options?.unit || cfg.unit || (pct ? "占比(%)" : "");
  const rawShare = (isPie || chartType === "bar") && valueKey === "share_pct" && !numerator;
  const formatValue = (value: unknown) => (rawShare ? Number(value).toFixed(2) : Number(value).toLocaleString("en-US")) + unit;
  const pieData: { name: string; value: number; itemStyle?: { color: string } }[] = isPie
    ? points.map(([name, value]) => ({ name, value })) : [];
  /* 饼图只认有值的块：null 代表「这一项没有数据」，不该当成 0 参与占比。 */
  const pieValues = values.filter((v): v is number => v !== null);
  if (isPie && rawShare && unit === "%" && pieValues.length && pieValues.every((v) => v >= 0)) {
    const gap = 100 - pieValues.reduce((sum, v) => sum + v, 0);
    if (gap > Math.max(0.01, values.length * 0.005) + 1e-9) {
      let name = "其余";
      for (let i = 1; labels.includes(name); i++) name = i === 1 ? "其余（未展示）" : `其余（未展示 ${i}）`;
      pieData.push({ name, value: Number(gap.toFixed(2)), itemStyle: { color: "#b4b8c1" } });
    }
  }

  const option = isPie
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
        grid: { left: 56, right: dualAxis ? 64 : 24, top: valueKeys.length > 1 ? 52 : 28, bottom: 28 },
        tooltip: {
          trigger: "axis",
          textStyle: { fontSize: 12, fontFamily: "Inter" },
          backgroundColor: palette.inkDeep,
          borderWidth: 0,
          valueFormatter: formatValue,
        },
        xAxis: {
          type: "category",
          data: labels,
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
              // 柱状/面积必须从 0 起，否则柱长不表示绝对量，读图会误导。
              // 折线可以缩放区间——它表达的是趋势形状，不是面积。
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
          name: valueKeys.length > 1 ? valueKeys[i] : undefined,
          type: isLine ? "line" : "bar",
          data,
          smooth: false,
          symbol: "circle",
          symbolSize: 5,
          /* 双轴时第 2 条序列挂右轴（yAxisIndex 1），其余仍在左轴。 */
          yAxisIndex: dualAxis && i === 1 ? 1 : 0,
          itemStyle: { color: series[i % series.length], borderRadius: isLine ? 0 : [3, 3, 0, 0] },
          lineStyle: { width: 2, color: series[i % series.length] },
          areaStyle: chartType === "area" ? { color: primarySoft } : undefined,
          /*
           * 柱宽/间距一律不写死：真实报告（html_report.py 的 Bar()）
           * 没设 barMaxWidth 也没设 category_gap，全部交给 ECharts 默认。
           * 前端硬编码任何值都会让预览与产出报告长得不一样。
           */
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

  return (
    <>
      {cfg.title && (
        <div className="block-subtitle">
          {cfg.title}
        </div>
      )}
      {labels.length === 0 ? (
        <div className="muted" style={{ fontSize: 12, padding: "24px 0" }}>
          {/* 取数要十几秒，期间和「真的没数据」看起来一样，必须区分开 */}
          {loading ? (
            <>
              取数中…
              <HintIcon text="这个指标要跑一次真实模块，可能需要十几秒。" />
            </>
          ) : shown.length ? (
            `请检查 ${rowsKey} 的标签和数值字段：没有可绘制的数据。`
          ) : (
            `数据行 ${rowsKey} 暂无数据`
          )}
        </div>
      ) : (
        <>
          {valueKeys.length > 1 && (
            <div className="chart-legend">
              {valueKeys.map((key, i) => (
                <span className="chart-legend-item" key={key}>
                  <span className="chart-legend-dot" style={{ background: series[i % series.length] }} />
                  {key}
                </span>
              ))}
            </div>
          )}
          <div className="chart-frame">
            <ReactEChartsCore
              echarts={echarts}
              option={option}
              notMerge
              style={{ height: "100%", width: "100%" }}
              opts={{ renderer: "svg" }}
            />
          </div>
        </>
      )}
    </>
  );
}

// ---------- catalog ----------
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
            {it.note && (
              <div className="cat-desc">
                {it.note}
              </div>
            )}
          </div>
        </div>
      ))}
    </div>
  );
}

// ---------- ranked ----------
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

// ---------- summary / template / text ----------
function TextBlock({ block }: { block: Block }) {
  const cfg = block.config as any;
  const data = (block.data ?? {}) as any;
  if (block.type === "summary") {
    // 后端把「为什么没内容」放在 `_error` 里（例如 preview 跳过需要调用大模型的
    // 指标）。只读 `text` 就会掉进 `empty_text`，于是用户看到的是 profile 里那句
    // 「摘要为空（mock 未命中）」—— 明明不是 mock 的问题，却把矛头指向 mock。
    const err = typeof data._error === "string" ? data._error : "";
    if (!data.text && err) {
      // 用内联样式而不是新类名：`index.css` 此刻有别人未提交的改动，
      // 往同一个文件里追加规则会让两边的 diff 混在一起。
      return (
        <div className="template-text" style={{ color: "#868a97" }}>
          {err}
        </div>
      );
    }
    const text = data.text || cfg.empty_text || "";
    return <div className="template-text">{text}</div>;
  }
  let text = String(cfg.text ?? "");
  text = text.replace(/\{([A-Za-z_][A-Za-z0-9_.]*)\}/g, (_m, key) => {
    const v = pick(data, key);
    return v === undefined || v === null || v === "" ? _m : String(v);
  });
  return <div className="template-text">{text}</div>;
}

// ---------- pairs / pairs_long ----------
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
                  // 阈值列：低于 threshold 显示 threshold_text，否则 threshold_ok_text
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

// ---------- stats（统计量组） ----------
function StatsBlock({ block }: { block: Block }) {
  const cfg = block.config as any;
  const data = (block.data ?? {}) as any;
  const items: any[] =
    cfg.items ??
    ["min", "max", "avg", "sum"].map((k) => ({ key: k, label: k }));
  return (
    <>
      {cfg.title && (
        <div className="block-subtitle">
          {cfg.title}
        </div>
      )}
      <div className="kpi-row">
        {items.map((it: any, i: number) => {
          const raw = data[it.key];
          return (
            <div className="kpi-cell" key={i}>
              <div className="kpi-value">{fmt(raw, it.format ?? "float")}</div>
              <div className="kpi-label">{it.label ?? it.key}</div>
            </div>
          );
        })}
      </div>
    </>
  );
}

// ---------- findings ----------
function FindingsBlock({ block }: { block: Block }) {
  const cfg = block.config as any;
  const items: any[] = cfg.items ?? [];
  return (
    <div className="findings-box">
      {cfg.title && (
        <div style={{ fontWeight: 600, marginBottom: 6 }}>{cfg.title}</div>
      )}
      {items.map((it, i) => (
        <div key={i}>
          {String(it.text ?? "").replace(/\{([^}]+)\}/g, (_m, k) => `{${k}}`)}
        </div>
      ))}
    </div>
  );
}

/* #22：这些块类型不靠 metric 取数（文字块用正文、条目块用 items），别误报「没选指标」 */
const METRIC_OPTIONAL_TYPES = new Set(["text", "catalog"]);

export default function BlockRenderer({
  block,
  theme,
  loading,
}: {
  block: Block;
  theme?: Theme;
  loading?: boolean;
  /* #87：取真实数据已收进 ⋮ 菜单，此处保留 prop 以兼容调用方 */
  onRefresh?: () => void;
}) {
  // #22：指标空着时别让块默默空着 —— 直接在块里说清楚要去右边选指标
  if (!METRIC_OPTIONAL_TYPES.has(block.type) && !String(block.metric ?? "").trim()) {
    return (
      <div className="block-empty-metric">
        <span>这个块还没有绑定指标。</span>
        <span className="block-empty-metric-hint">选中这个块，在右侧「属性」里选一个指标。</span>
      </div>
    );
  }
  const inner = renderBlock(block, theme, loading);
  if (block.sample !== true) return inner;
  return (
    <div className="block-sample">
      {/* #87：示例胶囊只留状态，「取真实数据」收进 ⋮ 菜单 */}
      <div className="block-sample-badge">示例</div>
      {inner}
    </div>
  );
}

function renderBlock(block: Block, theme?: Theme, loading?: boolean) {
  switch (block.type) {
    case "fields":
      return <FieldsBlock block={block} />;
    case "table":
      return <TableBlock block={block} />;
    case "chart":
      return <ChartBlock block={block} theme={theme} loading={loading} />;
    case "catalog":
      return <CatalogBlock block={block} />;
    case "ranked":
      return <RankedBlock block={block} />;
    case "summary":
    case "template":
    case "text":
      return <TextBlock block={block} />;
    case "pairs":
    case "pairs_long":
      return <PairsBlock block={block} />;
    case "stats":
      return <StatsBlock block={block} />;
    case "findings":
      return <FindingsBlock block={block} />;
    default:
      return (
        <div className="muted" style={{ fontSize: 12 }}>
          [{block.type}] 暂未实现的可视化
        </div>
      );
  }
}
