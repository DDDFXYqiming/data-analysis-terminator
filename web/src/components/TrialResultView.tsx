import React, { useMemo, useState } from "react";
import { Segmented, Table } from "antd";
import { aggregateCoverage } from "../aggregateCoverage";

type Row = Record<string, unknown>;

function isPlainObject(v: unknown): v is Record<string, unknown> {
  return typeof v === "object" && v !== null && !Array.isArray(v);
}

function detectTable(data: unknown): {
  rows: Row[];
  columns: string[];
  other: [string, unknown][];
} | null {
  if (!isPlainObject(data)) {
    if (Array.isArray(data) && data.length > 0 && isPlainObject(data[0])) {
      const rows = data.filter(isPlainObject);
      if (rows.length === 0) return null;
      return { rows, columns: Object.keys(rows[0]), other: [] };
    }
    return null;
  }

  if (data.status === "empty" && Array.isArray(data.rows) && !data.rows.length &&
      Array.isArray(data.columns) && data.columns.every(c => typeof c === "string")) {
    return { rows: [], columns: data.columns, other: [] };
  }
  if (Array.isArray(data.items) && Array.isArray(data.measures) && data.engine) {
    const fields = [...(Array.isArray(data.dimensions) ? data.dimensions : []), ...data.measures];
    const columns = fields.filter(isPlainObject).map(f => String(f.key));
    return { rows: data.items.filter(isPlainObject), columns, other: [] };
  }
  let best: Row[] | null = null;
  let bestKey = "";
  for (const [k, v] of Object.entries(data)) {
    if (!Array.isArray(v) || v.length === 0) continue;
    const objs = v.filter(isPlainObject);
    if (objs.length !== v.length) continue;
    if (Object.keys(objs[0]).length < 2) continue;
    if (!best || objs.length > best.length) {
      best = objs;
      bestKey = k;
    }
  }
  if (!best) return null;

  const cols: string[] = [];
  for (const r of best) {
    for (const k of Object.keys(r)) if (!cols.includes(k)) cols.push(k);
  }
  const expanded: string[] = [];
  for (const c of cols) {
    const sample = best.find((r) => r[c] !== undefined)?.[c];
    if (isPlainObject(sample)) {
      for (const sub of Object.keys(sample)) expanded.push(`${c}.${sub}`);
    } else {
      expanded.push(c);
    }
  }

  const other = Object.entries(data).filter(([k]) => k !== bestKey);
  return { rows: best, columns: expanded, other };
}

function cellValue(row: Row, col: string): unknown {
  const [head, ...rest] = col.split(".");
  let v: unknown = row[head];
  for (const seg of rest) {
    v = isPlainObject(v) ? v[seg] : undefined;
  }
  return v;
}

function renderValue(v: unknown): React.ReactNode {
  if (v === null) return <span className="trv-null">null</span>;
  if (v === undefined) return <span className="trv-null">—</span>;
  if (typeof v === "number") {
    return Number.isInteger(v) ? String(v) : String(Number(v.toFixed(4)));
  }
  if (typeof v === "boolean") return v ? "是" : "否";
  if (typeof v === "string") return v;
  if (Array.isArray(v) && v.length && v.every(item => isPlainObject(item) &&
      typeof item.doc_count === "number" && ["string", "number"].includes(typeof item.key) &&
      Object.keys(item).length === 2)) {
    return v.map(item => `${item.key}（${item.doc_count}）`).join("、");
  }
  return JSON.stringify(v);
}

function otherSummary(other: [string, unknown][]): [string, React.ReactNode][] {
  return other
    .filter(([, v]) => !Array.isArray(v) || v.length === 0)
    .map(([k, v]) => [
      k,
      isPlainObject(v) ? (
        <code>{JSON.stringify(v)}</code>
      ) : Array.isArray(v) ? (
        `[] 空数组`
      ) : (
        renderValue(v)
      ),
    ]);
}

function detectNarrative(data: unknown): { text: string; extras: [string, unknown][] } | null {
  if (!isPlainObject(data)) return null;
  const textKeys = ["text", "summary", "content", "message"];
  for (const k of textKeys) {
    const v = data[k];
    if (typeof v === "string" && v.trim().length > 20) {
      return {
        text: v,
        extras: Object.entries(data).filter(([kk]) => kk !== k),
      };
    }
  }
  return null;
}

export function TrialResultView({ data }: { data: unknown }) {
  const [view, setView] = useState<"table" | "json">("table");
  const narrative = useMemo(() => detectNarrative(data), [data]);
  const detected = useMemo(() => (narrative ? null : detectTable(data)), [data, narrative]);
  const extras = useMemo(
    () => (isPlainObject(data) ? otherSummary(Object.entries(data)) : []),
    [data]
  );

  if (narrative) {
    return (
      <div className="trial-result">
        <div className="trial-result-extras">
          {narrative.extras.map(([k, v]) => (
            <span className="trv-extra" key={k}>
              <span className="trv-extra-k">{k}</span>
              <span className="trv-extra-v">{renderValue(v)}</span>
            </span>
          ))}
        </div>
        <div className="trial-narrative">{narrative.text}</div>
      </div>
    );
  }

  if (!detected) {
    return (
      <div className="trial-result">
        <div className="trial-result-note">这个返回值的形状认不出来，下面是原始数据</div>
        <pre className="preview-json">{JSON.stringify(data, null, 2)}</pre>
      </div>
    );
  }

  const analysis = isPlainObject(data) && Array.isArray(data.measures) && data.engine ? data : null;
  const coverage = aggregateCoverage(analysis);
  const pivotLabels = isPlainObject(data) && data.pivotSeries && isPlainObject(data.pivotLabels)
    ? data.pivotLabels[Array.isArray(data.rows) && data.rows.length ? "rows" : "transposed"] : null;
  const labelSource = analysis?.labels ?? pivotLabels ?? (isPlainObject(data) && (data.calendarSeries || data.rankSeries || data.scopeSeries) ? data.labels : null);
  const labels = isPlainObject(labelSource) ? labelSource : {};
  const units = isPlainObject(analysis?.units) ? analysis.units : {};
  const methods = new Map((Array.isArray(analysis?.measures) ? analysis.measures : []).map(m => [m.key, String(m.op)] as const));
  const columns = detected.columns.map((c) => ({
    title: String(labels[c] || c) + (units[c] ? `（${units[c]}）` : ""),
    dataIndex: c,
    key: c,
    ellipsis: true,
    render: (_: unknown, row: Row) => {
      const op = methods.get(c) || "";
      if (analysis && row[c] === null) {
        if (op.endsWith("_pct")) return "无基数";
        if (op.endsWith("_samp")) return "有效数不足 2";
        if (op === "weighted_avg") return "有效权重和为零";
        if (op) return "无有效值";
      }
      return renderValue(cellValue(row, c));
    },
  }));

  return (
    <div className="trial-result">
      <div className="trial-result-bar">
        <span className="trial-result-count">
          {detected.rows.length} 行 · {detected.columns.length} 列
          <span className="trial-result-hint">{analysis
            ? ` · ${analysis.engine === "duckdb" ? "本地数据 v" + analysis.version : "Elasticsearch"} · 匹配 ${analysis.total} 行${analysis.complete ? "" : " · 仅显示部分分组"}`
            : " · 列名为后端原始字段"}</span>
        </span>
        <Segmented
          size="small"
          value={view}
          onChange={(v) => setView(v as "table" | "json")}
          options={[
            { label: "表格", value: "table" },
            { label: "原始 JSON", value: "json" },
          ]}
        />
      </div>

      {coverage&&<p className="trial-result-note" role="status">{coverage}</p>}
      {isPlainObject(data) && Array.isArray(data.branchRows) && data.branchRows.length>0 &&
        <details open><summary>规则命中数</summary><ul>
          {data.branchRows.filter(isPlainObject).map((row,i)=>
            <li key={i}>{String(row.branch)}（{String(row.expression)}）：{String(row.records)} 行</li>)}
        </ul></details>}
      {!analysis && extras.length > 0 && (
        <div className="trial-result-extras">
          {extras.map(([k, v]) => (
            <span className="trv-extra" key={k}>
              <span className="trv-extra-k">{k}</span>
              <span className="trv-extra-v">{v}</span>
            </span>
          ))}
        </div>
      )}

      {view === "table" ? (
        <Table
          size="small"
          rowKey={(_, i) => String(i)}
          columns={columns}
          dataSource={detected.rows}
          pagination={
            detected.rows.length > 15
              ? { pageSize: 15, size: "small", showSizeChanger: false }
              : false
          }
          scroll={{ x: "max-content", y: 380 }}
        />
      ) : (
        <pre className="preview-json">{JSON.stringify(data, null, 2)}</pre>
      )}
    </div>
  );
}
