import { useRef, useState, type ReactNode } from "react";
import { useMovingSelection, useSlidingSelection } from "../motion";
import { StructureLegend } from "./StructureLegend";
import { Dropdown } from "antd";
import {
  ArrowDownOutlined,
  ArrowUpOutlined,
  DeleteOutlined,
  DownOutlined,
  EditOutlined,
  MoreOutlined,
  SettingOutlined,
} from "@ant-design/icons";
import { SortHandle, SortableList, SortableRow } from "./SortableList";
import type { Chapter, Section } from "../types";

type Props = {
  manual: boolean;
  ledgerPending: boolean;
  chapters: Chapter[];
  activeSection: string;
  countBlocks: (section: Section) => number;
  onSelect: (id: string) => void;
  onReorderChapters: (ids: string[]) => void;
  onReorderSections: (chapterId: string, ids: string[]) => void;
  onRenameNode: (key: string, title: string) => void;
  onDeleteChapter: (chapterId: string) => void;
  onDeleteSection: (chapterId: string, sectionId: string) => void;
  onAddChapter: () => void;
  onAddSection: (chapterId: string) => void;
  editing: string | null;
  onEdit: (key: string | null) => void;
  outputSettings: ReactNode;
  editorTab: "body" | "ledgers" | "fields";
  onEditorTab: (tab: Props["editorTab"]) => void;
  unsaved: Record<Props["editorTab"], boolean>;
  /** 打开系统配置（#67：入口固定在左侧栏底部，不再藏在档案下拉里） */
  onOpenSettings: () => void;
};

/** 把 from 项挪到 to 位置，返回新数组（不改原数组） */
function move<T>(list: T[], from: number, to: number): T[] {
  const next = [...list];
  const [item] = next.splice(from, 1);
  next.splice(to, 0, item);
  return next;
}

export default function Outline({
  manual, ledgerPending, chapters, activeSection, countBlocks, onSelect, onReorderChapters, onReorderSections,
  onRenameNode, onDeleteChapter, onDeleteSection, onAddChapter, onAddSection, editing, onEdit,
  outputSettings, editorTab, onEditorTab, unsaved, onOpenSettings,
}: Props) {
  const [collapsed, setCollapsed] = useState<Record<string, boolean>>({});
  const [selectedChapter, setSelectedChapter] = useState("");

  const panel = useRef<HTMLDivElement>(null);
  const selection = useRef<HTMLSpanElement>(null);
  useMovingSelection(panel, ".editor-tab.active", editorTab);
  const layoutKey = `${manual}:${JSON.stringify(collapsed)}:${chapters.map(ch =>
    `${ch.id}:${ch.sections.map(sec => sec.id).join(",")}`).join("|")}`;
  useSlidingSelection(panel, ".outline-section.active", activeSection, selection, layoutKey);

  function title(key: string, text: string, select: () => void) {
    if (!manual) return (
      <button type="button" className="outline-title-text" title={text} onClick={select}
        aria-current={key.endsWith(":" + activeSection) && key.startsWith("sec:") ? "location" : undefined}>
        {text}
      </button>
    );
    if (editing !== key) return (
      <button type="button" className="outline-title-text" title={text} onClick={select}
        onDoubleClick={() => onEdit(key)} onKeyDown={e => {
          if (e.key === "F2") { e.preventDefault(); onEdit(key); }
        }}>{text}</button>
    );
    return (
      <input className="outline-rename" aria-label={key.startsWith("ch:") ? "章节名称" : "小节名称"}
        defaultValue={text} autoFocus onFocus={e => e.target.select()}
        onBlur={e => {
          const next = e.target.value.trim();
          if (next && next !== text) onRenameNode(key, next);
          onEdit(null);
        }}
        onKeyDown={e => {
          if (e.nativeEvent.isComposing) return;
          if (e.key === "Escape") e.currentTarget.value = text;
          if (e.key === "Enter" || e.key === "Escape") {
            e.preventDefault();
            e.stopPropagation();
            e.currentTarget.blur();
          }
        }} />
    );
  }

  function actions(key: string, text: string, index: number, list: { id: string }[],
    reorder: (ids: string[]) => void, remove: () => void) {
    const kind = key.startsWith("ch:") ? "章节" : "小节";
    return (
      <Dropdown trigger={["click"]} menu={{ items: [
        { key: "rename", label: "重命名", icon: <EditOutlined />, onClick: () => onEdit(key) },
        { key: "up", label: "上移", icon: <ArrowUpOutlined />, disabled: index === 0,
          onClick: () => reorder(move(list, index, index - 1).map(row => row.id)) },
        { key: "down", label: "下移", icon: <ArrowDownOutlined />, disabled: index === list.length - 1,
          onClick: () => reorder(move(list, index, index + 1).map(row => row.id)) },
        { type: "divider" },
        { key: "delete", label: "删除" + kind, icon: <DeleteOutlined />, danger: true, onClick: remove },
      ] }}>
        <button type="button" className="outline-more" aria-label={kind + "菜单 · " + text} title="重命名、排序或删除"><MoreOutlined /></button>
      </Dropdown>
    );
  }

  return (
    <div className="pane-outline" ref={panel}>
      <div className="outline-head">
        <span>{manual ? "报告结构" : "报告目录"}</span>
        {manual && <>
        <StructureLegend />
        <span className="outline-count">{chapters.reduce((n, c) => n + c.sections.length, 0)} 个小节</span>
        <button className="outline-new" onClick={onAddChapter}>＋ 新增章节</button>
        </>}
      </div>
      <div className="editor-tabs">
        {([["body","正文"], ["ledgers","台账"], ["fields","数据结构"]] as const).map(([tab,label]) => (
          <button key={tab} className={"editor-tab" + (editorTab === tab ? " active" : "")}
            aria-pressed={editorTab === tab} onClick={() => onEditorTab(tab)}>
            {tab === editorTab && <span className="selection-surface" aria-hidden="true" />}
            {label}{tab === "ledgers" && ledgerPending && <span className="draft-dot"> 待审</span>}{unsaved[tab] && <span aria-label="未保存" className="draft-dot"> •</span>}
          </button>
        ))}
      </div>
      <div className="outline-scroll">
        <span ref={selection} className="outline-selection-surface selection-surface" aria-hidden="true" />
        <SortableList disabled={!manual} ids={chapters.map(c => c.id)} onMove={(a,b) => onReorderChapters(move(chapters,a,b).map(c => c.id))}>
          {chapters.map((ch,i) => {
            const folded = collapsed[ch.id] && !editing?.startsWith("sec:" + ch.id + ":");
            const reorder = (ids: string[]) => onReorderSections(ch.id, ids);
            return (
              <SortableRow className="outline-chapter" key={ch.id} id={ch.id}>
                <div data-chapter={ch.id} className={"outline-chapter-title" + (manual && selectedChapter === ch.id ? " active" : "")}>
                  {manual && <SortHandle label={`章节：${ch.title}`} />}
                  <button className="outline-fold" aria-label={(folded ? "展开" : "收起") + ch.title}
                    aria-expanded={!folded} onClick={() => setCollapsed(prev => ({ ...prev, [ch.id]: !prev[ch.id] }))}>
                    <DownOutlined />
                  </button>
                  {title("ch:" + ch.id, ch.title, () => {
                    setSelectedChapter(ch.id);
                    if (folded) setCollapsed(prev => ({ ...prev, [ch.id]: false }));
                    if (ch.sections.length) onSelect(ch.sections[0].id);
                  })}
                  {manual && <>
                  <button type="button" className="outline-new" aria-label={"新增小节 · " + ch.title}
                    onClick={() => {
                      setCollapsed(prev => ({ ...prev, [ch.id]: false }));
                      setSelectedChapter("");
                      onAddSection(ch.id);
                    }}>＋ 小节</button>
                  {actions("ch:" + ch.id, ch.title, i, chapters, onReorderChapters, () => onDeleteChapter(ch.id))}
                  </>}
                </div>
                <div className="outline-branch" inert={!!folded} aria-hidden={!!folded}>
                  <div>
                  <SortableList disabled={!manual} ids={ch.sections.map(sec => sec.id)}
                  onMove={(a,b) => reorder(move(ch.sections,a,b).map(sec => sec.id))}>
                  {ch.sections.map((sec,j) => {
                    const key = `sec:${ch.id}:${sec.id}`;
                    return (
                      <SortableRow key={sec.id} id={sec.id}
                        className={"outline-section" + (sec.id === activeSection ? " active" : "")}>
                        {manual && <SortHandle label={`小节：${sec.title}`} />}
                        {title(key, sec.title, () => { setSelectedChapter(""); onSelect(sec.id); })}
                        {manual && <>
                        <span className="outline-blocks">{countBlocks(sec)} 块</span>
                        {actions(key, sec.title, j, ch.sections, reorder, () => onDeleteSection(ch.id, sec.id))}
                        </>}
                      </SortableRow>
                    );
                  })}
                  </SortableList>
                  </div>
                </div>
              </SortableRow>
            );
          })}
        </SortableList>
      </div>
      <div className="outline-footer">
        <button type="button" className="outline-settings" onClick={onOpenSettings} aria-label="系统配置">
          <SettingOutlined />
          <span>系统配置</span>
        </button>
        {manual && editorTab === "body" && outputSettings}
      </div>
    </div>
  );
}
