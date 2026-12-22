import { EvidenceParagraphFields, type EvidenceReviewContext } from "./EvidenceParagraphFields";
import { tableNoteIsRepeated } from "../tableNotes";
import { annotationLabels, chartAxes, chartMarks, markBinding, MARK_LIMIT,
  facetBinding, facetPointChoices, facetPointKey, facetPoints } from "../chartMarks";
import { isSampleTable } from "../businessRules";
import ArchiveOrderBindingEditor, { type OpenBindingEvidence } from "./ArchiveOrderBindingEditor";
import { findingItems } from "../findings";
import { METRIC_OPTIONAL_TYPES } from "./blockChoices";
import React, { useState } from "react";
import { RightPanel } from "./RightPanel";
import { DistributionConfig } from "./DistributionConfig";
import { StateGridConfig } from "./StateGridConfig";
import { BulletConfig } from "./BulletConfig";
import {
  DeleteOutlined,
  DownOutlined,
  PlayCircleOutlined,
  RiseOutlined,
  SettingOutlined,
} from "@ant-design/icons";
import { Button, Input, InputNumber, Modal, Segmented, Select, Switch } from "antd";
import { HintIcon } from "./HintIcon";
import { chartAvailability, chartShapeOf, chartShapePatch, chartShapes } from "../chartCapabilities";
import { lineSeriesField, longSeries, seriesNames } from "../longSeries";
import { kpiRowsKey, periodName } from "../kpiCard";
import { isRow, chartNumber } from "../chartData";
import { chartCell, chartFields, chartRowOptions, chartRows, chartRowsKey } from "../chartData";
import { metricOptions, fieldAliasMap, type MetricLike } from "../metricLabels";
import { tableData } from "../tableData";
import { fixedBarRange } from "../tableDataBars";
import { DetailFields } from "./TableDetails";
import { HeaderEditor } from "./TableHeaders";
import { WordPaginationEditor } from "./WordPaginationEditor";
import { CrossLedgerOutputEditor, TableDisplayEditor, TableOutputEditor, type TableOutputContext } from "./TableOutputEditor";
import { TableViewEditor } from "./TableViewEditor";
import { TableCellMarkEditor } from "./TableCellMarkEditor";
import { TableSparkEditor } from "./TableSparkEditor";
import { sparkColumn, type Sparkline } from "../tableSparklines";
import { mappingLabels, rowLabelFor, tableColumnName } from "../ledgerLabels";
import type { Block } from "../types";
import { ColumnNumberDisplay } from "./NumberDisplayFields";
import type { ColumnDisplay, DisplayPolicy } from "../numberDisplay";

export interface MetricOption extends MetricLike {
  module?: string;
}

interface Props {
  tableOutput?: TableOutputContext;
  evidenceReview?: EvidenceReviewContext;
  openBindingEvidence?: OpenBindingEvidence;
  rightTabs?: import("./RightPanel").RightPanelTab[];
  rightActiveTab?: string;
  onRightTabChange?: (key: string) => void;
  block: Block | null;
  metrics: MetricOption[];
  fieldDefs?: { name: string; alias?: string }[];
  onUpdate: (patch: Record<string, unknown>) => void;
  onDelete: () => void;
  onClose: () => void;
  onPreviewMetric: () => void;
  trialBusy: boolean;
  groupEditor?: React.ReactNode;
  theme?: { primary_color?: string };
  onPlanColor?: () => void;
  onEditMetric?: () => void;
  numberDisplay?: DisplayPolicy;
  sectionBlocks?: { label: string; sample?: boolean }[];
  onSelectBlock?: (index: number) => void;
  unsavedCount?: number;
  blockIndex?: number;
  blockTypeName?: string;
}

function Group({
  title,
  icon,
  hint,
  children,
  collapsible = false,
  defaultOpen = true,
}: {
  title: string;
  icon?: React.ReactNode;
  hint?: React.ReactNode;
  children: React.ReactNode;
  collapsible?: boolean;
  defaultOpen?: boolean;
}) {
  const [open, setOpen] = useState(defaultOpen);
  if (!collapsible) {
    return (
      <div className="ins-group">
        <div className="ins-group-title">
          {icon}
          {title}
          {hint ? <HintIcon text={hint} placement="left" /> : null}
        </div>
        {children}
      </div>
    );
  }
  return (
    <div className={"ins-group ins-group-collapsible" + (open ? " is-open" : "")}>
      <button
        type="button"
        className="ins-group-title ins-group-toggle"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
      >
        <DownOutlined className="ins-disclosure" />
        {title}
        {hint ? <HintIcon text={hint} placement="left" /> : null}
      </button>
      {open && children}
    </div>
  );
}

function Field({
  label,
  hint,
  required,
  children,
}: {
  label: string;
  hint?: React.ReactNode;
  required?: boolean;
  children: React.ReactNode;
}) {
  return (
    <div className="ins-field">
      <label>
        {label}
        {required ? (
          <span className="ins-required" aria-hidden="true" title="必填">
            *
          </span>
        ) : null}
        {hint ? <HintIcon text={hint} placement="left" /> : null}
      </label>
      <div className="ins-control">{children}</div>
    </div>
  );
}

export default function Inspector({
  tableOutput,
  evidenceReview,
  openBindingEvidence,
  block,
  metrics,
  fieldDefs,
  onUpdate: patchBlock,
  onDelete,
  onClose,
  onPreviewMetric,
  trialBusy,
  groupEditor,
  rightTabs,
  rightActiveTab,
  onRightTabChange,
  theme,
  onPlanColor,
  onEditMetric, numberDisplay,
  sectionBlocks,
  onSelectBlock,
  unsavedCount = 0,
  blockIndex,
  blockTypeName,
}: Props) {
  if (!block) {
    const list = sectionBlocks ?? [];
    return (
      <RightPanel
        tabs={rightTabs}
        activeTab={rightActiveTab}
        mutedActive
        onTabChange={onRightTabChange}
        onClose={onClose}
      >
        <div className="ins-no-block">
          <p>还没选中内容块。</p>
          {list.length > 0 && onSelectBlock ? (
            <>
              <p className="ins-no-block-hint">在画布上点一个块，或直接点下面任意一个：</p>
              <ul className="ins-no-block-list">
                {list.map((b, i) => (
                  <li key={i}>
                    <button
                      type="button"
                      className="ins-no-block-item"
                      onClick={() => onSelectBlock(i)}
                    >
                      <span className="ins-no-block-no">{i + 1}</span>
                      <span className="ins-no-block-name">{b.label}</span>
                      {b.sample === true && <span className="ins-no-block-tag">示例</span>}
                    </button>
                  </li>
                ))}
              </ul>
            </>
          ) : (
            <p className="ins-no-block-hint">在画布上点一个块，这里会显示它的属性。</p>
          )}
        </div>
      </RightPanel>
    );
  }

  const cfg = block.config as any;
  const isChart = block.type === "chart";
  const isTable = block.type === "table";
  const isKpi = block.type === "kpi";
  const isCatalog = block.type === "catalog";
  const optionalMetric = METRIC_OPTIONAL_TYPES.has(block.type);
  const shapeAvailability = isChart ? chartAvailability(block) : null;
  const aliasOfField = fieldAliasMap(fieldDefs);

  const table = isTable ? tableData(block) : null;
  const rowsKey = isKpi ? kpiRowsKey(block.data, cfg.rows) : table?.rowsKey ?? chartRowsKey(block.data, cfg.rows);
  const rowOptions = table?.rowOptions ?? (isChart || isKpi ? chartRowOptions(block.data) : []);
  const onUpdate = (patch: Record<string, unknown>) => {
    if (isTable && block.data?.pivotSeries && Array.isArray(patch.columns) && !("rows" in patch)) {
      const originals = cfg.pivot_known_columns && typeof cfg.pivot_known_columns === "object"
        ? cfg.pivot_known_columns as Record<string, unknown> : {};
      const previous = originals[rowsKey];
      const keys = new Set([...(Array.isArray(previous) ? previous : []), ...(table?.fields ?? [])]);
      patchBlock({...patch, pivot_known_columns: {...originals, [rowsKey]:patch.columns.length ? [...keys] : []} });
    } else patchBlock(patch);
  };
  const rows = isChart || isKpi ? chartRows(block.data, rowsKey) : [];
  const kpiFields = chartFields(rows, [cfg.period, cfg.value, cfg.group_field].filter(Boolean));
  const kpiScope = (row: typeof rows[number]) => !cfg.group_field ||
    periodName(chartCell(row, cfg.group_field)) === cfg.group_value;
  const distinctKpi = (field: string, scope: boolean) => [...new Set(
    rows.filter(row => !scope || kpiScope(row)).map(row => periodName(chartCell(row, field))).filter(Boolean),
  )].sort().map(value => ({ value, label: value }));
  const kpiChoices = (numeric = false) => kpiFields.filter(f => !numeric || f.numeric || f.key === cfg.value)
    .map(f => ({ value: f.key, label: f.key }));
  const labelKey = String(cfg.label ?? "key");
  const valueKey = String(cfg.value ?? "count");
  const valueKeys: string[] = (Array.isArray(cfg.value) ? cfg.value : [cfg.value])
    .map((v: unknown) => String(v ?? "").trim())
    .filter((v: string, i: number, all: string[]) => v && all.indexOf(v) === i);
  const fieldsFor = (result: typeof rows) => chartFields(result, [labelKey, valueKey]);
  const fieldOptions = fieldsFor(rows);
  const numericOptions = fieldOptions.filter((f) => f.numeric);
  const fieldNames = mappingLabels(fieldOptions.map((f) => f.key), metrics.find((m) => m.id === block.metric)?.module);
  const canSplit = isChart && ["line", "bar", "barh"].includes(chartShapeOf(block));
  const shareShape = isChart ? chartShapeOf(block) : "";
  const binding = isChart ? markBinding(block) : null;
  const axes = chartAxes(cfg.chart_axes, true);
  const notes = chartMarks(cfg.chart_annotation, binding, true);
  const labelsForMarks = binding ? annotationLabels(block, binding) : [];
  const savedOtherMarks = Boolean(cfg.chart_annotation && !notes.length && cfg.chart_annotation.points?.length);
  const setMarks = (points: typeof notes) => onUpdate({ chart_annotation: binding && points.length ? { binding, points } : null });
  const changeMarkLabels = (picked: string[]) => setMarks(picked.slice(0, MARK_LIMIT)
    .map(label => notes.find(note => note.label === label) ?? { label, note: "" }));
  const color = cfg.color || cfg.chart_options?.color;

  const heatView = shareShape === "heat";
  const setChartOptions = (change: Record<string, unknown>) => onUpdate({ chart_options: {...cfg.chart_options,...change} });
  const setMatrixAxis = (key: "row_key" | "col_key", value: string) => {
    const options = {...cfg.chart_options};
    delete options.transpose;
    onUpdate({ [key]: value, chart_options: options });
  };
  const sharesByGroup = shareShape === "stack_pct";
  const paired = shareShape === "scatter";
  const isFunnel = shareShape === "funnel";
  const isWaterfall = shareShape === "waterfall";
  const hierarchical = shareShape === "treemap" || shareShape === "sunburst";
  const cumulative = shareShape === "pareto";
  const mixed = shareShape === "combo" || cumulative;
  const distribution = shareShape === "histogram" || shareShape === "boxplot";
  const grid = shareShape === "calendar" || shareShape === "cohort";
  const bullet = shareShape === "bullet";
  const seqDefaults = isFunnel ? ["step","count","step_index"] : ["group","delta",""];
  const seqTotals = isWaterfall && isRow(block.data) ? Object.entries(block.data)
    .filter(([k,v]) => !k.startsWith("_") && chartNumber(v) !== null).map(([value]) => ({ value, label: value })) : [];
  const isDonut = shareShape === "donut";
  const percentBasis = valueKey === "share_pct" || cfg.chart_options?.donut_basis === "percent";
  const donutTotals = isDonut && isRow(block.data)
    ? Object.entries(block.data).filter(([key, val]) => !key.startsWith("_") && chartNumber(val) !== null).map(([value]) => ({ value, label: value }))
    : [];
  const lineChoice = cfg.chart_type === "line" ? lineSeriesField(cfg.chart_options?.series_field, cfg.group) : null;
  const splitField = lineChoice ? lineChoice.field : canSplit ? String(cfg.chart_options?.series_field ?? "") : "";
  const legacyLine = cfg.chart_type === "line" && typeof cfg.group === "string" && !!cfg.group.trim();
  const setSplitField = (field?: string) => {
    const options = { ...cfg.chart_options };
    delete options.sort_series;
    if (field) options.series_field = field;
    else delete options.series_field;
    onUpdate({ chart_options: options, ...(cfg.chart_type === "line" ? { group: undefined } : {}) });
  };
  const byPeriod = Boolean(splitField && cfg.chart_type === "line");
  const invalidKeys = rows.length
    ? valueKeys.filter((k) => !numericOptions.some((f) => f.key === k))
    : [];
  const invalidLabel = Boolean(rows.length && labelKey && !fieldOptions.some((f) => f.key === labelKey));

  const changeRows = (key: string) => {
    const fields = fieldsFor(chartRows(block.data, key));
    const labels = fields.map((f) => f.key);
    const numbers = fields.filter((f) => f.numeric).map((f) => f.key);
    const label = labels.includes(labelKey) ? labelKey : labels[0];
    const kept = valueKeys.filter((k) => numbers.includes(k));
    const fallback = [valueKey, "count", "doc_count", "value"].find((k) => numbers.includes(k))
      ?? numbers.find((k) => k !== label) ?? numbers[0];
    const nextValues = kept.length ? kept : (fallback ? [fallback] : []);
    const lost = valueKeys.filter((k) => !numbers.includes(k));
    if (lost.length) {
      Modal.confirm({
        title: "这些映射在新行集里不存在",
        content: (
          <div>
            <p>换到「{key}」后，下面这些配置找不到对应字段：</p>
            <ul style={{ paddingLeft: 18, margin: "6px 0" }}>
              {lost.map((k) => <li key={k}><code>{k}</code></li>)}
            </ul>
            <p>继续会把它们换成能用的字段；取消则保留原配置（画布上那条序列会暂时空着）。</p>
          </div>
        ),
        okText: "换成可用字段",
        cancelText: "保留原配置",
        onOk: () =>
          onUpdate({
            rows: key,
            ...(label && { label }),
            ...(nextValues.length && { value: nextValues.length === 1 ? nextValues[0] : nextValues }),
          }),
        onCancel: () => onUpdate({ rows: key, ...(label && { label }) }),
      });
      return;
    }
    onUpdate({
      rows: key,
      ...(label && { label }),
      ...(nextValues.length && { value: nextValues.length === 1 ? nextValues[0] : nextValues }),
    });
  };

  const columns = table?.columns ?? [];
  const fields = table?.fields ?? [];
  const available = fields.filter((key) => !columns.some((c) => c.key === key));
  const options = (keys: string[]) => keys.map((value) => ({ value, label: value }));
  const changeTableRows = (key: string) => {
    if (!table || !key.trim() || key === rowsKey) return;
    if (block.data?.pivotSeries) {
      const stored = cfg.pivot_view_columns && typeof cfg.pivot_view_columns === "object"
        ? cfg.pivot_view_columns as Record<string, unknown> : {};
      onUpdate({ rows: key, columns: Array.isArray(stored[key]) ? stored[key] : [],
        pivot_view_columns: {...stored, [rowsKey]: Array.isArray(cfg.columns) ? cfg.columns : []} });
      return;
    }
    // The existing format and column layouts remain valid for the two coverage row sets.
    const coverageViews = ["top_coverage", "label_coverage.rows"];
    const sameCoverageColumns = coverageViews.includes(key) && coverageViews.includes(rowsKey)
      && columns.every(c => ["name", "count", "share_pct"].includes(c.key));
    if (table.auto || sameCoverageColumns) {
      onUpdate({ rows: key });
      return;
    }
    Modal.confirm({
      title: "切换数据行？",
      content: "自定义列将被替换为新行集的自动列。",
      okText: "切换并替换",
      cancelText: "取消",
      onOk: () => onUpdate({ rows: key, columns: [] }),
    });
  };
  const updateColumn = (i: number, patch: Record<string, unknown>) => {
    const next: Record<string, unknown> = { ...columns[i], ...patch };
    if ("format" in patch && !patch.format) delete next.format;
    if ("number_display" in patch && !patch.number_display) delete next.number_display;
    if ("data_bar" in patch && !patch.data_bar) delete next.data_bar;
    if ("cell_mark" in patch && !patch.cell_mark) delete next.cell_mark;
    if ("merge" in patch && !patch.merge) delete next.merge;
    if ("width" in patch && !patch.width) delete next.width;
    onUpdate({ columns: columns.map((c, idx) => idx === i ? next : c) });
  };
  const updateSparkline = (i: number, rule: Sparkline | undefined) => {
    onUpdate({ columns: columns.map((c, index) => {
      if (index === i) {
        const next = { ...c };
        if (rule) {
          const { order, ...rest } = rule;
          next.sparkline = order ? { ...rest, order } : rest;
        } else delete next.sparkline;
        return next;
      }
      const old = sparkColumn(c);
      if (rule?.order === "latest_desc" && old?.order === "latest_desc") {
        const { order: _order, ...rest } = old;
        return { ...c, sparkline: rest };
      }
      return c;
    }) });
  };
  const removeColumn = (i: number) => {
    if (columns.length <= 1) return;
    Modal.confirm({
      title: "删除列？",
      content: `「${tableColumnName(columns[i], i)}」将从表格移除。`,
      okText: "删除",
      okButtonProps: { danger: true },
      cancelText: "取消",
      onOk: () => onUpdate({ columns: columns.filter((_, idx) => idx !== i) }),
    });
  };

  const updateItems = (items: any[]) => onUpdate({ items });
  const updateItem = (i: number, patch: Record<string, unknown>) => {
    const next = [...(cfg.items ?? [])];
    next[i] = { ...next[i], ...patch };
    updateItems(next);
  };

  const metricControls = <>
    {metrics.length > 0 ? (
      <Select
        size="small"
        value={block.metric || undefined}
        placeholder="选择指标"
        aria-label="指标"
        showSearch
        optionFilterProp="search"
        onChange={(v) => onUpdate({ metric: v })}
        options={metricOptions(metrics, aliasOfField)}
        optionRender={(option) => (
          <div title={String(option.data.title ?? "")}>{option.data.label}</div>
        )}
        style={{ width: "100%" }}
      />
    ) : (
      <Input
        size="small"
        value={block.metric}
        placeholder="metric id"
        aria-label="指标"
        onChange={(e) => onUpdate({ metric: e.target.value })}
      />
    )}
    {onEditMetric && block.metric && <Button size="small" onClick={onEditMetric}>编辑指标</Button>}
  </>;

  return (
    <RightPanel
      tabs={rightTabs}
      activeTab={rightActiveTab}
      onTabChange={onRightTabChange}
      onClose={onClose}
      footer={
        <>
          <Button
            size="small"
            icon={<PlayCircleOutlined />}
            onClick={onPreviewMetric}
            loading={trialBusy}
            block
          >
            试跑当前指标
          </Button>
          <Button
            type="text"
            size="small"
            danger
            aria-label="删除内容块"
            icon={<DeleteOutlined />}
            className="ins-delete-btn"
            onClick={onDelete}
          >
            删除这个块
          </Button>
        </>
      }
    >
        <div className="ins-block-info">
          {isChart ? <RiseOutlined /> : <SettingOutlined />}
          <span className="ins-block-kind">{blockTypeName || (isChart ? "图表" : isTable ? "表格" : isCatalog ? "条目" : "内容块")}</span>
          {String(cfg.title ?? "").trim() ? (
            <span className="ins-block-title" title={String(cfg.title ?? "")}>{String(cfg.title ?? "").trim()}</span>
          ) : (
            <span className="ins-block-ord" title="这一块还没起标题，用它在当前小节里的序号区分">
              第 {blockIndex ?? 1} 块
            </span>
          )}
          {unsavedCount > 0 && (
            <span className="ins-unsaved" role="status">待保存 {unsavedCount} 处</span>
          )}
        </div>
        <Group title="数据源">
          {openBindingEvidence&&<ArchiveOrderBindingEditor block={block} metricIds={new Set(metrics.map(m=>m.id))}
            open={openBindingEvidence} patch={patchBlock}/>}
          <Field label="指标" required={!optionalMetric}>
            {isTable ? <div className="ins-table-actions">{metricControls}</div> : metricControls}
            {!optionalMetric && !String(block.metric ?? "").trim() && (
              <div className="ins-required-hint">还没选指标，这个块现在是空的。</div>
            )}
          </Field>
          {block.type === "evidence_paragraphs" && <EvidenceParagraphFields block={block} update={onUpdate} review={evidenceReview} reviewMetrics={metrics.filter(m=>m.module==="auxiliary_evidence").map(m=>m.id)}/>}
          {block.type === "findings" && <>
            <Field label="合为一段">
              <Switch aria-label="合为一段" size="small" checked={cfg.paragraph === true} onChange={paragraph => onUpdate({ paragraph })} />
            </Field>
            {findingItems(block).map((item, index, items) => {
              const change = (patch: Record<string, unknown>) => onUpdate({
                items: items.map((it, i) => i === index ? { ...it, ...patch } : it),
              });
              return <Field key={index} label={`发现 ${index + 1}`}>
                <Select size="small" allowClear showSearch optionFilterProp="search" style={{width:"100%", marginBottom:6}}
                  aria-label={`发现 ${index + 1} 指标`} placeholder="沿用本块指标"
                  options={metricOptions(metrics, aliasOfField)} value={item.metric || undefined}
                  onChange={metric => change({metric})} />
                <Input.TextArea autoSize={{minRows:2,maxRows:8}} aria-label={`发现 ${index + 1} 内容`}
                  placeholder="留空引用指标文本；{total} 沿用本指标，{rank::items.0.count} 可跨指标"
                  value={item.text ?? ""} onChange={e => change({text:e.target.value || undefined})} />
                {items.length > 1 && <Button type="text" size="small"
                  onClick={() => onUpdate({items:items.filter((_, i) => i !== index)})}>移除此条</Button>}
              </Field>;
            })}
            <p className="muted">跨指标例：{"{rank::items.0.share_pct:pct}"}（请使用实际指标标识）。</p>
            <Button size="small" onClick={() => onUpdate({items:[...findingItems(block), {}]})}>添加一条发现</Button>
          </>}
          {["text", "template"].includes(block.type) && <Field label="文字内容">
            <Input.TextArea aria-label="正文文字内容" value={String(cfg.text ?? "")} autoSize={{minRows:3,maxRows:12}}
              onChange={e => onUpdate({text:e.target.value})}/>
          </Field>}
          {block.type === "scope" && <Field label="口径说明">
            <Input.TextArea aria-label="口径说明" value={String(cfg.text ?? "")} autoSize={{ minRows: 3, maxRows: 12 }}
              placeholder="填写说明，可用 {month_count}、{sample_total} 引用结果"
              onChange={e => onUpdate({ text: e.target.value })} />
          </Field>}
          {block.type === "matrix" && <>
            {([["rows","数据行","items"], ["sub_name","分组字段","by_category"],
              ["outer_label","首列名称","月份"], ["total_label","合计名称","合计"]] as const).map(([key,label,fallback]) =>
              <Field key={key} label={label}>
                <Input size="small" aria-label={label} value={String(cfg[key] ?? fallback)}
                  onChange={e => onUpdate({ [key]: e.target.value })} />
              </Field>)}
            <Field label="最多显示列数">
              <InputNumber size="small" aria-label="最多显示列数" min={0} precision={0}
                value={Number(cfg.column_limit ?? 0)} onChange={v => onUpdate({column_limit: v ?? 0})} />
              <div className="muted">0 显示全部，合计保留完整范围。</div>
            </Field>
          </>}
          {isTable && block.metric && isSampleTable(cfg) && <div className="muted">
            <Button size="small" onClick={()=>onUpdate({business_sample_id:cfg.business_sample_id
              ? "" : "sample_"+crypto.randomUUID()})}>
              {cfg.business_sample_id?"撤回子表范围登记":"登记为独立样本子表"}
            </Button>
            <p>{cfg.business_sample_id
              ?"已登记 "+String(cfg.business_sample_id).slice(-8)+"。保存方案后，在「业务规则 → 子表样本」预览；不会自动改统计。"
              :"只登记当前这张表，榜单和其他统计不变。"}</p>
          </div>}
          {(isChart || isTable) && groupEditor}
          {(isChart || isTable) && (
            <Field label="数据行">
              {rowOptions.length > 0 ? (
                <Select
                  size="small"
                  aria-label="数据行"
                  value={isTable && !rowOptions.includes(rowsKey) ? undefined : rowsKey}
                  placeholder={`当前数据里没有 ${rowsKey}，换一组`}
                  options={rowOptions.map((value) => ({
                    value, label: isChart ? rowLabelFor(value) : block.data?.pivotSeries
                      ? (value === "transposed" ? "行列互换" : "原始行列")
                      : value === "label_coverage.rows" ? "标签状态覆盖率（按状态分行）"
                      : value === "top_coverage" ? "前 N 个主题合计（非标签覆盖率）" : value, title: value,
                  }))}
                  onChange={isTable ? changeTableRows : changeRows}
                  style={{ width: "100%" }}
                />
              ) : isTable ? (
                <Input
                  key={rowsKey}
                  size="small"
                  aria-label="数据行"
                  defaultValue={rowsKey}
                  onBlur={(e) => {
                    const key = e.currentTarget.value;
                    e.currentTarget.value = rowsKey;
                    changeTableRows(key);
                  }}
                  onPressEnter={(e) => e.currentTarget.blur()}
                />
              ) : (
                <Input
                  size="small"
                  aria-label="数据行"
                  value={rowsKey}
                  onChange={(e) => onUpdate({ rows: e.target.value })}
                />
              )}
            </Field>
          )}
          {Boolean(invalidKeys.length > 0 || invalidLabel) && (
            <div className="ins-mapping-warning">
              <span aria-hidden="true">⚠</span>
              <span>
                {invalidLabel ? <>标签字段 <code>{labelKey}</code> 不在当前行集里。</> : null}
                {invalidKeys.length > 0 ? (
                  <>数值字段 {invalidKeys.map((k) => <code key={k}>{k}</code>)} 不在当前行集里，图上看不到。</>
                ) : null}
              </span>
            </div>
          )}
        </Group>

        <Group title="显示">
          <Field label="标题">
            <Input
              size="small"
              value={String(cfg.title ?? "")}
              placeholder="（可留空）"
              aria-label="标题"
              onChange={(e) => onUpdate({ title: e.target.value })}
            />
          </Field>
          {isTable && !cfg.nested && !block.data?.pivotSeries && <TableViewEditor value={cfg.table_view}
            Field={Field} fields={fields} joinView={block.data?._join_view} update={table_view=>onUpdate({table_view})}/>}
          {table && tableOutput && !cfg.nested && <TableDisplayEditor Field={Field}
            block={block} columns={table.columns} provinceMetrics={metrics.filter(m=>m.module === "subcategory_regions")} update={onUpdate}/>}
          {isTable && !cfg.nested && !block.data?.pivotSeries && !cfg.table_view?.mode && columns.length > 0 &&
            <HeaderEditor columns={columns} repeat={cfg.repeat_headers} update={onUpdate}/>}
          {isTable && !cfg.nested && !cfg.table_view?.mode && <DetailFields block={block} update={onUpdate}/>}
          <details className="ins-tech">
            <summary>配置标识</summary>
            类型 <code>{block.type}</code> {block.metric && <>指标 <code>{block.metric}</code></>}
          </details>
          {isChart && (
            <Field label="图表类型">
              <Select
                aria-label="图表类型"
                virtual={false}
                value={chartShapeOf(block)}
                options={chartShapes.map((shape) => {
                  const state = shapeAvailability?.[shape.value];
                  return {
                    value: shape.value,
                    label: state?.enabled === false ? `${shape.label}（${state.reason}）` : shape.label,
                    disabled: state?.enabled === false,
                    title: state?.reason || shape.label,
                  };
                })}
                onChange={(value) => onUpdate(chartShapePatch(value, cfg))}
                style={{ width: "100%" }}
              />
            </Field>
          )}
        </Group>

        {block.type === "pairs_long" && tableOutput && <Group title="长交叉表输出">
          <CrossLedgerOutputEditor context={tableOutput} Field={Field} block={block} update={onUpdate}/>
        </Group>}
        {table && tableOutput && !cfg.nested && <Group title="台账输出">
          <TableOutputEditor context={tableOutput} Field={Field} block={block} update={onUpdate}/>
        </Group>}

        {isChart && (
          <>
            <Group
              title="字段映射"
              collapsible
              defaultOpen={false}
              icon={<DownOutlined style={{ fontSize: 9 }} />}
              hint="这里选择指标结果中的字段，不是原始数据列。"
            >
              {heatView ? <>
                {([["row_key", "矩阵行字段"], ["col_key", "矩阵列字段"]] as const).map(([key,label]) =>
                  <Field label={label} required key={key}>
                    <Select size="small" aria-label={label} value={cfg[key] || undefined}
                      options={fieldOptions.filter(f => f.key !== cfg[key === "row_key" ? "col_key" : "row_key"])
                        .map(f=>({value:f.key,label:fieldNames.get(f.key) || f.key}))}
                      onChange={v=>setMatrixAxis(key,v)} style={{width:"100%"}}/>
                  </Field>)}
                <Field label="矩阵数值" required>
                  <Select size="small" aria-label="矩阵数值字段" value={valueKey}
                    options={numericOptions.map(f=>({value:f.key,label:fieldNames.get(f.key) || f.key}))}
                    onChange={v=>onUpdate({value:v})} style={{width:"100%"}}/>
                </Field>
                <Field label="矩阵展示">
                  <Segmented aria-label="矩阵展示" size="small" value={cfg.chart_options?.matrix_scale || "raw"}
                    options={[{value:"raw",label:"原数"},{value:"row_percent",label:"按行百分比"}]}
                    onChange={matrix_scale=>setChartOptions({matrix_scale})}/>
                </Field>
                <Field label="全期统一取前几行" hint="按全期返回值排序，所有列保留同一组行。">
                  <InputNumber aria-label="矩阵行上限" size="small" min={1} precision={0}
                    value={Number(cfg.chart_options?.matrix_top_n) || null} placeholder="不限"
                    onChange={matrix_top_n=>setChartOptions({matrix_top_n:matrix_top_n ?? undefined})}/>
                </Field>
                <Field label="Word 矩阵版式" hint="仅影响 Word；单幅或手动过密时按可读字号拆分，保留完整范围。">
                  <Select aria-label="Word 矩阵版式" size="small" value={cfg.chart_options?.word_matrix_mode ?? "legacy"}
                    options={[{value:"legacy",label:"沿用原版式"},{value:"fit",label:"优先单幅"},{value:"auto",label:"按纸面自动拆分"},{value:"manual",label:"指定分面上限"}]}
                    onChange={value=>setChartOptions({word_matrix_mode:value==="legacy" ? undefined : value})}/>
                </Field>
                {cfg.chart_options?.word_matrix_mode==="manual" &&
                  ([[ "word_matrix_rows", "每幅最多行", 16, 60],["word_matrix_cols","每幅最多列",8,24]] as const)
                    .map(([key,label,initial,max])=><Field key={key} label={label}>
                      <InputNumber size="small" aria-label={label} min={1} max={max} precision={0}
                        value={Number(cfg.chart_options?.[key]) || initial}
                        onChange={value=>setChartOptions({[key]:value ?? undefined})}/>
                    </Field>)}
                <Field label="矩阵数值单位">
                  <Input aria-label="矩阵数值单位" size="small" maxLength={12}
                    value={String(cfg.chart_options?.unit ?? cfg.unit ?? "")} onChange={e=>setChartOptions({unit:e.target.value})}/>
                </Field>
              </> : paired ? <>
                {([["scatter_x", "X 数值字段"], ["scatter_y", "Y 数值字段"], ["scatter_size", "气泡大小字段"],
                  ["scatter_group", "散点分组字段"], ["scatter_id", "样本标识字段"]] as const).map(([key, label]) => (
                  <Field label={label} key={key} required={key === "scatter_x" || key === "scatter_y"}>
                    <Select size="small" showSearch allowClear aria-label={label}
                      value={cfg[key] || undefined}
                      options={(["scatter_group", "scatter_id"].includes(key) ? fieldOptions : numericOptions)
                        .map(f => ({ value: f.key, label: fieldNames.get(f.key), title: f.key }))}
                      onChange={v => onUpdate({ [key]: v || "" })} style={{ width: "100%" }} />
                  </Field>
                ))}
                <Button size="small" disabled={!cfg.scatter_x || !cfg.scatter_y}
                  onClick={() => onUpdate({ scatter_x: cfg.scatter_y, scatter_y: cfg.scatter_x })}>交换 X/Y</Button>
                {cfg.scatter_size && <>
                  <Field label="大小单位"><Input size="small" aria-label="大小单位"
                    value={cfg.scatter_unit || ""} onChange={e => onUpdate({ scatter_unit: e.target.value })} /></Field>
                  <Field label="面积上限" hint="留空按有效样本最大原值；超过此值的点会说明截顶。">
                    <InputNumber size="small" aria-label="面积上限" min={0} value={cfg.scatter_size_cap ?? null}
                      onChange={v => onUpdate({ scatter_size_cap: v })} />
                  </Field>
                </>}
              </> : bullet ? <BulletConfig cfg={cfg} onChange={onUpdate} Field={Field}
                labels={fieldOptions.map(f=>({value:f.key,label:fieldNames.get(f.key)||f.key,title:f.key}))}
                numbers={numericOptions.map(f=>({value:f.key,label:fieldNames.get(f.key)||f.key,title:f.key}))} />
              : grid ? <StateGridConfig cfg={cfg} onChange={onUpdate} Field={Field}
                labels={fieldOptions.map(f=>({value:f.key,label:fieldNames.get(f.key)||f.key,title:f.key}))}
                numbers={numericOptions.map(f=>({value:f.key,label:fieldNames.get(f.key)||f.key,title:f.key}))} />
              : distribution ? <DistributionConfig cfg={cfg} rows={rows} onChange={onUpdate} Field={Field}
                labels={fieldOptions.map(f=>({value:f.key,label:fieldNames.get(f.key)||f.key,title:f.key}))}
                numbers={numericOptions.map(f=>({value:f.key,label:fieldNames.get(f.key)||f.key,title:f.key}))} />
              : mixed ? <>
                <Field label="共同标签字段">
                  <Select size="small" showSearch aria-label="共同标签字段" value={cfg.mixed_label || "key"}
                    options={fieldOptions.map(f=>({value:f.key,label:fieldNames.get(f.key),title:f.key}))}
                    onChange={mixed_label=>onUpdate({mixed_label})} style={{width:"100%"}} />
                </Field>
                {(cumulative?["a"]:["a","b"]).map((k,i)=><div className="ins-row ins-row-stack" key={k}>
                  <Field label={cumulative ? "贡献原值字段" : ("序列 "+(i+1)+" 字段")}>
                    <Select size="small" showSearch aria-label={cumulative ? "贡献原值字段" : ("序列 "+(i+1)+" 字段")}
                      value={cfg["mixed_"+k] || (cumulative?"count":undefined)}
                      options={numericOptions.map(f=>({value:f.key,label:fieldNames.get(f.key),title:f.key}))}
                      onChange={v=>onUpdate({["mixed_"+k]:v})} style={{width:"100%"}} />
                  </Field>
                  {!cumulative && <div className="ins-row-line">
                    <Select size="small" aria-label={"序列 "+(i+1)+" 图形"} value={cfg["mixed_"+k+"_kind"] || (i?"line":"bar")}
                      options={[{value:"bar",label:"柱"},{value:"line",label:"线"}]}
                      onChange={v=>onUpdate({["mixed_"+k+"_kind"]:v})} />
                    <Select size="small" aria-label={"序列 "+(i+1)+" 坐标轴"} value={cfg["mixed_"+k+"_axis"] || (i?"right":"left")}
                      options={[{value:"left",label:"左轴"},{value:"right",label:"右轴"}]}
                      onChange={v=>onUpdate({["mixed_"+k+"_axis"]:v})} />
                    <Select size="small" aria-label={"序列 "+(i+1)+" 数值尺度"} value={cfg["mixed_"+k+"_scale"] || "raw"}
                      options={[{value:"raw",label:"原值"},{value:"ratio",label:"比例 0.2 → 20%"},{value:"percent",label:"百分数 20 → 20%"}]}
                      onChange={v=>onUpdate({["mixed_"+k+"_scale"]:v})} />
                  </div>}
                  {(cumulative||!cfg["mixed_"+k+"_scale"]||cfg["mixed_"+k+"_scale"]==="raw")&&
                    <Field label="数值单位"><Input size="small" aria-label={"序列 "+(i+1)+" 单位"} value={cfg["mixed_"+k+"_unit"]||""}
                      onChange={e=>onUpdate({["mixed_"+k+"_unit"]:e.target.value})} /></Field>}
                </div>)}
                {cumulative ? <>
                  <Field label="已有累计字段" hint="直接采用来源累计值，不用可见行复算。">
                    <Select size="small" showSearch allowClear aria-label="已有累计字段" value={cfg.pareto_rate || undefined}
                      options={numericOptions.map(f=>({value:f.key,label:fieldNames.get(f.key),title:f.key}))}
                      onChange={v=>onUpdate({pareto_rate:v||""})} style={{width:"100%"}} />
                  </Field>
                  {cfg.pareto_rate ? <Field label="累计字段尺度">
                    <Select size="small" aria-label="累计字段尺度" value={cfg.pareto_rate_scale || "percent"}
                      options={[{value:"percent",label:"百分数 80 → 80%"},{value:"ratio",label:"比例 0.8 → 80%"}]}
                      onChange={pareto_rate_scale=>onUpdate({pareto_rate_scale})} style={{width:"100%"}} />
                  </Field> : <>
                    <Field label="已知全量字段">
                      <Select size="small" showSearch allowClear aria-label="已知全量字段" value={cfg.pareto_total || undefined}
                        options={Object.entries(block.data||{}).filter(([k,v])=>!k.startsWith("_")&&chartNumber(v)!==null)
                          .map(([v])=>({value:v,label:v}))} onChange={v=>onUpdate({pareto_total:v||""})} style={{width:"100%"}} />
                    </Field>
                    {!cfg.pareto_total && <Field label="确认包含全量分类" hint="有截断标记时不使用分项和冒充全量。">
                      <Switch size="small" aria-label="确认包含全量分类" checked={cfg.pareto_complete===true}
                        onChange={pareto_complete=>onUpdate({pareto_complete})} />
                    </Field>}
                  </>}
                  <Field label="覆盖目标 (%)">
                    <InputNumber size="small" aria-label="覆盖目标" min={1} max={100}
                      value={cfg.pareto_threshold ?? 80} onChange={v=>onUpdate({pareto_threshold:v})} />
                  </Field>
                </> : <Field label="百分比轴固定 0–100%">
                  <Switch size="small" aria-label="百分比轴固定 0–100%" checked={cfg.mixed_fixed_percent===true}
                    onChange={mixed_fixed_percent=>onUpdate({mixed_fixed_percent})} />
                </Field>}
              </> : hierarchical ? <>
                {([["hier_parent","父级字段"],["hier_child","子级字段"],["hier_leaf","第三级字段"],
                   ["hier_value","叶子数值字段"],["hier_mark_field","小计标记字段"]] as const)
                  .filter(([key]) => key !== "hier_leaf" || shareShape === "sunburst")
                  .map(([key,label]) => <Field key={key} label={label} required={key !== "hier_mark_field"}>
                    <Select size="small" showSearch allowClear aria-label={label} value={cfg[key] || undefined}
                      options={(key === "hier_value" ? numericOptions : fieldOptions)
                        .map(f => ({value:f.key,label:fieldNames.get(f.key),title:f.key}))}
                      onChange={v => onUpdate({[key]:v || ""})} style={{width:"100%"}} />
                  </Field>)}
                {cfg.hier_mark_field && <Field label="小计标记值" hint="只排除与此值完全相等的行，不靠名称猜。">
                  <Input size="small" aria-label="小计标记值" value={cfg.hier_mark_value ?? "subtotal"}
                    onChange={e => onUpdate({hier_mark_value:e.target.value})} />
                </Field>}
              </> : (isFunnel || isWaterfall) ? <>
                {([["sequence_label", isFunnel ? "步骤名称" : "变化名称"], ["sequence_value", isFunnel ? "剩余人数字段" : "增减字段"],
                  ["sequence_order", "顺序字段"]] as const).map(([key, label], i) => (
                  <Field label={label} key={key}>
                    <Select size="small" showSearch allowClear aria-label={label} value={cfg[key] || seqDefaults[i] || undefined}
                      options={(i === 0 ? fieldOptions : numericOptions).map(f => ({value:f.key,label:fieldNames.get(f.key),title:f.key}))}
                      onChange={v => onUpdate({[key]:v || ""})} style={{width:"100%"}} />
                  </Field>
                ))}
                {isFunnel ? <>
                  <Field label="已核对同一批对象" hint="有序漏斗模块的真实结果可自动识别。独立计数不当成转化率。">
                    <Switch size="small" aria-label="已核对同一批对象" checked={cfg.sequence_confirmed === true}
                      onChange={sequence_confirmed => onUpdate({sequence_confirmed})} />
                  </Field>
                  <Field label="标记观察不足">
                    <Switch size="small" aria-label="标记观察不足" checked={cfg.sequence_incomplete === true}
                      onChange={sequence_incomplete => onUpdate({sequence_incomplete})} />
                  </Field>
                </> : <>
                  {([["waterfall_start", "期初", "before_total"], ["waterfall_end", "期末", "after_total"]] as const)
                    .map(([key, name, fallback]) => <React.Fragment key={key}>
                      <Field label={name + "字段"}>
                        <Select size="small" allowClear aria-label={name + "字段"} value={cfg[key+"_field"] || undefined}
                          placeholder={fallback} options={seqTotals} onChange={v => onUpdate({[key+"_field"]:v || ""})}
                          style={{width:"100%"}} />
                      </Field>
                      <Field label={name + "确认值"} hint="仅在已知正式期初或期末时手填，可覆盖字段。">
                        <InputNumber size="small" aria-label={name + "确认值"} value={cfg[key] ?? null}
                          onChange={v => onUpdate({[key]:v})} />
                      </Field>
                    </React.Fragment>)}
                  <Field label="按绝对差额排序">
                    <Switch size="small" aria-label="按绝对差额排序" checked={cfg.waterfall_sort === true}
                      onChange={waterfall_sort => onUpdate({waterfall_sort})} />
                  </Field>
                </>}
              </> : <>
              <div className="ins-hint">
                标签字段选文字字段，数值字段选数字字段（可多选，图上每条线/每根柱一个数值）。
              </div>
              <Field label="标签字段">
                {fieldOptions.length > 0 ? (
                  <Select
                    size="small"
                    aria-label="标签字段"
                    value={labelKey || undefined}
                    placeholder="请选择文字字段"
                    showSearch={{ optionFilterProp: "search" }}
                    onChange={(v) => onUpdate({ label: v })}
                    options={fieldOptions.map((f) => ({
                      value: f.key,
                      label: f.numeric ? `${fieldNames.get(f.key)}（数值，不能当标签）` : fieldNames.get(f.key),
                      title: f.key,
                      search: `${fieldNames.get(f.key)} ${f.key}`,
                      disabled: f.numeric,
                    }))}
                    style={{ width: "100%" }}
                  />
                ) : (
                  <Input
                    size="small"
                    aria-label="标签字段"
                    value={String(cfg.label ?? "key")}
                    onChange={(e) => onUpdate({ label: e.target.value })}
                  />
                )}
              </Field>
              <Field label="数值字段">
                {fieldOptions.length > 0 ? (
                  <Select
                    size="small"
                    mode="multiple"
                    aria-label="数值字段"
                    maxCount={splitField || sharesByGroup || isDonut ? 1 : undefined}
                    value={valueKeys}
                    placeholder={numericOptions.length ? "选数值字段（可多选）" : "这组数据没有数值字段"}
                    showSearch={{ optionFilterProp: "search" }}
                    onChange={(v: string[]) => {
                      const next = (v ?? []).filter(Boolean);
                      onUpdate({ value: next.length === 1 ? next[0] : next });
                    }}
                    options={numericOptions.map((f) => ({
                      value: f.key,
                      label: fieldNames.get(f.key),
                      title: f.key,
                      search: `${fieldNames.get(f.key)} ${f.key}`,
                    }))}
                    style={{ width: "100%" }}
                  />
                ) : (
                  <Input
                    size="small"
                    aria-label="数值字段"
                    value={valueKeys.join(",")}
                    onChange={(e) => onUpdate({ value: e.target.value })}
                  />
                )}
              </Field>
              </>}
              {(sharesByGroup || shareShape === "stack") && (
                <Field label="堆叠系列" hint="先对同名类别的同一系列求和。百分比堆叠以每个类别自己的和为分母。">
                  <Select size="small" aria-label="堆叠系列" value={cfg.group || undefined}
                    placeholder="选择系列字段" options={fieldOptions.filter(f => f.key !== labelKey && f.key !== valueKey)
                      .map(f => ({ value: f.key, label: fieldNames.get(f.key), title: f.key }))}
                    onChange={group => onUpdate({ group })} style={{ width: "100%" }} />
                </Field>
              )}
              {isDonut && <>
                <Field label="数值口径" hint="只有全体占比时，用 100% 核对未展示份额，不倒推单量。">
                  <Select size="small" aria-label="环形数值口径" value={percentBasis ? "percent" : "amount"}
                    disabled={valueKey === "share_pct"}
                    options={[{ value: "amount", label: "原始可加值" }, { value: "percent", label: "已知全体占比（0–100）" }]}
                    onChange={donut_basis => onUpdate({ chart_options: { ...cfg.chart_options, donut_basis } })}
                    style={{ width: "100%" }} />
                </Field>
                {!percentBasis && <>
                  <Field label="全量字段" hint="只选与扇区数值同单位、同范围的总量。">
                    <Select size="small" allowClear aria-label="环形全量字段" value={cfg.chart_options?.donut_total || undefined}
                      options={donutTotals} placeholder="（可不填）"
                      onChange={v => onUpdate({ chart_options: { ...cfg.chart_options, donut_total: v || "" } })}
                      style={{ width: "100%" }} />
                  </Field>
                  {!cfg.chart_options?.donut_total && <Field label="确认结果包含全部分类"
                    hint="数据本身提示已截断时，不会把已返回的分项当全量。">
                    <Switch size="small" aria-label="确认结果包含全部分类" checked={cfg.chart_options?.donut_complete === true}
                      onChange={donut_complete => onUpdate({ chart_options: { ...cfg.chart_options, donut_complete } })} />
                  </Field>}
                </>}
              </>}
              {canSplit && (
                <>
                  <Field label="按系列拆分" hint="同一个标签、同一个系列的数值相加。清空可回到原来的多列图。">
                    <Select size="small" aria-label="系列字段" allowClear
                      placeholder={valueKeys.length === 1 ? "不拆分" : "请先只选一个数值字段"}
                      disabled={!splitField && valueKeys.length !== 1}
                      value={splitField || undefined}
                      options={fieldOptions.filter((f) => f.key !== labelKey && !valueKeys.includes(f.key))
                        .map((f) => ({ value: f.key, label: fieldNames.get(f.key), title: f.key }))}
                      onChange={setSplitField} style={{ width: "100%" }} />
                    {lineChoice?.problem && <p role="status">{lineChoice.problem}</p>}
                    {legacyLine && !lineChoice?.problem && <p className="ins-hint">
                      当前沿用旧分组字段「{cfg.group}」。
                      {splitField && fieldOptions.some(f => f.key === splitField) &&
                        splitField !== labelKey && !valueKeys.includes(splitField) && valueKeys.length === 1 &&
                        <Button size="small" onClick={() => setSplitField(splitField)}>保存为标准系列字段</Button>}
                    </p>}
                  </Field>
                  {splitField && <div className="ins-hint">{byPeriod
                    ? "按标签先后排列，缺期断开。上限只取最近几期。"
                    : "同一类别内并排，缺失留空。上限按完整类别计算。"}同组重复值求和。</div>}
                  {byPeriod && <>
                    <Field label="分组折线布局">
                      <Segmented aria-label="分组折线布局" size="small" value={cfg.chart_options?.line_layout || "combined"}
                        options={[{value:"combined",label:"合图"},{value:"facet",label:"分面"}]}
                        onChange={line_layout=>setChartOptions({line_layout})}/>
                    </Field>
                    {cfg.chart_options?.line_layout === "facet" && <>
                      <Field label="分面量轴">
                        <Segmented aria-label="分面量轴" size="small" value={cfg.chart_options?.facet_scale || "shared"}
                          options={[{value:"shared",label:"共享"},{value:"independent",label:"各图独立"}]}
                          onChange={facet_scale=>setChartOptions({facet_scale})}/>
                      </Field>
                      <Field label="分面标注">
                        <Select aria-label="分面标注" size="small" style={{width:"100%"}}
                          value={cfg.chart_options?.facet_marks ?? ""}
                          options={[{value:"",label:"不标注"},{value:"extrema",label:"峰谷"},
                            {value:"latest",label:"末点"},{value:"latest_change",label:"末点及环比"}]}
                          onChange={facet_marks=>setChartOptions({facet_marks})}/>
                      </Field>
                      {(() => {
                        const key=facetBinding(block, String(splitField || ""));
                        if (!key) return null;
                        const {points,changeField}=facetPoints(cfg.chart_annotation,key,true);
                        const plotted=longSeries(rows,key[2],key[4],key[3],true,Number(cfg.limit)||0);
                        const available=block.sample ? [] : facetPointChoices(plotted);
                        const choices=new Map([...available,...points].map(row=>[facetPointKey(row),row]));
                        const save=(p:typeof points, change=changeField)=>onUpdate({
                          chart_annotation:p.length || change ? {binding:key,points:p,change_field:change || undefined} : null});
                        const present=new Set(available.map(facetPointKey));
                        return <>
                          <Field label="按分面与期间标记" hint="最多三点；缺值不标，期间相同不会串到其他分面。">
                            <Select mode="multiple" size="small" aria-label="按分面与期间标记" maxCount={MARK_LIMIT}
                              value={points.map(facetPointKey)} style={{width:"100%"}}
                              options={[...choices].map(([value,p])=>({value,label:p.series+" / "+p.label+(present.has(value)?"":"（本期未显示）")}))}
                              onChange={(ids:string[])=>save(ids.flatMap(id=>choices.has(id)?[choices.get(id)!]:[]))}/>
                          </Field>
                          <Field label="标记变化率列" hint="使用现有百分数列（25 表示 25%）；前期缺失/零或来源不唯一时留空。">
                            <Select aria-label="标记变化率列" size="small" allowClear value={changeField || undefined}
                              options={numericOptions.filter(f=>![key[2],key[3],key[4]].includes(f.key))
                                .map(f=>({value:f.key,label:fieldNames.get(f.key)||f.key}))}
                              onChange={value=>save(points,value ?? "")}/>
                          </Field>
                          {points.map((point,i)=><Field key={facetPointKey(point)} label={"分面标记说明 · "+point.series+" / "+point.label}>
                            <Input size="small" maxLength={48} value={point.note} aria-label={"分面标记说明 "+point.series+" "+point.label}
                              onChange={event=>save(points.map((p,index)=>index===i ? {...p,note:event.target.value}:p))}/>
                          </Field>)}
                        </>;
                      })()}
                      <Field label="分面数值单位">
                        <Input aria-label="分面数值单位" size="small" maxLength={12}
                          value={String(cfg.chart_options?.unit ?? cfg.unit ?? "")} onChange={e=>setChartOptions({unit:e.target.value})}/>
                      </Field>
                    </>}
                  </>}
                  {splitField && !byPeriod && (
                    <Field label="排序依据" hint="选择升序或降序后生效，缺少指定系列的类别排在最后。">
                      <Select size="small" aria-label="排序依据" value={cfg.chart_options?.sort_series || ""}
                        options={[{ value: "", label: "各系列合计" }, ...seriesNames(rows, splitField).map((v) => ({ value: v, label: v }))]}
                        onChange={(v) => onUpdate({ chart_options: { ...cfg.chart_options, sort_series: v } })}
                        style={{ width: "100%" }} />
                    </Field>
                  )}
                </>
              )}
              <details className="ins-mapping-keys">
                <summary>核对原始键</summary>
                <div>数据行：<code>{rowsKey}</code></div>
                <div>标签字段：<code>{labelKey || "未选择"}</code></div>
                <div>数值字段：<code>{valueKeys.join("、") || "未选择"}</code></div>
              </details>
              {!heatView && !byPeriod && !sharesByGroup && !isDonut && !paired && !isFunnel && !isWaterfall && !hierarchical && !mixed && !distribution && !grid && !bullet && chartShapes.some(({ value }) => value === chartShapeOf(block)) &&
                !(cfg.chart_type === "area" && cfg.group) && (
                <>
                  <Field
                    label="数值排序"
                    hint="升降序先合并同名标签，再按数值排序，最后截取前几项。相同数值保留原顺序。"
                  >
                    <Segmented
                      className="chart-value-order"
                      aria-label="数值排序"
                      size="small"
                      block
                      value={cfg.chart_options?.value_order ?? "default"}
                      options={[
                        { value: "default", label: "默认" },
                        { value: "asc", label: "升序" },
                        { value: "desc", label: "降序" },
                      ]}
                      onChange={(value) => {
                        const options = { ...cfg.chart_options };
                        if (value === "default") delete options.value_order;
                        else options.value_order = value;
                        onUpdate({ chart_options: options });
                      }}
                    />
                  </Field>
                </>
              )}
              {!heatView && !isFunnel && !hierarchical && !distribution && !grid && <Field label={byPeriod ? "最近几期" : splitField ? "类别上限" : "条数上限"}>
                <InputNumber
                  aria-label="图表条数上限"
                  size="small"
                  style={{ width: "100%" }}
                  value={Number(cfg.limit) > 0 ? Number(cfg.limit) : null}
                  placeholder="不限"
                  precision={0}
                  min={1}
                  onChange={(v) => onUpdate({ limit: v })}
                />
              </Field>}
            </Group>
            <Group
              title="图表选项"
              collapsible
              defaultOpen={false}
              icon={<DownOutlined style={{ fontSize: 9 }} />}
            >
              <Field label="数值标签">
                <Switch
                  size="small"
                  aria-label="显示数值标签"
                  checked={Boolean(cfg.chart_options?.values)}
                  onChange={(v) =>
                    onUpdate({
                      chart_options: { ...(cfg.chart_options ?? {}), values: v ? 1 : 0 },
                    })
                  }
                />
              </Field>
              <Field label="横向条形">
                <Switch
                  size="small"
                  aria-label="横向条形"
                  checked={chartShapeOf(block) === "barh"}
                  onChange={(v) =>
                    onUpdate({
                      chart_type: "bar", chart_options: { ...(cfg.chart_options ?? {}), vertical: v ? 1 : 0 },
                    })
                  }
                />
              </Field>
              {binding && <>
                <Field label="类别轴名称">
                  <Input size="small" aria-label="类别轴名称" maxLength={36} value={axes.category}
                    onChange={e => onUpdate({ chart_axes: { ...axes, category: e.target.value } })} />
                </Field>
                <Field label="数值轴名称">
                  <Input size="small" aria-label="数值轴名称" maxLength={36} value={axes.value}
                    onChange={e => onUpdate({ chart_axes: { ...axes, value: e.target.value } })} />
                </Field>
                <Field label="数值单位">
                  <Input size="small" aria-label="图表数值单位" maxLength={12} value={axes.unit}
                    placeholder={cfg.chart_options?.unit || cfg.unit || "例如：件"}
                    onChange={e => onUpdate({ chart_axes: { ...axes, unit: e.target.value } })} />
                </Field>
                <Field label="标记实际点">
                  <Select mode="multiple" size="small" aria-label="选择要标注的数据点" maxCount={MARK_LIMIT}
                    style={{ width: "100%" }} placeholder="最多 3 项" value={notes.map(note => note.label)}
                    options={[...labelsForMarks.filter(label => label.length <= 180),
                      ...notes.map(note => note.label).filter(label => !labelsForMarks.includes(label))]
                      .map(label => ({ value: label, label: labelsForMarks.includes(label) ? label : label + "（本期未显示）" }))}
                    onChange={changeMarkLabels} />
                  {!labelsForMarks.length && <div className="ins-hint">重新取数后可选择本期实际绘制的数据点，示例数据不可标注。</div>}
                  {savedOtherMarks && <div className="ins-hint">原标记属于其他指标、结果集或轴字段，当前不显示。</div>}
                  {notes.some(note => !labelsForMarks.includes(note.label)) && <div className="ins-hint">超出展示范围或当前缺失的点不会标在图中或输出到报告。</div>}
                </Field>
                {notes.map((note, index) => <Field key={note.label} label={"标记 " + (index + 1) + " · " + note.label}>
                  <Input size="small" aria-label={"标记说明 " + note.label} maxLength={48} value={note.note}
                    placeholder="人工说明（可选）" onChange={e => setMarks(notes.map((point, i) =>
                      i === index ? { ...point, note: e.target.value } : point))} />
                </Field>)}
              </>}
              <Field label="颜色">
                <div className="chart-color-row">
                  <input
                    type="color"
                    className="chart-color-input"
                    value={String(color || "") || theme?.primary_color || "#2563eb"}
                    onChange={(e) =>
                      onUpdate({
                        color: undefined, chart_options: { ...(cfg.chart_options ?? {}), color: e.target.value },
                      })
                    }
                    aria-label="图表颜色"
                  />
                  {color ? (
                    <Button
                      type="link"
                      size="small"
                      className="chart-color-reset"
                      onClick={() => {
                        const next = { ...(cfg.chart_options ?? {}) };
                        delete next.color;
                        onUpdate({ color: undefined, chart_options: next });
                      }}
                    >
                      跟随主题色
                    </Button>
                  ) : (
                    <span className="chart-color-hint">跟随主题色</span>
                  )}
                  {onPlanColor && (
                    <Button type="link" size="small" className="chart-color-reset"
                      onClick={onPlanColor} title="在正文输出设置中修改方案主色">方案主色</Button>
                  )}
                </div>
              </Field>
            </Group>
          </>
        )}

        {isTable && (
          <Group
            title="表下注释"
            collapsible
            defaultOpen={false}
            icon={<DownOutlined style={{ fontSize: 9 }} />}
          >
            <Field label="来源显示名" hint="可公开的来源名称。留空时尝试使用本次结果声明的来源。">
              <Input
                size="small"
                aria-label="表下来源"
                value={String(cfg.source_note ?? "")}
                placeholder="如：订单汇总"
                onChange={(e) => onUpdate({ source_note: e.target.value })}
              />
            </Field>
            <Field label="统计期" hint="留空时自动使用本次结果携带的月份或日期范围，手动填写会覆盖自动值。">
              <Input
                size="small"
                aria-label="表下统计期"
                value={String(cfg.period_note ?? "")}
                placeholder="自动读取本次结果"
                onChange={(e) => onUpdate({ period_note: e.target.value })}
              />
            </Field>
            <Field label="筛选摘要" hint="只写读者需要知道的口径，不会读取或写入内部查询语句。">
              <Input
                size="small"
                aria-label="表下筛选口径"
                value={String(cfg.filter_note ?? "")}
                placeholder="如：已支付"
                onChange={(e) => onUpdate({ filter_note: e.target.value })}
              />
            </Field>
            <Field label="补充说明" hint="用 {指标标识::字段} 绑定数字；手写去重和分母等口径需人工核对">
              <Input.TextArea
                aria-label="表下补充说明"
                autoSize={{ minRows: 2, maxRows: 4 }}
                value={String(cfg.note ?? "")}
                placeholder="如：已剔除取消订单"
                maxLength={400}
                onChange={(e) => onUpdate({ note: e.target.value })}
              />
              {tableNoteIsRepeated(block) && <div className="ins-hint">这段说明与表下口径完全重复，报告只显示一次。原文仍保留。</div>}
            </Field>
            {!cfg.ledger_only && <Field label="核对工作表" hint="留空不自动核对。填已配置工作表的完整名称；它必须使用同一指标、原始结果集，并包含正文列。">
              <Input size="small" aria-label="核对工作表"
                value={String(cfg.verify_with_ledger ?? "")} maxLength={31}
                placeholder="输入台账里已有的工作表名称"
                onChange={e => onUpdate({ verify_with_ledger: e.target.value })} />
            </Field>}
            <div className="ins-hint">列注在下方「列定义」中逐列填写，隐藏的列不会出现在表下注释里。</div>
          </Group>
        )}

        {isChart && <Field label="核对成品图表数据" hint="核对 HTML、Markdown 中可读取的标签和数值。普通单系列需固定图题与明确选择的字段；不核对 Word 图片。">
          <Switch size="small" aria-label="核对成品图表数据" checked={cfg.verify_chart_data === true}
            onChange={verify_chart_data => onUpdate({ verify_chart_data })} />
        </Field>}

        {isChart && <Field label="图注" hint="可写口径，也可用 {指标标识::字段} 引用有依据的数字">
          <Input.TextArea aria-label="图下补充说明" autoSize={{ minRows: 2, maxRows: 4 }}
            maxLength={400} value={String(cfg.note ?? "")}
            onChange={e => onUpdate({ note: e.target.value })} />
        </Field>}

        {!cfg.ledger_only && ["table","chart","text","template","scope"].includes(block.type) &&
          <Group title="Word 局部分页" collapsible defaultOpen={false} icon={<DownOutlined style={{fontSize:9}}/>}>
            <WordPaginationEditor block={block} Field={Field} update={onUpdate}/>
          </Group>}

        {isTable && !cfg.table_view?.mode && (
          <Group
            title="列定义"
            collapsible
            defaultOpen={false}
            icon={<DownOutlined style={{ fontSize: 9 }} />}
          >
            {columns.length === 0 && (
              <div className="ins-hint">
                {available.length > 0
                  ? "还没有列。从下面选字段加进来，表头会按字段名先填好，可以再改。"
                  : table?.auto
                    ? "这组数据里没认出可用的列。换一组数据，或先确认它里面有表头。"
                    : "这组数据没有可选字段。换一组数据，或检查它的表头是否正常。"}
              </div>
            )}
            <div className="ins-columns">
              {columns.map((c, i) => {
                const columnName = tableColumnName(c, i);
                const removeLabel = `删除列 ${columnName}`;
                const trend = sparkColumn(c);
                const bar = c.data_bar as { mode?: string; min?: number; max?: number } | undefined;
                const fixed = fixedBarRange(bar?.min, bar?.max) ?? { min: -10, max: 10 };
                const setBound = (which: "min" | "max", value: number | null) => {
                  if (value === null) return;
                  const range = fixedBarRange(which === "min" ? value : fixed.min, which === "max" ? value : fixed.max);
                  if (range) updateColumn(i, { data_bar: { mode: "fixed", ...range } });
                };
                return (
                  <div className="ins-column" role="group" aria-label={columnName} key={i}>
                    <div className="ins-column-head">
                      <strong>{columnName}</strong>
                      <Button
                        aria-label={removeLabel}
                        type="text"
                        title={columns.length <= 1 ? "至少保留一列" : removeLabel}
                        disabled={columns.length <= 1}
                        icon={<DeleteOutlined />}
                        onClick={() => removeColumn(i)}
                      />
                    </div>
                    <Field label="字段">
                      {table?.rowOptions.length ? (
                        <Select
                          aria-label={`列字段 ${columnName}`}
                          size="small"
                          showSearch
                          value={c.key}
                          options={options(fields)}
                          onChange={(key) => updateColumn(i, { key })}
                        />
                      ) : (
                        <Input
                          key={c.key}
                          aria-label={`列字段 ${columnName}`}
                          size="small"
                          defaultValue={c.key}
                          onBlur={(e) => {
                            const key = e.currentTarget.value;
                            if (key.trim() && key !== c.key) updateColumn(i, { key });
                            else e.currentTarget.value = c.key;
                          }}
                          onPressEnter={(e) => e.currentTarget.blur()}
                        />
                      )}
                    </Field>
                    <Field label="显示名称">
                      <Input
                        size="small"
                        aria-label={`显示名称 ${columnName}`}
                        value={String(c.label ?? c.key)}
                        placeholder="列名"
                        onChange={(e) => updateColumn(i, { label: e.target.value })}
                      />
                    </Field>
                    <Field label="格式">
                      <Select
                        size="small"
                        aria-label={`列格式 ${columnName}`}
                        value={String(c.format ?? "")}
                        onChange={(format) => updateColumn(i, { format })}
                        options={[
                          { value: "", label: "保留原值" },
                          { value: "int", label: "整数" },
                          { value: "float", label: "小数" },
                          { value: "percent", label: "百分比（小数位自动）" },
                          { value: "percent1", label: "百分比（1 位小数）" },
                          { value: "hours", label: "时长（小时）" },
                          { value: "money", label: "金额" },
                          { value: "score", label: "评分" },
                          { value: "share", label: "比例 0.01 → 1%" },
                          { value: "pp", label: "百分点" },
                        ]}
                      />
                    </Field>
                    <ColumnNumberDisplay title={`列格式 · ${columnName}`} value={c.number_display as ColumnDisplay | undefined}
                      legacy={typeof c.format === "string" ? c.format : undefined}
                      policy={numberDisplay} metric={block.metric || ""}
                      onChange={number_display => updateColumn(i, { number_display })}/>
                    {c.threshold == null && !trend && <>
                      <Field label="数据条" hint="只给有限数值绘制，不改原数。自动范围按筛选和限行后的数值计算，含显示的小计。">
                        <Select
                          size="small"
                          aria-label={`数据条 ${columnName}`}
                          value={bar?.mode ?? ""}
                          onChange={(mode: string) => updateColumn(i, {
                            data_bar: mode === "fixed" ? { mode, ...fixed } : mode === "auto" ? { mode } : undefined,
                          })}
                          options={[
                            { value: "", label: "不显示" },
                            { value: "auto", label: "自动范围" },
                            { value: "fixed", label: "固定范围" },
                          ]}
                        />
                      </Field>
                      {bar?.mode === "fixed" && <>
                        <Field label="下界" hint="上下界必须包含零，且下界小于上界。超界仍显示原数。">
                          <InputNumber size="small" aria-label={`数据条下界 ${columnName}`} value={fixed.min}
                            max={0} onChange={(value) => setBound("min", value)} />
                        </Field>
                        <Field label="上界">
                          <InputNumber size="small" aria-label={`数据条上界 ${columnName}`} value={fixed.max}
                            min={0} onChange={(value) => setBound("max", value)} />
                        </Field>
                      </>}
                    </>}
                    {c.threshold == null && !trend && <TableCellMarkEditor name={columnName} value={c.cell_mark}
                      change={cell_mark => updateColumn(i, { cell_mark })} />}
                    {c.threshold == null && c.data_bar == null && c.cell_mark == null &&
                      <TableSparkEditor name={columnName} fields={fields} rule={trend}
                        update={rule => updateSparkline(i, rule)} />}
                    {!trend && (
                      <Field label="合并同值" hint="只合并连续且同分组的相同值；勾选的合并列按从左到右作为分组层级，小计行是断点。">
                        <Select
                          size="small"
                          aria-label={`合并同值 ${columnName}`}
                          value={c.merge ? "merge" : ""}
                          onChange={(mode: string) => updateColumn(i, { merge: mode === "merge" || undefined })}
                          options={[
                            { value: "", label: "逐行重复" },
                            { value: "merge", label: "合并相邻同值" },
                          ]}
                        />
                      </Field>
                    )}
                    <Field label="锁定宽度（厘米）" hint="留空按内容自动分配；锁定后该列不再被压缩或拉伸。">
                      <InputNumber
                        size="small"
                        aria-label={`锁定宽度 ${columnName}`}
                        min={0.8}
                        max={20}
                        step={0.1}
                        value={typeof c.width === "number" ? c.width : null}
                        onChange={(value) => updateColumn(i, { width: value ?? undefined })}
                      />
                    </Field>
                    <Field label="列注">
                      <Input
                        size="small"
                        aria-label={`列注 ${columnName}`}
                        value={String(c.note ?? "")}
                        placeholder="口径或单位说明"
                        onChange={(e) => updateColumn(i, { note: e.target.value })}
                      />
                    </Field>
                  </div>
                );
              })}
            </div>
            <Select
              aria-label="添加列"
              size="small"
              showSearch
              style={{ width: "100%" }}
              value={undefined}
              placeholder={available.length ? "选择字段添加列" : "暂无可添加字段"}
              disabled={!available.length}
              options={options(available)}
              onChange={(key: string) => onUpdate({ columns: [...columns, { key, label: key }] })}
            />
          </Group>
        )}

        {isKpi && <Group title="对照与趋势" hint="只读取当前绑定指标，不改变计算口径。每个周期应有一条记录。">
          <Field label="周期数据行">
            <Select size="small" aria-label="周期数据行" value={rowsKey}
              options={(rowOptions.length ? rowOptions : [rowsKey]).map(v => ({ value: v, label: rowLabelFor(v) }))}
              onChange={rows => onUpdate({ rows, period: "", value: "", group_field: "", group_value: "", current: "", baseline: "" })}
              style={{ width: "100%" }} />
          </Field>
          <Field label="周期字段" required hint="按字段值先后排序。标准日期和月份中的空档不会连线。">
            <Select size="small" showSearch aria-label="周期字段" value={cfg.period || undefined}
              options={kpiChoices().filter(o => o.value !== cfg.value)}
              onChange={period => onUpdate({ period, rows: rowsKey, current: "", baseline: "" })} style={{ width: "100%" }} />
          </Field>
          <Field label="指标值字段" required>
            <Select size="small" showSearch aria-label="指标值字段" value={cfg.value || undefined}
              options={kpiChoices(true).filter(o => o.value !== cfg.period)}
              onChange={value => onUpdate({ value })} style={{ width: "100%" }} />
          </Field>
          <Field label="分组字段" hint="数据含多个门店、地区等分组时，选择同一个分组后再比较。">
            <Select size="small" showSearch allowClear aria-label="分组字段" value={cfg.group_field || undefined}
              options={kpiChoices().filter(o => o.value !== cfg.period && o.value !== cfg.value)}
              onChange={v => onUpdate({ group_field: v || "", group_value: "", current: "", baseline: "" })}
              style={{ width: "100%" }} />
          </Field>
          {cfg.group_field && <Field label="只看分组" required>
            <Select size="small" showSearch aria-label="只看分组" value={cfg.group_value || undefined}
              options={distinctKpi(cfg.group_field, false)}
              onChange={group_value => onUpdate({ group_value, current: "", baseline: "" })}
              style={{ width: "100%" }} />
          </Field>}
          <Field label="本期" hint="留空按最新一期，包括有记录但值缺失的一期。">
            <Select size="small" showSearch allowClear aria-label="本期" value={cfg.current || undefined}
              placeholder="自动 · 最新一期" options={distinctKpi(cfg.period || "", true)}
              onChange={v => onUpdate({ current: v || "" })} style={{ width: "100%" }} />
          </Field>
          <Field label="对比期">
            <Select size="small" showSearch allowClear aria-label="对比期" value={cfg.baseline || undefined}
              placeholder="自动 · 上一期" options={distinctKpi(cfg.period || "", true)}
              onChange={v => onUpdate({ baseline: v || "" })} style={{ width: "100%" }} />
          </Field>
          <Field label="单位">
            <Input size="small" aria-label="指标卡单位" value={cfg.unit || ""}
              onChange={e => onUpdate({ unit: e.target.value })} />
          </Field>
          <Field label="向好方向">
            <Select size="small" aria-label="向好方向" value={cfg.direction || "neutral"}
              options={[{ value: "neutral", label: "不评价" }, { value: "higher", label: "越高越好" },
                { value: "lower", label: "越低越好" }]}
              onChange={direction => onUpdate({ direction })} style={{ width: "100%" }} />
          </Field>
          <Field label="显示最近趋势">
            <Switch size="small" aria-label="显示最近趋势" checked={Boolean(cfg.trend)}
              onChange={trend => onUpdate({ trend })} />
          </Field>
          {cfg.trend && <>
            <Field label="最近几期">
              <InputNumber size="small" aria-label="最近几期" min={2} max={12} precision={0} value={cfg.points ?? 5}
                onChange={v => onUpdate({ points: v ?? 5 })} />
            </Field>
            <Field label="标记末点">
              <Switch size="small" aria-label="标记末点" checked={cfg.mark_latest !== false}
                onChange={mark_latest => onUpdate({ mark_latest })} />
            </Field>
          </>}
        </Group>}

        {isCatalog && (
          <Group
            title="条目"
            collapsible
            defaultOpen={false}
            icon={<DownOutlined style={{ fontSize: 9 }} />}
          >
            {(cfg.items ?? []).length === 0 ? (
              <div className="ins-hint">（无条目）</div>
            ) : (
              <div className="ins-rows">
                {(cfg.items ?? []).map((it: any, i: number) => (
                  <div className="ins-row ins-row-stack" key={i}>
                    <div className="ins-row-line">
                      <Input
                        size="small"
                        value={String(it.name ?? "")}
                        placeholder="名称"
                        aria-label={`条目 ${i + 1} 名称`}
                        onChange={(e) =>
                          updateItem(i, { name: e.target.value })
                        }
                        className="ins-row-key"
                      />
                      <Button
                        size="small"
                        type="text"
                        icon={<DeleteOutlined />}
                        onClick={() =>
                          updateItems(
                            (cfg.items ?? []).filter(
                              (_: any, idx: number) => idx !== i
                            )
                          )
                        }
                      />
                    </div>
                    <Input
                      size="small"
                      value={String(it.formula ?? "")}
                      placeholder="计算口径（可留空）"
                      aria-label={`条目 ${i + 1} 计算口径`}
                      onChange={(e) => updateItem(i, { formula: e.target.value })}
                    />
                    <Input
                      size="small"
                      value={String(it.note ?? it.desc ?? "")}
                      placeholder="说明（可留空）"
                      aria-label={`条目 ${i + 1} 说明`}
                      onChange={(e) => updateItem(i, { note: e.target.value })}
                    />
                  </div>
                ))}
              </div>
            )}
            <Button
              size="small"
              block
              onClick={() =>
                updateItems([...(cfg.items ?? []), { name: "", formula: "", note: "" }])
              }
            >
              + 添加条目
            </Button>
          </Group>
        )}
    </RightPanel>
  );
}
