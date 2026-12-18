import { useEffect, useRef, useState } from "react";
import { Button, Input, Modal, Radio } from "antd";
import { CheckOutlined, SearchOutlined } from "@ant-design/icons";
import "./ReferencePicker.css";

const kinds = { section: "章节", block: "内容块", metric: "指标", module: "模块" };
type Kind = keyof typeof kinds;

export interface ScopeItem {
  kind: Kind;
  value: string;
  name: string;
  detail: string;
  label: string;
}

export function chatReferences(items: ScopeItem[], modes: { value: string; label: string }[]) {
  const byValue = new Map<string, { label: string } | undefined>();
  for (const item of [...modes, ...items]) {
    byValue.set(item.value, byValue.has(item.value) ? undefined : item);
  }
  return {
    options: items.filter(item => byValue.get(item.value) === item),
    resolve: (value: string) => byValue.get(value),
  };
}

interface Props {
  items: ScopeItem[];
  reference: string;
  onApply: (value: string) => void;
  onCancel: () => void;
}

export function ReferencePicker({ items, reference, onApply, onCancel }: Props) {
  const current = items.find(item => item.value === reference);
  const [mode, setMode] = useState(reference === "auto" || reference === "none" ? reference : "object");
  const [kind, setKind] = useState<Kind>(current?.kind ?? "section");
  const [choice, setChoice] = useState(current?.value);
  const [search, setSearch] = useState("");
  const list = useRef<HTMLDivElement>(null);
  const term = search.trim().toLowerCase();
  const rows = items.filter(item => item.kind === kind &&
    (!term || [item.name, item.detail, item.value, item.label].some(s => s.toLowerCase().includes(term))));
  const selected = rows.findIndex(item => item.value === choice);
  const target = mode === "object" ? rows[selected]?.value : mode;

  useEffect(() => {
    if (mode === "object" && list.current) {
      if (selected < 0) list.current.scrollTop = 0;
      else {
        const container = list.current;
        const item = container.children[selected] as HTMLElement;
        if (item) container.scrollTop += item.getBoundingClientRect().top - container.getBoundingClientRect().top
          - (container.clientHeight - item.offsetHeight) / 2;
      }
    }
  }, [kind, selected, mode, term]);

  const choose = (index: number) => {
    const row = rows[index];
    if (!row) return;
    setChoice(row.value);
    (list.current?.children[index] as HTMLElement | undefined)?.focus();
  };
  return (
    <Modal open centered focusable={{focusTriggerAfterClose:false}} width={506} title="调整 AI 视野" onCancel={onCancel}
      footer={<>
        <Button onClick={onCancel}>取消</Button>
        <Button type="primary" disabled={!target} onClick={() => target && onApply(target)}>应用</Button>
      </>}>
      <div className="scope-picker">
        <Radio.Group aria-label="关注方式" optionType="button" value={mode}
          onChange={e => setMode(e.target.value)}
          options={[{ value: "auto", label: "跟随选区" }, { value: "object", label: "指定对象" }, { value: "none", label: "不关注" }]} />
        {mode !== "object" ? (
          <p>{mode === "auto" ? "跟随当前小节或选中的内容块。" : "本轮不指定选区，仍可询问整份报告。"}</p>
        ) : <>
          <Radio.Group aria-label="引用对象" value={kind}
            options={Object.entries(kinds).map(([value, label]) => ({ label, value }))}
            onChange={e => { setKind(e.target.value); setSearch(""); }} />
          <Input allowClear prefix={<SearchOutlined />} value={search} aria-label="搜索引用对象"
            placeholder="按名称、所属章节或 ID 搜索"
            onChange={e => setSearch(e.target.value)}
            onKeyDown={e => {
              if (e.nativeEvent.isComposing || !rows.length) return;
              if (e.key === "ArrowDown" || e.key === "ArrowUp" || e.key === "Enter") {
                e.preventDefault();
                choose(selected >= 0 ? selected : e.key === "ArrowUp" ? rows.length - 1 : 0);
              }
            }} />
          <div className="scope-summary" role="status">
            <span>{kinds[kind]} · {rows.length} 项</span>
            <span>↑ ↓ 选择，Enter 应用</span>
          </div>
          <div className="scope-list" ref={list} role="listbox" aria-label={kinds[kind] + "候选"}>
            {rows.map((item, i) => (
              <button key={item.value} type="button" role="option" aria-selected={i === selected}
                tabIndex={i === Math.max(selected, 0) ? 0 : -1}
                onClick={() => setChoice(item.value)}
                onKeyDown={e => {
                  const next: Record<string, number> = {
                    ArrowDown: Math.min(i + 1, rows.length - 1), ArrowUp: Math.max(0, i - 1),
                    Home: 0, End: rows.length - 1,
                  };
                  if (e.key === "Enter") {
                    e.preventDefault();
                    onApply(item.value);
                  } else if (e.key in next) {
                    e.preventDefault();
                    choose(next[e.key]);
                  }
                }}>
                <span><strong>{item.name}</strong><small>{item.detail}</small></span>
                {i === selected && <CheckOutlined />}
              </button>
            ))}
          </div>
          {!rows.length && <div className="scope-empty" role="status">
            {term ? <>没有匹配的{ kinds[kind] }<Button type="link" onClick={() => setSearch("")}>清除搜索</Button></> : "暂无可引用对象"}
          </div>}
        </>}
      </div>
    </Modal>
  );
}
