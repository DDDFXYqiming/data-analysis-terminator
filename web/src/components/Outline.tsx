import { ScrollCue } from "./ScrollCue";
import { memo, useLayoutEffect, useMemo, useRef, useState, type ReactNode, type RefObject } from "react";
import { useMovingSelection, useSlidingSelection } from "../motion";
import { StructureLegend } from "./StructureLegend";
import { Dropdown, type MenuProps } from "antd";
import {
  ArrowDownOutlined,
  ArrowUpOutlined,
  DeleteOutlined,
  DownOutlined,
  EditOutlined,
  MoreOutlined,
  HistoryOutlined,
  SettingOutlined,
  PlusOutlined,
} from "@ant-design/icons";
import { SortHandle, SortableList, SortableRow } from "./SortableList";
import type { Chapter, Section } from "../types";
import { chapterPrefix, sectionPrefix } from "../headingNumbering";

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
  onTyping: (key: string, title: string) => void;
  onEdit: (key: string | null) => void;
  outputSettings: ReactNode;
  editorTab: "body" | "ledgers" | "fields";
  onEditorTab: (tab: Props["editorTab"]) => void;
  unsaved: Record<Props["editorTab"], boolean>;
  onOpenSettings: () => void;
  onOpenHistory: () => void;
  onEditOverview: (chapterId: string) => void;
};

function move<T>(list: T[], from: number, to: number): T[] {
  const next = [...list];
  const [item] = next.splice(from, 1);
  next.splice(to, 0, item);
  return next;
}

function OutlineMenu({ label, items }: { label: string; items: () => MenuProps["items"] }) {
  const [open, setOpen] = useState<boolean>();
  const trigger = useRef<HTMLButtonElement>(null);
  useLayoutEffect(() => {
    if (open) trigger.current?.focus({ preventScroll: true });
  }, [open]);
  const button = (
    <button ref={trigger} type="button" className="outline-more" aria-label={label} title="重命名、排序或删除"
      aria-haspopup="menu" aria-expanded={!!open} onClick={open === undefined ? () => setOpen(true) : undefined}>
      <MoreOutlined />
    </button>
  );
  if (open === undefined) return button;
  return <Dropdown trigger={["click"]} open={open} onOpenChange={setOpen} menu={{ items: items() }}>
    {button}
  </Dropdown>;
}

export default function Outline(props: Props) {
  const { manual, ledgerPending, chapters, activeSection, countBlocks,
    editing, outputSettings, editorTab, onEditorTab, unsaved, onOpenSettings, onOpenHistory } = props;
  const events = useRef(props);
  useLayoutEffect(() => { events.current = props; });
  const counts = manual ? chapters.map(ch => ch.sections.map(countBlocks)) : [];
  const panel = useRef<HTMLDivElement>(null);
  useMovingSelection(panel, ".editor-tab.active", editorTab);

  return (
    <div className="pane-outline" role="navigation" aria-label="报告目录" ref={panel}>
      <div className="editor-tabs">
        {([["body","正文"], ["ledgers","台账"], ["fields","数据结构"]] as const).map(([tab,label]) => (
          <button key={tab} className={"editor-tab" + (editorTab === tab ? " active" : "")}
            aria-pressed={editorTab === tab} onClick={() => onEditorTab(tab)}>
            <span className="selection-surface" aria-hidden="true" />
            {label}{tab === "ledgers" && ledgerPending && <span className="draft-dot"> 待审</span>}{unsaved[tab] && <span aria-label="未保存" className="draft-dot"> •</span>}
          </button>
        ))}
      </div>
      <OutlineTree manual={manual} chapters={chapters} activeSection={activeSection}
        editing={editing} counts={counts} events={events} />
      <div className="outline-actions">
        {manual && <div className="outline-tools">
          <div className="outline-create">
            <button type="button" className="outline-settings outline-new" onClick={props.onAddChapter}>
              <PlusOutlined />新增章节
            </button>
            <StructureLegend />
          </div>
          {editorTab === "body" && outputSettings}
        </div>}
        <div className="outline-footer">
          <button type="button" className="outline-settings" onClick={onOpenHistory}><HistoryOutlined />报告档案</button>
          <button type="button" className="outline-settings" onClick={onOpenSettings}><SettingOutlined />系统配置</button>
        </div>
      </div>
    </div>
  );
}

type TreeProps = Pick<Props, "manual" | "chapters" | "activeSection" | "editing"> & {
  counts: number[][];
  events: RefObject<Props>;
};

const OutlineTree = memo(function OutlineTree({ manual, chapters, activeSection, editing, counts, events }: TreeProps) {
  const [collapsed, setCollapsed] = useState<Record<string, boolean>>({});
  const [selectedChapter, setSelectedChapter] = useState("");
  const tree = useRef<HTMLDivElement>(null);
  const selection = useRef<HTMLSpanElement>(null);
  const layoutKey = `${JSON.stringify(collapsed)}:${chapters.map(ch =>
    `${ch.id}:${ch.sections.map(sec => sec.id).join(",")}`).join("|")}`;
  useSlidingSelection(tree, ".outline-section.active", activeSection, selection, layoutKey);

  function title(key: string, text: string, headingTitle: string, prefix: string, select: () => void) {
    if (!manual) return (
      <button type="button" className="outline-title-text" title={text} onClick={select}
        aria-current={key.endsWith(":" + activeSection) && key.startsWith("sec:") ? "location" : undefined}>
        {text}
      </button>
    );
    if (editing !== key) return (
      <button type="button" className="outline-title-text" title={text} onClick={select}
        onDoubleClick={() => events.current.onEdit(key)} onKeyDown={e => {
          if (e.key === "F2") { e.preventDefault(); events.current.onEdit(key); }
        }}>{text}</button>
    );
    return (
      <div className="outline-rename-field">
      {prefix && <span className="outline-number" aria-hidden="true">{prefix.trimEnd()}</span>}
      <input className="outline-rename" aria-label={key.startsWith("ch:") ? "章节名称" : "小节名称"}
        defaultValue={headingTitle} autoFocus onFocus={e => e.target.select()}
        onChange={e => events.current.onTyping(key, e.target.value === headingTitle ? "" : e.target.value.trim())}
        onBlur={e => {
          const next = e.target.value.trim();
          if (next && next !== headingTitle) events.current.onRenameNode(key, next);
          events.current.onEdit(null);
        }}
        onKeyDown={e => {
          if (e.nativeEvent.isComposing) return;
          if (e.key === "Escape") e.currentTarget.value = headingTitle;
          if (e.key === "Enter" || e.key === "Escape") {
            e.preventDefault();
            e.stopPropagation();
            e.currentTarget.blur();
          }
        }} />
      </div>
    );
  }

  function actions(key: string, text: string, index: number, list: { id: string }[],
    reorder: (ids: string[]) => void, remove: () => void) {
    const kind = key.startsWith("ch:") ? "章节" : "小节";
    return (
      <OutlineMenu label={kind + "菜单 · " + text} items={() => [
        ...(kind === "章节" ? [{
          key: "overview", label: "编辑概要", icon: <EditOutlined />,
          onClick: () => { setSelectedChapter(key.slice(3)); events.current.onEditOverview(key.slice(3)); },
        }] : []),
        { key: "rename", label: "重命名", icon: <EditOutlined />, onClick: () => events.current.onEdit(key) },
        { key: "up", label: "上移", icon: <ArrowUpOutlined />, disabled: index === 0,
          onClick: () => reorder(move(list, index, index - 1).map(row => row.id)) },
        { key: "down", label: "下移", icon: <ArrowDownOutlined />, disabled: index === list.length - 1,
          onClick: () => reorder(move(list, index, index + 1).map(row => row.id)) },
        { type: "divider" },
        { key: "delete", label: "删除" + kind, icon: <DeleteOutlined />, danger: true, onClick: remove },
      ]} />
    );
  }

  const sections = useMemo(() => chapters.map((chapter, chapterIndex) => {
    const reorder = (ids: string[]) => events.current.onReorderSections(chapter.id, ids);
    return (
      <SortableList key={chapter.id} disabled={!manual} ids={chapter.sections.map(section => section.id)}
        onMove={(from, to) => reorder(move(chapter.sections, from, to).map(section => section.id))}>
        {chapter.sections.map((section, index) => {
          const key = `sec:${chapter.id}:${section.id}`;
          return (
            <SortableRow key={section.id} id={section.id}
              className={"outline-section" + (section.id === activeSection ? " active" : "")}>
              {manual && <SortHandle label={`小节：${section.title}`} />}
              {title(key, section.title, section.headingTitle ?? section.title, sectionPrefix(chapter.number, index + 1),
                () => { setSelectedChapter(""); events.current.onSelect(section.id); })}
              {manual && <>
                <span className="outline-blocks">{counts[chapterIndex][index]} 块</span>
                {actions(key, section.title, index, chapter.sections, reorder,
                  () => events.current.onDeleteSection(chapter.id, section.id))}
              </>}
            </SortableRow>
          );
        })}
      </SortableList>
    );
  }), [chapters, manual, editing, activeSection, counts, events]);

  return (
      <>
      <div className="outline-scroll" role="region" aria-label="章节列表" ref={tree}>
        <span ref={selection} className="outline-selection-surface selection-surface" aria-hidden="true" />
        <SortableList disabled={!manual} ids={chapters.map(c => c.id)} onMove={(a,b) => events.current.onReorderChapters(move(chapters,a,b).map(c => c.id))}>
          {chapters.map((ch,i) => {
            const toggle = () => setCollapsed(prev => ({ ...prev, [ch.id]: !prev[ch.id] }));
            const folded = collapsed[ch.id] && !editing?.startsWith("sec:" + ch.id + ":");
            return (
              <SortableRow className="outline-chapter" key={ch.id} id={ch.id}>
                {!manual ? (
                  <button type="button" data-chapter={ch.id} className="outline-chapter-title chapter-disclosure"
                    aria-expanded={!folded} aria-label={(folded ? "展开" : "收起") + ch.title} onClick={toggle}>
                    <span aria-hidden="true" className="outline-fold"><DownOutlined /></span>
                    <span className="outline-title-text" title={ch.title}>{ch.title}</span>
                  </button>
                ) : (
                <div data-chapter={ch.id} className={"outline-chapter-title" + (selectedChapter === ch.id ? " active" : "")}>
                  <button type="button" className="outline-fold" aria-label={(folded ? "展开" : "收起") + ch.title}
                    aria-expanded={!folded} onClick={toggle}>
                    <DownOutlined />
                  </button>
                  <SortHandle label={`章节：${ch.title}`} />
                  {title("ch:" + ch.id, ch.title, ch.headingTitle ?? ch.title, chapterPrefix(ch.number), () => {
                    setSelectedChapter(ch.id);
                    if (folded) setCollapsed(prev => ({ ...prev, [ch.id]: false }));
                    events.current.onEditOverview(ch.id);
                  })}
                  <button type="button" className="outline-new" aria-label={"新增小节 · " + ch.title}
                    onClick={() => {
                      setCollapsed(prev => ({ ...prev, [ch.id]: false }));
                      setSelectedChapter("");
                      events.current.onAddSection(ch.id);
                    }} title="新增小节"><PlusOutlined /></button>
                  {actions("ch:" + ch.id, ch.title, i, chapters, ids => events.current.onReorderChapters(ids), () => events.current.onDeleteChapter(ch.id))}
                </div>
                )}
                <div className="outline-branch" inert={!!folded} aria-hidden={!!folded}>
                  <div>{sections[i]}</div>
                </div>
              </SortableRow>
            );
          })}
        </SortableList>
      </div>
      <ScrollCue target={tree} current={activeSection} />
      </>
  );
}, (a, b) => a.chapters === b.chapters && a.manual === b.manual && a.events === b.events
  && a.activeSection === b.activeSection && a.editing === b.editing
  && a.counts.every((row, i) => row.every((n, j) => n === b.counts[i][j])));
