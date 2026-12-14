import { useEffect, useMemo, useState } from "react";
import { BarChartOutlined, FileTextOutlined, OrderedListOutlined, ProfileOutlined, SearchOutlined, TableOutlined, NumberOutlined } from "@ant-design/icons";
import { Button, Input } from "antd";
import type { Block, ModuleSchema } from "../types";
import { AI_USAGE, aliasOf } from "../catalogInfo";
import { RightPanel, type RightPanelTab } from "./RightPanel";
import { collectSamples, descriptions, displayHint, initialConfig, sample } from "./blockChoices";
import "./BlockPicker.css";

const formats = [
  ["table", "表格", TableOutlined, "按行列展示明细"],
  ["chart", "图表", BarChartOutlined, "默认柱状图，可在属性中调整坐标轴"],
  ["fields", "字段组", NumberOutlined, "并排展示单个数值或文字字段"],
  ["ranked", "排行", OrderedListOutlined, "按类别展示数量条形，需要分组和计数"],
  ["summary", "摘要", FileTextOutlined, "展示指标返回的 text 文本"],
  ["catalog", "清单", ProfileOutlined, "在属性中编辑名称、公式和备注"],
] as const;

type Props = {
  section: string;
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
  section, onCreate, blocks, modules, metrics, definitions, onAdd, onClose,
  rightTabs, onRightTabChange,
}: Props) {
  const [format, setFormat] = useState(0);
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState("全部");
  const [type, label, , hint] = formats[format];
  const { samples, titles } = useMemo(() => collectSamples(blocks), [blocks]);
  const schemas = useMemo(() => new Map(modules.map((m) => [m.name, m])), [modules]);
  const keyword = query.trim().toLowerCase();
  const visible = metrics.filter(({ id, module = "" }) => {
    const schema = schemas.get(module);
    if (filter === "有示例" && !samples.has(id)) return false;
    if (filter === "需要 AI 模型" && !schema?.requires_llm) return false;
    if (filter === "无需 AI 模型" && schema?.requires_llm !== false) return false;
    return [id, module, aliasOf(module), descriptions[module], titles.get(id), definitions[id]?.field].join(" ").toLowerCase().includes(keyword);
  });
  useEffect(() => {
    const cancel = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !e.isComposing && !document.querySelector('.ant-modal-wrap:not([style*="display: none"])')) onClose();
    };
    document.addEventListener("keydown", cancel);
    return () => document.removeEventListener("keydown", cancel);
  }, [onClose]);
  const add = (metric: string) => {
    const data = samples.get(metric) ?? null;
    onAdd({ type, metric, data, config: initialConfig(type, data) });
  };
  return (
    <RightPanel onClose={onClose} tabs={rightTabs} activeTab="picker" onTabChange={onRightTabChange}>
      <div className="block-picker">
        <div className="picker-controls">
          <div className="picker-destination" title={section}>添加到 · {section}</div>
          <Button size="small" block onClick={onCreate}>＋ 新建指标</Button>
          <div className="picker-formats" role="group" aria-label="块类型">
            {formats.map(([key, name, Icon], i) => (
              <button type="button" key={key} aria-pressed={i === format} onClick={() => setFormat(i)}><Icon /> {name}</button>
            ))}
          </div>
          <p>{hint}</p>
          <Input autoFocus allowClear prefix={<SearchOutlined />} aria-label="搜索指标" placeholder="搜指标、用途或字段" value={query} onChange={(e) => setQuery(e.target.value)} />
          <div className="picker-filters" role="group" aria-label="筛选指标">
            {["全部", "有示例", "需要 AI 模型", "无需 AI 模型"].map((name) => (
              <button type="button" key={name} aria-pressed={filter === name} onClick={() => setFilter(name)}>{name}</button>
            ))}
          </div>
          <div className="picker-count" role="status">{visible.length} / {metrics.length} 个指标 · 浏览不试跑</div>
        </div>
        {!visible.length && (metrics.length ? <p>没有匹配的指标，请换个关键词或筛选条件</p> : <p>当前档案没有指标，请先点击上方的「新建指标」。</p>)}
        {visible.map(({ id, module = "" }) => {
          const schema = schemas.get(module);
          const data = samples.get(id);
          const title = titles.get(id) || descriptions[module] || aliasOf(module) || id;
          const field = definitions[id]?.field;
          const output = sample(data ?? null);
          return <article className="picker-card" key={id} data-metric={id}>
            <strong>{title}</strong>
            <code>{id} · {module || "未知模块"}</code>
            {descriptions[module] && descriptions[module] !== title && <p>{descriptions[module]}</p>}
            {typeof field === "string" && <p>已选字段 · {field}</p>}
            {schema?.requires_llm && <p className="picker-ai">{AI_USAGE}</p>}
            <div className="picker-sample">{output ? `示例 · ${output}` : "暂无示例，可先试跑指标查看结果。"}</div>
            {displayHint(type, data)}
            <Button block type="default" aria-label={`添加${label} ${id}`} onClick={() => add(id)}>＋ 添加{label}</Button>
          </article>;
        })}
      </div>
    </RightPanel>
  );
}
