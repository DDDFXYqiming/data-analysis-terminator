import { covers } from "../storyCatalog";
import { hasRecovery } from "../editorRecovery";
import ReportReviewDialog from "./ReportReviewDialog";
import { useLayoutEffect, useRef, useState } from "react";
import { Button, Dropdown, Empty, Input, message, Spin } from "antd";
import {
  ArrowRightOutlined, FileTextOutlined, FileAddOutlined, PlusOutlined,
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
  profiles, memory, status, current, unsaved, onRetry, onOpen, onNew, onDesign, onSettings, onCatalog,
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
    {key:"design",icon:<FileAddOutlined/>,label:"AI 设计新报告",onClick:onDesign},
  ]}}>
    <Button type="primary" aria-haspopup="menu" icon={<PlusOutlined />}>新建报告</Button>
  </Dropdown>;

  const hasStories = profiles.some(p => p.name.startsWith("mock_story_"));
  const previous = (p: ProfileMeta) => hasStories && /^mock_(?:e2e_|compat193$|library$|gameops$|cafe$)/.test(p.name);
  const group = (samples: boolean) => {
    const rows = matches.filter(p => example(p) === samples && (term || !previous(p)))
      .sort((a, b) => Number(b.name === current) - Number(a.name === current) ||
        recent(b.name, "open") - recent(a.name, "open"));
    if (!rows.length) return null;
    return (
      <section className="report-shelf" aria-label={samples ? "示例报告" : "报告方案"}>
        <h2>{samples ? "示例报告" : "报告方案"} <span>{rows.length}</span></h2>
        {samples && <p>仅含虚构数据</p>}
        <div className="report-grid">
          {rows.map(p => {
            const active = current === p.name;
            const title = p.description || p.name;
            const cover = covers[p.name]?.title === title ? covers[p.name] : undefined;
            const touched = recent(p.name, "save");
            const opened = recent(p.name, "open");
            const stamp = touched || opened;
            const url = new URL(location.href);
            url.search = new URLSearchParams({ profile: p.name }).toString();
            return (
              <div className="report-entry" key={p.name} data-current={active || undefined}>
              <button type="button" className="report-card"
                onClick={event => {
                  if (unsaved && !active) onOpen(p.name);
                  else shareSurface("report", event.currentTarget, () => onOpen(p.name));
                }} aria-label={`${active ? "继续" : "打开"}${title}（${p.name}）`}>
                {cover ? <svg aria-hidden="true" width="98" height="36" viewBox="0 0 98 36" style={{ color: cover.color }}>
                  <polygon points={`4,34 ${cover.line} 94,34`} fill="currentColor" opacity=".09" />
                  <polyline points={cover.line} fill="none" stroke="currentColor" strokeWidth="2" strokeLinejoin="round" strokeLinecap="round" />
                </svg> : <span className="report-mark"><FileTextOutlined /></span>}
                {active && <span className="report-sample">当前报告</span>}
                <strong>{title}</strong>
                <span className="report-id">{stamp ? <time dateTime={new Date(stamp).toISOString()}>
                  {touched ? "本机保存" : "最近打开"} · {new Date(stamp).toLocaleString("zh-CN", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" })}
                </time> : cover?.headline ?? p.name}</span>
                <span className="report-link">
                  {active ? "继续编辑" : "打开报告"} <ArrowRightOutlined />
                  {hasRecovery(p.name) ? <em>有草稿</em> : active && unsaved && <em>待处理</em>}
                </span>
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
      <header className="app-header">
        <div className="brand">DAT</div>
        <span className="nav-divider" />
        <span>报告工作台</span>
        <div className="spacer" />
        <Button type="text" onClick={onCatalog}>模块库</Button>
        <Button type="text" icon={<SettingOutlined />} onClick={onSettings}>系统配置</Button>
      </header>
      <main className="reports-main">
        <div className="reports-intro">
          <div>
            <h1>我的报告</h1>

          </div>
          <div className="report-start">
            {create}
          </div>
        </div>
        {current && unsaved && (
          <button type="button" className="report-resume" onClick={() => onOpen(current)}>
            返回「{profiles.find(p => p.name === current)?.description || current}」继续处理未保存的改动或提案
            <ArrowRightOutlined />
          </button>
        )}
        {status === "loading" ? (
          <p className="report-list-loading" role="status"><Spin size="small" /> 正在读取报告列表…</p>
        ) : status === "error" ? (
          <Empty description="报告列表读取失败，请检查服务后重试。"><Button onClick={onRetry}>重新读取</Button></Empty>
        ) : profiles.length === 0 ? (
          <Empty description="还没有报告。可以新建空白报告，也可以从 Excel 或 CSV 提取字段。"/>
        ) : <>
          <Input className="report-search" prefix={<SearchOutlined />} allowClear
            placeholder="搜索标题或标识" aria-label="搜索报告" value={search}
            onChange={event => updateSearch(event.target.value)} />
          {!matches.length && <Empty description="没有匹配的报告"><Button onClick={() => updateSearch("")}>显示全部</Button></Empty>}
          {group(false)}
          {group(true)}
          {!term && matches.some(previous) && (
            <details className="report-archive">
              <summary>原版示例与模块验收</summary>
              {matches.filter(previous).map(p=><Button type="text" key={p.name}
                onClick={()=>onOpen(p.name)}>{p.description || p.name}{hasRecovery(p.name)?" · 有草稿":""}</Button>)}
            </details>
          )}
        </>}
      </main>
    </div>
  );
}
