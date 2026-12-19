import { useEffect, useRef, useState } from "react";
import { Button, Select } from "antd";
import { humanError, previewHistoryList, type HistoryListPreview } from "../api";

const columns = [
  ["phrase", "正文匹配短语", ["匹配短语", "短语"]],
  ["province", "同省范围", ["省份", "区域", "省区"]],
  ["theme", "本期主题精确值", ["当前主题", "主题映射", "主题"]],
  ["object", "本期对象精确值", ["当前对象", "对象映射"]],
  ["category", "历史分类", ["历史分类", "分类"]],
  ["resolved", "历史状态", ["历史状态", "上期是否已解决", "上期状态"]],
  ["year", "历史年份／期间", ["年份", "历史期间"]],
  ["problem", "历史问题描述", ["问题内容", "问题描述"]],
] as const;

type Row = Partial<Record<typeof columns[number][0], string>>;
export type HistorySource = { rows: Row[] };

function guess(headers: string[]): Row {
  return Object.fromEntries(columns.flatMap(([key, , options]) => {
    const match = options.find(option => headers.includes(option));
    return match ? [[key, match]] : [];
  }));
}

export function HistoryListFields({ source, legacy, disabled, onChange }: {
  source: HistorySource | null | undefined; legacy: boolean; disabled: boolean;
  onChange: (source: HistorySource | null) => void;
}) {
  const [file, setFile] = useState<File>();
  const [table, setTable] = useState<HistoryListPreview>();
  const [mapping, setMapping] = useState<Row>({});
  const [error, setError] = useState("");
  const [pending, setPending] = useState(false);
  const active = useRef<AbortController>(null);
  useEffect(() => () => active.current?.abort(), []);

  async function read(selected: File, sheet = "") {
    active.current?.abort();
    const controller = new AbortController();
    active.current = controller;
    setPending(true);
    setError("");
    try {
      const value = await previewHistoryList(selected, sheet, controller.signal);
      if (controller.signal.aborted) return;
      setTable(value);
      setMapping(guess(value.headers));
    } catch (error) {
      if (!controller.signal.aborted) {
        setTable(undefined);
        setError(humanError(error));
      }
    } finally {
      if (!controller.signal.aborted) setPending(false);
    }
  }

  const rows: Row[] = (table?.rows ?? []).map(cells => Object.fromEntries(
    columns.flatMap(([key]) => {
      const column = mapping[key];
      if (!column) return [];
      const value = cells[table!.headers.indexOf(column)];
      return value ? [[key, value]] : [];
    })));
  const invalid = rows.findIndex(row => !row.phrase || !row.province?.split(/[、，,；;]/u).some(part => part.trim()));
  const formulaLike = rows.findIndex(row => Object.values(row).some(value => value.startsWith("=")));
  const mapped = !!mapping.phrase && !!mapping.province && invalid < 0 && formulaLike < 0 && !table?.issue;

  return <fieldset className="measure-options">
    <legend>历史问题清单</legend>
    <p role="status">
      {source ? (source.rows.length ? `草稿已接入 ${source.rows.length} 条历史事项` : "草稿已接入空清单")
        : source === undefined && legacy ? "沿用旧方案清单；可改为从文件接入" : "未接入历史清单"}
    </p>
    <p className="metric-note">只比较历史清单对应省区内的所选账期。主题和正文可分别命中，同一记录不会因两个渠道命中而加两次。零命中不等于已解决。</p>
    <label>选择历史清单（.xlsx 或 UTF-8 CSV）
      <input type="file" aria-label="选择历史清单" accept=".xlsx,.csv" disabled={disabled || pending}
        onChange={event => {
          const selected = event.currentTarget.files?.[0];
          event.currentTarget.value = "";
          if (!selected) return;
          setFile(selected);
          setTable(undefined);
          void read(selected);
        }} />
    </label>
    {error && <p role="alert" className="metric-error">{error}</p>}
    {table && <>
      {table.sheets.length > 1 && <label>工作表
        <Select aria-label="历史清单工作表" disabled={disabled || pending}
          value={table.sheet} options={table.sheets.map(name => ({ label:name, value:name }))}
          onChange={sheet => { if (file) void read(file, sheet); }} />
      </label>}
      {table.issue ? <p role="alert" className="metric-error">{table.issue}</p> : <>
        <p className="metric-note">本表 {rows.length} 条。首行应为表头；多个省区用顿号分开。先确认列，再接入草稿。</p>
        {columns.map(([key, label]) => <label key={key}>{label}{key === "phrase" || key === "province" ? "（必选）" : ""}
          <Select size="small" allowClear aria-label={label} disabled={disabled || pending}
            placeholder="选择清单中的列" value={mapping[key]}
            options={table.headers.map(name => ({ label:name, value:name }))}
            onChange={name => setMapping(previous => ({...previous, [key]:name}))} />
        </label>)}
        {mapping.phrase && mapping.province && invalid >= 0 &&
          <p role="alert" className="metric-error">第 {invalid + 1} 条数据缺短语或同省范围；请修正后重新选文件。</p>}
        {formulaLike >= 0 && <p role="alert" className="metric-error">
          第 {formulaLike + 1} 条数据有以等号开头的映射字段，请改为业务文字后重新选文件。
        </p>}
        <p className="metric-note">只有这些映射字段随指标保存；不上传其他表到方案，不保留原文件。请只选可用于本方案与成品的数据。</p>
        <Button size="small" disabled={disabled || pending || !mapped} onClick={() => {
          onChange({ rows }); setTable(undefined); setFile(undefined);
        }}>接入历史清单草稿</Button>
        <Button size="small" disabled={disabled || pending} onClick={() => {
          setTable(undefined); setFile(undefined);
        }}>放弃选表</Button>
      </>}
    </>}
    {(source || (source === undefined && legacy)) &&
      <Button size="small" disabled={disabled || pending} onClick={() => onChange(null)}>取消接入历史清单</Button>}
  </fieldset>;
}

export function HistoryListTrial({ data }: { data: Record<string, unknown> }) {
  const rows = Array.isArray(data.all_rows) ? data.all_rows as Record<string, unknown>[] : [];
  const show = (value: unknown) => value == null || value === "" ? "—" : String(value);
  if (data.source_state === "unconnected" || data.source_state === "empty") {
    return <p role="status" className="metric-result warn">{show(data.data_gap)}</p>;
  }
  return <div className="metric-result" role="status">
    {data.source_state === "legacy" ? <p>当前使用旧版对照口径。需要按同省分别核对时，请显式接入历史清单。</p> :
      <p>已接入 {show(data.total_items)} 条历史事项 · 同省命中记录 {show(data.total_matches)} 条
        · 命中事项 {show(data.active_items)} 条 · 未命中事项 {show(data.absent_items)} 条</p>}
    {data.data_gap ? <p>{show(data.data_gap)}</p> : null}
    {!!rows.length && <details open>
      <summary>历史事项对照（试跑展示前 {Math.min(12, rows.length)} / {rows.length} 条）</summary>
      <ul>{rows.slice(0, 12).map((row, i) => <li key={i}>
        {show(row.province)} · {show(row.category !== "" ? row.category : row.phrase)} · 历史状态 {show(row.history_resolved)}
        · 正文 {show(row.phrase_count)} · 主题 {show(row.theme_count)} · 依据 {show(row.count)}
        · {show(row.current_status)}
        {row.review ? <>；{show(row.review)}</> : null}
      </li>)}</ul>
    </details>}
  </div>;
}
