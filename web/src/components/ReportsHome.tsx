import { BookCover, Panorama, StoryPrint, Wordmark } from "./ReportArt";
import { recent, shelfRows } from "../reportShelf";
import { covers } from "../storyCatalog";
import { hasRecovery } from "../editorRecovery";
import ReportReviewDialog from "./ReportReviewDialog";
import { memo, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Button, Dropdown, Empty, Input, message, Spin, Tooltip } from "antd";
import {
  AppstoreOutlined, FileTextOutlined, FileAddOutlined, PlusOutlined,
  SearchOutlined, SettingOutlined, MoreOutlined, LinkOutlined, CopyOutlined,
} from "@ant-design/icons";
import type { ProfileMeta } from "../types";
import "./ReportsHome.css";

type Props = {
  profiles: ProfileMeta[];
  memory: React.MutableRefObject<{ search: string; scroll: number }>;
  status: "loading" | "ready" | "error";
  current: string;
  visible: boolean;
  unsaved: boolean;
  onRetry: () => void;
  onOpen: (name: string) => void;
  onNew: () => void;
  onImport: () => void;
  onDesign: () => void;
  onCatalog: () => void;
  onCatalogIntent: () => void;
  onSettings: () => void;
};

// Only mount a menu after the first click. A large shelf otherwise mounts
// dozens of unused popup trees before the first frame of the page transition.
const ReportMenu = memo(function ReportMenu({ name, title }: { name: string; title: string }) {
  const [open, setOpen] = useState<boolean>();
  const button = <button type="button" className="report-more" aria-label={`更多操作 · ${title}`}
    aria-haspopup="menu" aria-expanded={!!open} onClick={open === undefined ? () => setOpen(true) : undefined}><MoreOutlined /></button>;
  if (open === undefined) return button;
  const copy = async (text: string) => {
    try { await navigator.clipboard.writeText(text); message.success("已复制"); }
    catch { message.error("无法写入剪贴板，请检查浏览器权限"); }
  };
  const url = new URL(location.href);
  url.search = new URLSearchParams({ profile: name }).toString();
  return <Dropdown trigger={["click"]} open={open} onOpenChange={setOpen} autoFocus menu={{ items: [
    { key: "copy", icon: <LinkOutlined />, label: "复制报告链接", onClick: () => void copy(url.href) },
    { key: "id", icon: <CopyOutlined />, label: `复制标识 · ${name}`, onClick: () => void copy(name) },
  ] }}>{button}</Dropdown>;
});

export default function ReportsHome({
  profiles, memory, status, current, visible, unsaved, onRetry, onOpen, onNew, onImport, onDesign, onSettings, onCatalog, onCatalogIntent,
}: Props) {
  const [search, setSearch] = useState(memory.current.search);
  const [review, setReview] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    if (root.current && status === "ready") root.current.scrollTop = memory.current.scroll;
  }, [status, memory]);
  const updateSearch = (query: string) => {
    memory.current = { search: query, scroll: 0 };
    setSearch(query);
  };
  // Avoid re-reading browser storage for every row during unrelated editor updates.
  const [reports, examples] = useMemo(() => [false, true].map(samples =>
    shelfRows(profiles, samples, current, search).map(p => ({
      ...p, touched: recent(p.name, "save"), hasDraft: hasRecovery(p.name),
    }))
  ), [profiles, current, search, unsaved, visible]);
  const create = <Dropdown trigger={["click"]} placement="bottomRight" menu={{items:[
    {key:"new",icon:<FileTextOutlined/>,label:"从表格、空白或副本创建",onClick:onNew},
    {key:"review",icon:<FileTextOutlined/>,label:"从已有报告创建",onClick:()=>setReview(true)},
    {key:"import",icon:<FileAddOutlined/>,label:"导入已有方案",onClick:onImport},
    {key:"design",icon:<FileAddOutlined/>,label:"AI 设计新报告",onClick:onDesign},
  ]}}>
    <Button type="primary" aria-haspopup="menu" icon={<PlusOutlined />}>新建报告</Button>
  </Dropdown>;

  const group = (samples: boolean) => {
    const rows = samples ? examples : reports;
    if (!rows.length) return null;
    const names = new Set<string>();
    const duplicates = new Set<string>();
    for (const item of rows) {
      const name = item.description || item.name;
      if (names.has(name)) duplicates.add(name);
      names.add(name);
    }
    return (
      <section className="report-shelf" data-examples={samples || undefined} aria-label={samples ? "示例报告" : "我的报告"}>
        <h2>{samples ? "示例报告" : "我的报告"} <span>{rows.length}</span></h2>
        <div className="report-grid">
          {rows.map(p => {
            const active = current === p.name;
            const title = p.description || p.name;
            const display = samples ? title.replace(/（虚构）$/, "") : title;
            const duplicate = duplicates.has(title);
            const cover = covers[p.name]?.title === title ? covers[p.name] : undefined;
            const touched = p.touched;
            const stamp = Math.max(touched, p.opened);
            const edition = !samples && !duplicate && display.match(/^(.+)（([^（）]{1,16})）$/);
            const draft = p.hasDraft ? "有草稿" : active && unsaved ? "待处理" : "";
            return (
              <div className="report-entry" key={p.name} data-current={active || undefined}>
              <button type="button" className="report-card" aria-current={active || undefined}
                onClick={() => onOpen(p.name)} aria-label={`${active ? "继续" : "打开"}${title}（${p.name}）`}>
                {cover ? <StoryPrint name={p.name} ink={cover.color} /> : <BookCover name={p.name} />}
                <span className="report-caption">
                  <strong title={title}>{edition ? edition[1] : display}</strong>
                  <span className="report-id">
                    {draft && <em>{draft}</em>}
                    {duplicate ? p.name : edition ? edition[2] : cover?.headline}
                    {!!stamp && !duplicate && !cover && !draft && <time dateTime={new Date(stamp).toISOString()}
                      title={stamp === touched ? "本机保存" : "最近打开"}>
                      {new Date(stamp).toLocaleString("zh-CN", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" })}
                    </time>}
                  </span>
                </span>
                {active && <span className="report-sample" aria-label="当前报告" />}
              </button>
              <ReportMenu name={p.name} title={title} />
              </div>
            );
          })}
        </div>
      </section>
    );
  };

  return (
    <div className="reports-home" ref={root} onScroll={e => { memory.current.scroll = e.currentTarget.scrollTop; }}>
      {review && <ReportReviewDialog close={() => setReview(false)} openProfile={name => {setReview(false);onRetry();onOpen(name);}} />}
      <main className="reports-main">
        <header className="reports-intro">
          <h1><span className="sr-only">DAT 报告工作台</span><Wordmark /></h1>
          <Panorama />
          <Input className="report-search" prefix={<SearchOutlined />} allowClear
            placeholder="搜索报告" aria-label="搜索报告" value={search}
            onChange={event => updateSearch(event.target.value)} />
          <div className="report-start">{create}</div>
          <div className="library-tools">
            <Tooltip title="模块库" arrow={false}>
              <Button type="text" aria-label="模块库" icon={<AppstoreOutlined />}
                onPointerEnter={onCatalogIntent} onFocus={onCatalogIntent} onClick={onCatalog} />
            </Tooltip>
            <Tooltip title="系统配置" arrow={false}>
              <Button type="text" aria-label="系统配置" icon={<SettingOutlined />} onClick={onSettings} />
            </Tooltip>
          </div>
        </header>
        {current && unsaved && (
          <button type="button" className="report-resume" onClick={() => onOpen(current)}>
            返回「{profiles.find(p => p.name === current)?.description || current}」继续处理未保存的改动或提案
          </button>
        )}
        {status === "loading" ? (
          <p className="report-list-loading" role="status"><Spin size="small" /> 正在读取报告列表…</p>
        ) : status === "error" ? (
          <Empty description="报告列表读取失败，请检查服务后重试。"><Button onClick={onRetry}>重新读取</Button></Empty>
        ) : profiles.length === 0 ? (
          <Empty description="还没有报告。可以新建空白报告，也可以从 Excel 或 CSV 提取字段。"/>
        ) : <>
          {!reports.length && !examples.length && <Empty description="没有匹配的报告"><Button onClick={() => updateSearch("")}>显示全部</Button></Empty>}
          <div className="report-library">
            {group(false)}
            {group(true)}
          </div>
        </>}
      </main>
    </div>
  );
}
