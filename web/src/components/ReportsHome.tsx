import { BookCover, Panorama, StoryPrint, Wordmark } from "./ReportArt";
import { readShelfPreferences, saveShelfPreferences, shelfOrders, shelfRows, type ShelfPreferences } from "../reportShelf";
import ReportShelf from "./ReportShelf";
import { covers } from "../storyCatalog";
import { hasRecovery } from "../editorRecovery";
import ReportReviewDialog from "./ReportReviewDialog";
import { memo, useEffect, useMemo, useState } from "react";
import { fetchReportHistory, readWhenBackendReady, type ReportJob } from "../api";
import { interruptionText } from "../runProgressText";
import { StoryTour, useStoryTour } from "./StoryTour";
import { stageProfile } from "../stageTour";
import { useHomeInterruptions } from "../useReportRun";
import { Button, Dropdown, Empty, Input, message, Popover, Radio, Segmented, Spin } from "antd";
import {
  RightOutlined, FileTextOutlined, FileAddOutlined, PlusOutlined,
  SearchOutlined, SettingOutlined, MoreOutlined, LinkOutlined, CopyOutlined,
} from "@ant-design/icons";
import type { ProfileMeta } from "../types";
import "./ReportsHome.css";

type Props = {
  profiles: ProfileMeta[];
  memory: React.MutableRefObject<{ search: string }>;
  status: "loading" | "ready" | "error";
  current: string;
  currentDraft: boolean;
  visible: boolean;
  unsaved: boolean;
  onRetry: () => void;
  currentJob: ReportJob | null;
  resumeBusy: boolean;
  onRecover: (job: ReportJob, action: "continue" | "restart") => void;
  onOpen: (name: string, draft?: boolean) => void;
  onNew: () => void;
  onImport: () => void;
  onDesign: () => void;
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

function ShelfSettings({ value, change, onSettings, onTour }: {
  value: ShelfPreferences;
  change: (prefs: ShelfPreferences) => void;
  onTour: () => void;
  onSettings: () => void;
}) {
  const [open, setOpen] = useState(false);
  return <Popover trigger="click" placement="bottomRight" arrow={false} open={open} onOpenChange={setOpen}
    getPopupContainer={trigger => trigger.parentElement!}
    content={<div className="shelf-settings" onKeyDown={event => {
      if (event.key === "Escape") {
        event.currentTarget.closest(".library-tools")?.querySelector("button")?.focus();
        setOpen(false);
      }
    }}>
      <div className="shelf-label">我的报告 · 排序</div>
      <Radio.Group aria-label="我的报告排序" value={value.order}
        onChange={event => change({ ...value, order: event.target.value })}>
        {Object.entries(shelfOrders).map(([key, label]) =>
          <Radio key={key} value={key} title={key === "saved" ? "按本机正式保存时间排列" : undefined}>{label}</Radio>)}
      </Radio.Group>
      <div className="shelf-label">排列密度</div>
      <Segmented block aria-label="排列密度" options={["舒展", "紧凑"]} value={value.compact ? "紧凑" : "舒展"}
        onChange={next => change({ ...value, compact: next === "紧凑" })} />
      <button className="shelf-system" type="button" onClick={() => { setOpen(false); onTour(); }}>
        新手引导 <RightOutlined />
      </button>
      <button className="shelf-system" type="button" onClick={() => { setOpen(false); onSettings(); }}>
        系统配置 <RightOutlined />
      </button>
    </div>}>
    <Button type="text" aria-expanded={open} aria-label="首页设置" title="首页设置" icon={<SettingOutlined />} />
  </Popover>;
}

export default function ReportsHome({
  profiles, memory, status, current, currentDraft, visible, unsaved, currentJob, resumeBusy,
  onRecover, onRetry, onOpen, onNew, onImport, onDesign, onSettings,
}: Props) {
  const [search, setSearch] = useState(memory.current.search);
  const [review, setReview] = useState(false);
  const [prefs, setPrefs] = useState(readShelfPreferences);
  const [showExamples, setShowExamples] = useState(false);
  const [generated, setGenerated] = useState<Set<string> | null>(null);
  const interruptions = useHomeInterruptions(profiles, visible, currentJob);
  const stageAvailable = profiles.some(p => p.name === stageProfile);
  const tour = useStoryTour(visible && status === "ready" && stageAvailable && !current && !unsaved &&
    !interruptions.length && generated?.size === 0);
  const term = tour.guiding ? "" : search;
  const finishedId = currentJob?.status === "done" ? currentJob.id : "";
  useEffect(() => {
    if (!visible || status !== "ready") return;
    const controller = new AbortController();
    const signal = controller.signal;
    void readWhenBackendReady(() => fetchReportHistory(undefined, signal), signal).then(history => {
      if (signal.aborted) return;
      setGenerated(new Set(history.entries.flatMap(entry => entry.profile && entry.formats.length ? [entry.profile] : [])));
    }).catch(() => { if (!signal.aborted) setGenerated(null); });
    return () => controller.abort();
  }, [visible, status, finishedId]);
  const updateSearch = (query: string) => {
    memory.current.search = query;
    setSearch(query);
  };
  // Refresh browser-local visits and drafts on return, not on every editor update.
  const [reports, examples] = useMemo(() => [false, true].map(samples =>
    shelfRows(profiles, samples, current, term, prefs.order,
      name => (name === current && currentDraft) || hasRecovery(name))
  ), [profiles, current, currentDraft, term, visible, prefs.order]);
  const both = reports.length > 0 && examples.length > 0;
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
    const names = new Set<string>();
    const duplicates = new Set<string>();
    for (const item of rows) {
      const name = item.description || item.name;
      if (names.has(name)) duplicates.add(name);
      names.add(name);
    }
    return (
      <ReportShelf samples={samples} compact={prefs.compact} count={rows.length} search={term.trim()}
        order={samples ? "opened" : prefs.order} selected={!both || samples === (tour.guiding || showExamples)}>
        {rows.map(p => {
          const active = current === p.name;
          const title = p.description || p.name;
          const display = samples ? title.replace(/（虚构）$/, "") : title;
          const duplicate = duplicates.has(title);
          const cover = covers[p.name]?.title === title ? covers[p.name] : undefined;
          const touched = p.touched;
          const stamp = !samples && prefs.order === "saved" ? touched : Math.max(touched, p.opened);
          const edition = !samples && !duplicate && display.match(/^(.+)（([^（）]{1,16})）$/);
          const draft = p.hasDraft ? "有草稿" : active && unsaved ? "待处理" : "";
          const notGenerated = !samples && generated?.has(p.name) === false;
          const action = p.hasDraft || notGenerated ? "继续编辑" : active ? "继续" : "打开";
          return (
            <div className="report-entry" key={p.name} data-current={active || undefined}>
              <button type="button" className="report-card" data-tour={p.name === stageProfile ? "stage" : undefined} aria-current={active || undefined}
                aria-description={[draft, notGenerated ? "未生成" : "", cover?.headline].filter(Boolean).join(" · ") || undefined}
                onClick={() => tour.guiding ? tour.choose() : onOpen(p.name, p.hasDraft || notGenerated)} aria-label={`${action}${title}（${p.name}）`}>
                {cover ? <StoryPrint name={p.name} ink={cover.color} /> : <BookCover name={p.name} />}
                <span className="report-caption" data-headline={!!cover && !duplicate || undefined}>
                  <strong title={title}>{edition ? edition[1] : display}</strong>
                  <span className="report-id">
                    {draft && <em>{draft}</em>}
                    {notGenerated && <em className="report-unpublished">未生成</em>}
                    {p.hasDraft || notGenerated ? <span className="report-continue">继续编辑</span>
                      : duplicate ? p.name : edition ? edition[2] : cover?.headline}
                    {!!stamp && !duplicate && !cover && !draft && !notGenerated && <time dateTime={new Date(stamp).toISOString()}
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
      </ReportShelf>
    );
  };

  return (
    <div className="reports-home">
      {review && <ReportReviewDialog close={() => setReview(false)} openProfile={name => {setReview(false);onRetry();onOpen(name);}} />}
      <main className="reports-main">
        <header className="reports-intro">
          <h1><span className="sr-only">DAT 报告工作台</span><Wordmark /></h1>
          <Panorama />
          <Input className="report-search" prefix={<SearchOutlined />} allowClear
            placeholder="搜索报告" aria-label="搜索报告" value={term}
            onChange={event => updateSearch(event.target.value)} />
          <div className="report-start">{create}</div>
          <div className="library-tools">
            <ShelfSettings value={prefs} onTour={tour.invite} change={next => { setPrefs(next); saveShelfPreferences(next); }} onSettings={onSettings} />
          </div>
        </header>
        {interruptions.length > 0 && <section className="report-interruptions" aria-label="可处理的中断报告">
          {interruptions.map(job => <div className="report-interrupted" key={job.id}>
            <div>
              <strong>{profiles.find(item => item.name === job.profile)?.description || job.profile}</strong>
              <span>{interruptionText(job)}{!job.canResume && "，无法从断点继续"}</span>
            </div>
            <div className="report-interruption-actions">
              {job.canResume && <Button type="link" size="small" disabled={resumeBusy} onClick={() => onRecover(job, "continue")}>继续生成</Button>}
              <Button size="small" disabled={resumeBusy} onClick={() => onRecover(job, "restart")}>重新开始</Button>
            </div>
          </div>)}
        </section>}
        {current && unsaved && (
          <button type="button" className="report-resume" onClick={() => onOpen(current)}>
            返回「{profiles.find(p => p.name === current)?.description || current}」继续处理草稿或提案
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
          <div className="report-library" data-both={both || undefined}>
            {both && <div className="shelf-switch">
              <button type="button" aria-pressed={!showExamples} onClick={() => setShowExamples(false)}>我的报告 <span>{reports.length}</span></button>
              <button type="button" aria-pressed={showExamples} onClick={() => setShowExamples(true)}>示例报告 <span>{examples.length}</span></button>
            </div>}
            {group(false)}
            {group(true)}
          </div>
        </>}
      </main>
      {visible && tour.step && <StoryTour tour={tour} available={stageAvailable} onNew={onNew} />}
    </div>
  );
}
