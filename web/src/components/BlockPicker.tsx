import { useEffect, useMemo, useState } from "react";
import { BarChartOutlined, FileTextOutlined, OrderedListOutlined, ProfileOutlined, SearchOutlined, TableOutlined, NumberOutlined } from "@ant-design/icons";
import { Button, Input } from "antd";
import type { Block, ModuleSchema } from "../types";
import { AI_USAGE, aliasOf } from "../catalogInfo";
import { RightPanel, type RightPanelTab } from "./RightPanel";
import { aggregateTitle, collectSamples, descriptions, displayHint, fitFor, FORMAT_NAMES, initialConfig, recommendType, sample } from "./blockChoices";
import "./BlockPicker.css";

const formats = [
  ["table", "表格", TableOutlined, "按行列展示明细"],
  ["chart", "图表", BarChartOutlined, "默认柱状图，可在属性中调整坐标轴"],
  ["fields", "字段组", NumberOutlined, "并排展示单个数值或文字字段"],
  ["kpi", "对照指标卡", NumberOutlined, "从同组周期行读取本期、基期和最近趋势"],
  ["ranked", "排行", OrderedListOutlined, "按类别展示数量条形，需要分组和计数"],
  ["findings", "核心发现", FileTextOutlined, "默认插入小节开头，支持指标文本或自定义结论"],
  ["evidence_paragraphs", "逐项说明", FileTextOutlined, "按稳定对象键、分组和排序量分别生成独立段落"],
  ["summary", "摘要", FileTextOutlined, "展示指标返回的 text 文本"],
  ["catalog", "清单", ProfileOutlined, "在属性中编辑名称、公式和备注"],
] as const;

const FILTERS = ["全部", "有示例", "需要 AI 模型", "无需 AI 模型"] as const;

type ReadStatus = { label: string; retry?: () => void };
type Props = {
  section: string;
  status?: ReadStatus | null;
  moduleStatus?: ReadStatus | null;
  onCreate: () => void;
  blocks: Block[];
  modules: ModuleSchema[];
  metrics: { id: string; module?: string }[];
  definitions: Record<string, Record<string, unknown>>;
  onAdd: (block: Block) => void;
  onClose: () => void;
  rightTabs: RightPanelTab[];
  onRightTabChange: (key: string) => void;
};

export default function BlockPicker({
  section, status, moduleStatus, onCreate, blocks, modules, metrics, definitions, onAdd, onClose,
  rightTabs, onRightTabChange,
}: Props) {
  const [format, setFormat] = useState(0);
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState<string>("全部");
  const [type, label, Icon, hint] = formats[format];
  const { samples, titles } = useMemo(() => collectSamples(blocks), [blocks]);
  const schemas = useMemo(() => new Map(modules.map((m) => [m.name, m])), [modules]);
  const keyword = query.trim().toLowerCase();
  const visible = metrics.filter(({ id, module = "" }) => {
    const schema = schemas.get(module);
    if (filter === "有示例" && !samples.has(id)) return false;
    if (filter === "需要 AI 模型" && !schema?.requires_llm) return false;
    if (filter === "无需 AI 模型" && schema?.requires_llm !== false) return false;
    return [id, module, aliasOf(module), descriptions[module], titles.get(id), aggregateTitle(definitions[id]), definitions[id]?.field].join(" ").toLowerCase().includes(keyword);
  });
  useEffect(() => {
    const cancel = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !e.isComposing && !document.querySelector('.ant-modal-wrap:not([style*="display: none"])')) onClose();
    };
    document.addEventListener("keydown", cancel);
    return () => document.removeEventListener("keydown", cancel);
  }, [onClose]);
  const add = (metric: string, asType: string = type) => {
    const data = samples.get(metric) ?? null;
    onAdd({ type: asType, metric, data, config: initialConfig(asType, data, definitions[metric]) });
  };
  if (status) return (
    <RightPanel onClose={onClose} tabs={rightTabs} activeTab="picker" onTabChange={onRightTabChange}>
      <div className="block-picker">
        <p role="status">{status.label}</p>
        {status.retry && <Button size="small" onClick={status.retry}>重试</Button>}
      </div>
    </RightPanel>
  );
  return (
    <RightPanel onClose={onClose} tabs={rightTabs} activeTab="picker" onTabChange={onRightTabChange}>
      <div className="block-picker">
        <div className="picker-controls">
          <div className="picker-topline">
            <span className="picker-destination" title={section}>添加到 · {section}</span>
            <span className="picker-count" role="status" title="浏览候选不会触发试跑">
              {filter === "全部" ? "全部" : filter} · {visible.length} 个指标
            </span>
          </div>
          <div className="picker-toolbar">
            <label className="picker-select picker-select-type" title={hint}>
              <Icon aria-hidden="true" />
              <span className="sr-only">块类型</span>
              <select
                aria-label="块类型"
                value={type}
                onChange={(e) => setFormat(formats.findIndex((f) => f[0] === e.target.value))}
              >
                {formats.map(([key, name, , tip]) => (
                  <option key={key} value={key} title={tip}>{name}</option>
                ))}
              </select>
            </label>
            <label className="picker-select picker-select-filter">
              <span className="sr-only">筛选指标</span>
              <select aria-label="筛选指标" value={filter} onChange={(e) => setFilter(e.target.value)}>
                {FILTERS.map((name) => <option key={name} value={name}
                  disabled={Boolean(moduleStatus && (name === "需要 AI 模型" || name === "无需 AI 模型"))}>{name}</option>)}
              </select>
            </label>
            <Button size="small" className="picker-create" onClick={onCreate}>＋ 新建指标</Button>
          </div>
          <Input
            size="small"
            allowClear
            prefix={<SearchOutlined />}
            aria-label="搜索指标"
            placeholder="搜索指标、用途或字段"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
          <p className="picker-type-hint">{hint} · 浏览不试跑</p>
          {moduleStatus && <p className="picker-type-hint" role="status">
            {moduleStatus.label} {moduleStatus.retry && <Button size="small" onClick={moduleStatus.retry}>重试</Button>}
          </p>}
        </div>
        {!visible.length && (metrics.length ? <p>没有匹配的指标，请换个关键词或筛选条件</p> : <p>当前方案没有指标，请先点击上方的「新建指标」。</p>)}
        {visible.map(({ id, module = "" }) => {
          const schema = schemas.get(module);
          const data = samples.get(id);
          const title = titles.get(id) || aggregateTitle(definitions[id]) || descriptions[module] || aliasOf(module) || id;
          const field = definitions[id]?.field;
          const output = sample(data ?? null);
          const fit = fitFor(type, data);
          const rec = fit === "mismatch" ? recommendType(type, data) : null;
          const recLabel = rec ? FORMAT_NAMES[rec] : "";
          return <article className="picker-card" key={id} data-metric={id} data-fit={fit}>
            <div className="picker-card-head">
              <strong>{title}</strong>
              {schema?.requires_llm && <span className="picker-ai-tag" title={AI_USAGE}>AI</span>}
            </div>
            {descriptions[module] && descriptions[module] !== title && <p className="picker-desc">{descriptions[module]}</p>}
            {fit === "ok" && <p className="picker-fit is-ok"><b>适合{label}</b> {displayHint(type, data)}</p>}
            {fit === "unknown" && <p className="picker-fit is-unknown"><b>暂无示例</b> 试跑后可检查返回结构，不代表不支持</p>}
            {fit === "mismatch" && <p className="picker-fit is-mismatch"><b>示例不适配{label}</b> {displayHint(type, data)}</p>}
            {rec ? (
              <div className="picker-actions">
                <Button block type="primary" size="small" aria-label={`改用${recLabel} ${id}`} onClick={() => add(id, rec)}>改用{recLabel}</Button>
                <Button type="text" size="small" aria-label={`仍然添加${label} ${id}`} onClick={() => add(id)}>仍然添加{label}</Button>
              </div>
            ) : (
              <Button block type="default" aria-label={`添加${label} ${id}`} onClick={() => add(id)}>＋ 添加{label}</Button>
            )}
            <details className="picker-tech">
              <summary>技术详情</summary>
              <code>{id} · {module || "未知模块"}</code>
              {typeof field === "string" && <p>已选字段 · {field}</p>}
              {schema?.requires_llm && <p className="picker-ai">{AI_USAGE}</p>}
              <div className="picker-sample">{output ? `示例 · ${output}` : "暂无示例，可先试跑指标查看结果。"}</div>
            </details>
          </article>;
        })}
      </div>
    </RightPanel>
  );
}
