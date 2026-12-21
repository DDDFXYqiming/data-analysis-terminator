import { BookCover, Panorama, StoryPrint, Wordmark } from "./ReportArt";
import { covers } from "../storyCatalog";
import { hasRecovery } from "../editorRecovery";
import ReportReviewDialog from "./ReportReviewDialog";
import { useLayoutEffect, useRef, useState } from "react";
import { Button, Dropdown, Empty, Input, message, Spin, Tooltip } from "antd";
import {
  AppstoreOutlined, FileTextOutlined, FileAddOutlined, PlusOutlined,
  SearchOutlined, SettingOutlined, MoreOutlined, LinkOutlined, CopyOutlined,
} from "@ant-design/icons";
import { shareSurface } from "../switchTemplateMode";
import type { ProfileMeta } from "../types";
import "./ReportsHome.css";

type Props = {
  profiles: ProfileMeta[];
  memory: React.MutableRefObject<{ search: string; scroll: number }>;
  status: "loading" | "ready" | "error";
  current: string;
  unsaved: boolean;
  onRetry: () => void;
  onOpen: (name: string) => void;
  onNew: () => void;
  onImport: () => void;
  onDesign: () => void;
  onCatalog: () => void;
  onSettings: () => void;
};

export function recordVisit(name: string, kind: "open" | "save") {
  if (!name) return;
  try { localStorage.setItem(`dat.report.${kind}.${name}`, String(Date.now())); } catch {}
}

function recent(name: string, kind: "open" | "save") {
  try {
    const value = Number(localStorage.getItem(`dat.report.${kind}.${name}`));
    return value > 0 && value <= Date.now() ? value : 0;
  } catch { return 0; }
}

const example = (profile: ProfileMeta) => profile.name.startsWith("mock_");

export default function ReportsHome({
  profiles, memory, status, current, unsaved, onRetry, onOpen, onNew, onImport, onDesign, onSettings, onCatalog,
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
  const copy = async (text: string) => {
    try { await navigator.clipboard.writeText(text); message.success("已复制"); }
    catch { message.error("无法写入剪贴板，请检查浏览器权限"); }
  };
  const term = search.trim().toLocaleLowerCase();
  const matches = profiles.filter(p => !term || [p.name, p.description].some(
    text => text?.toLocaleLowerCase().includes(term),
  ));
  const create = <Dropdown trigger={["click"]} placement="bottomRight" menu={{items:[
    {key:"new",icon:<FileTextOutlined/>,label:"从表格、空白或副本创建",onClick:onNew},
    {key:"review",icon:<FileTextOutlined/>,label:"从已有报告创建",onClick:()=>setReview(true)},
    {key:"import",icon:<FileAddOutlined/>,label:"导入已有方案",onClick:onImport},
    {key:"design",icon:<FileAddOutlined/>,label:"AI 设计新报告",onClick:onDesign},
  ]}}>
    <Button type="primary" aria-haspopup="menu" icon={<PlusOutlined />}>新建报告</Button>
  </Dropdown>;

  const group = (samples: boolean) => {
    const rows = matches.filter(p => example(p) === samples)
      .sort((a, b) => Number(b.name === current) - Number(a.name === current) ||
        recent(b.name, "open") - recent(a.name, "open"));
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
            const touched = recent(p.name, "save");
            const opened = recent(p.name, "open");
            const stamp = Math.max(touched, opened);
            const edition = !samples && !duplicate && display.match(/^(.+)（([^（）]{1,16})）$/);
            const draft = hasRecovery(p.name) ? "有草稿" : active && unsaved ? "待处理" : "";
            const url = new URL(location.href);
            url.search = new URLSearchParams({ profile: p.name }).toString();
            return (
              <div className="report-entry" key={p.name} data-current={active || undefined}>
              <button type="button" className="report-card" aria-current={active || undefined}
                onClick={event => {
                  if (unsaved && !active) onOpen(p.name);
                  else shareSurface("report", event.currentTarget, () => onOpen(p.name));
                }} aria-label={`${active ? "继续" : "打开"}${title}（${p.name}）`}>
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
              <Dropdown trigger={["click"]} menu={{ items: [
                { key: "copy", icon: <LinkOutlined />, label: "复制报告链接", onClick: () => void copy(url.href) },
                { key: "id", icon: <CopyOutlined />, label: `复制标识 · ${p.name}`, onClick: () => void copy(p.name) },
              ] }}>
                <Button type="text" className="report-more" icon={<MoreOutlined />} aria-label={`更多操作 · ${title}`} />
              </Dropdown>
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
              <Button type="text" aria-label="模块库" icon={<AppstoreOutlined />} onClick={onCatalog} />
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
          {!matches.length && <Empty description="没有匹配的报告"><Button onClick={() => updateSearch("")}>显示全部</Button></Empty>}
          <div className="report-library">
            {group(false)}
            {group(true)}
          </div>
        </>}
      </main>
    </div>
  );
}
