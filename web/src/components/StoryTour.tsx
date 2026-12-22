import { useCallback, useEffect, useRef, useState } from "react";
import { Button, Modal, Spin } from "antd";
import { ArrowRightOutlined, DownloadOutlined, SendOutlined } from "@ant-design/icons";
import { fetchModules, fetchPreview } from "../api";
import { rowChildrenOf } from "../blockRows";
import { chartShapePatch } from "../chartCapabilities";
import { firstVisit, question, readProgress, reply, stageDocument, stageMonths, stageProfile, tourKey, type TourState, type TourStep } from "../stageTour";
import { switchWorkspace } from "../switchTemplateMode";
import { NumberDisplayContext } from "../numberDisplayContext";
import { Panorama, Wordmark } from "./ReportArt";
import BlockRenderer from "./BlockRenderer";
import Catalog from "./Catalog";
import PanelDock from "./PanelDock";
import { RightPanel } from "./RightPanel";
import StorySpotlight from "./StorySpotlight";
import "./StoryTour.css";

function remember(value: string) {
  try { localStorage.setItem(tourKey, value); } catch { /* Available for this session only. */ }
}

function workspace(step: TourState | null) {
  if (!step || step === "welcome" || step === "open") return "home";
  return ["module", "ask", "send", "answer"].includes(step) ? "catalog" : "editor";
}

export function useStoryTour(eligible: boolean) {
  const [step, setStep] = useState<TourState | null>(null);
  const [resume, setResume] = useState<TourStep>();
  const pending = useRef(0);
  const offered = useRef(false);
  const invite = () => {
    offered.current = true;
    try { setResume(readProgress(localStorage)); } catch { setResume(undefined); }
    setStep("welcome");
  };
  useEffect(() => {
    if (offered.current || !eligible) return;
    try { if (!firstVisit(localStorage)) return; } catch { return; }
    const timer = window.setTimeout(() => {
      if (offered.current || document.querySelector('.ant-modal-wrap:not([style*="display: none"])')) return;
      offered.current = true;
      remember("offered");
      setStep("welcome");
    }, 550);
    const cancel = () => { clearTimeout(timer); offered.current = true; };
    window.addEventListener("pointerdown", cancel, true);
    window.addEventListener("keydown", cancel, true);
    return () => {
      clearTimeout(timer);
      window.removeEventListener("pointerdown", cancel, true);
      window.removeEventListener("keydown", cancel, true);
    };
  }, [eligible]);
  const go = useCallback((next: TourStep) => {
    const request = ++pending.current;
    void switchWorkspace(workspace(step), workspace(next), () => {
      if (request !== pending.current) return;
      remember(next);
      setStep(next);
    });
  }, [step]);
  const exit = useCallback(() => {
    pending.current++;
    if (step === "welcome" && !resume) remember("skipped");
    setStep(null);
    requestAnimationFrame(() => document.querySelector<HTMLButtonElement>(".library-tools > button")?.focus({ preventScroll: true }));
  }, [step, resume]);
  return { step, resume, invite, go, exit, guiding: !!step && step !== "welcome" && step !== "complete", choose: () => go("read"),
    complete: () => { remember("complete"); setStep("complete"); } };
}

// Load a separate preview. Never change the live editor selection, autosave, chat or run job.
async function readStory(signal: AbortSignal) {
  const [preview, { modules }] = await Promise.all([
    fetchPreview(stageProfile, false, false, true, false, undefined, signal), fetchModules(),
  ]);
  if (preview.profile !== stageProfile || !preview.mock || preview.mock_reason !== "方案自带的虚构数据，不读取外部数据源") {
    throw new Error("白鹭剧院已不再使用内置的虚构数据，请先恢复示例。");
  }
  const section = preview.chapters.flatMap(ch => ch.sections).find(s => s.id === "summary");
  const children = section?.blocks.filter(b => b.type === "row").flatMap(rowChildrenOf) ?? [];
  const sales = children.find(b => b.type === "chart" && b.metric === "stage_volume");
  const occupancy = children.find(b => b.type === "kpi" && b.metric === "stage_quality");
  if (!section || !sales || !occupancy || !modules.some(m => m.name === "monthly_comparison")) {
    throw new Error("未找到示例中的售票图表或月度对比模块。");
  }
  const months = stageMonths(sales, occupancy);
  const series = (shape: "bar" | "line") => ({ ...sales, config: { ...sales.config, ...chartShapePatch(shape, sales.config) } });
  return { section, modules, preview, occupancy, months, bar: series("bar"), line: series("line") };
}

type Story = Awaited<ReturnType<typeof readStory>>;
type Controller = ReturnType<typeof useStoryTour>;

export function StoryTour({ tour, available, onNew }: { tour: Controller; available: boolean; onNew: () => void }) {
  const { step, resume, go, exit } = tour;
  const [story, setStory] = useState<Story>();
  const [problem, setProblem] = useState("");
  const [attempt, retry] = useState(0);
  const [file, setFile] = useState("");
  const needsStory = tour.guiding && available;
  useEffect(() => {
    if (!needsStory) return;
    const controller = new AbortController();
    const { signal } = controller;
    setProblem("");
    void readStory(signal).then(value => {
      if (!signal.aborted) setStory(value);
    }).catch(error => {
      if (!signal.aborted) setProblem(error instanceof Error ? error.message : "无法读取示例报告");
    });
    return () => controller.abort();
  }, [needsStory, attempt]);
  useEffect(() => () => { if (file) URL.revokeObjectURL(file); }, [file]);
  if (!step) return null;
  const modal = { open: true, centered: true, footer: null, width: 420, onCancel: exit, className: "story-modal" };
  if (step === "welcome") return <Modal {...modal} title={<span className="sr-only">欢迎使用 DAT</span>}>
    <Panorama />
    <h2>{resume ? "继续白鹭剧院的故事" : "欢迎使用 DAT"}</h2>
    {available ? <>
      <p>跟着白鹭剧院的票房数据，改一张图，找到一个值得追问的变化，再带走一份报告。</p>
      <small>约 2 分钟　·　内置虚构数据　·　无需配置</small>
      <div className="story-actions">
        <Button type="primary" onClick={() => go(resume ?? "open")}>{resume ? "继续体验" : "开始体验"}<ArrowRightOutlined /></Button>
        {resume && <Button onClick={() => go("open")}>重新开始</Button>}
        <Button type="text" onClick={exit}>我自己探索</Button>
      </div>
    </> : <p>未找到「白鹭剧院演出季票务观察」。恢复内置示例后，可以从首页设置重新开始。</p>}
  </Modal>;
  if (step === "complete") return <Modal {...modal} title="白鹭剧院 · 体验完成">
    <h2>你的票务简报已生成</h2>
    <p>简报包含刚才的折线图、每月票数和上座率。下载后可离线打开，原示例保持不变。</p>
    <div className="story-actions">
      <Button type="primary" icon={<DownloadOutlined />} href={file} download="白鹭剧院票务简报（虚构）.html">下载 HTML</Button>
      <Button onClick={() => { exit(); onNew(); }}>使用自己的数据</Button>
      <Button type="text" onClick={exit}>返回我的报告</Button>
    </div>
  </Modal>;
  if (problem || !available) return <Modal {...modal} title="暂时无法开始体验">
    <p>{problem || "找不到白鹭剧院示例。"}</p>
    <div className="story-actions"><Button onClick={exit}>退出引导</Button>
      {available && <Button type="primary" onClick={() => retry(n => n + 1)}>重试</Button>}
    </div>
  </Modal>;
  if (!story && step !== "open") return <Modal {...modal} title="正在读取白鹭剧院示例"><Spin /></Modal>;
  return <>
    {story && step !== "open" && <StoryWorkspace story={story} step={step} go={go} generate={() => {
      const blob = new Blob([stageDocument(story.months)], { type: "text/html;charset=utf-8" });
      setFile(URL.createObjectURL(blob));
      tour.complete();
    }} />}
    <StorySpotlight id={step} go={go} exit={exit} />
  </>;
}

function StoryWorkspace({ story, step, go, generate }: {
  story: Story; step: TourStep; go: Controller["go"]; generate: () => void;
}) {
  const { section, preview, bar, line, occupancy, modules } = story;
  const catalog = workspace(step) === "catalog";
  const chat = step === "send" || step === "answer";
  const selecting = step === "line";
  const edited = step === "browse" || step === "generate";
  const title = "白鹭剧院演出季票务观察（虚构）";
  const [narrow, setNarrow] = useState(() => innerWidth < 1000);
  useEffect(() => {
    const resize = () => setNarrow(innerWidth < 1000);
    window.addEventListener("resize", resize);
    return () => window.removeEventListener("resize", resize);
  }, []);
  return <NumberDisplayContext.Provider value={preview.numberDisplay ?? undefined}>
    <div className="story-workspace" data-mode={step === "select" || selecting ? "edit" : "read"}>
      <header className="app-header">
        <span className="brand"><Wordmark /></span>
        <nav className="nav-links" aria-label="体验工作区">
          <button disabled className="nav-link">我的报告</button>
          <button className={"nav-link" + (catalog ? "" : " active")} onClick={() => go("generate")}>编辑器</button>
          <button className={"nav-link" + (catalog ? " active" : "")} data-tour="catalog" onClick={() => go("module")}>模块库</button>
        </nav>
        <span className="nav-divider" />
        <div className="header-document"><span className="context-name">{title}</span><small>体验副本</small></div>
        <div className="toolbar-actions">
          {!catalog && <><Button className="toolbar-btn" type="text" data-tour="generate" onClick={generate}>生成报告</Button>
          <Button className="toolbar-btn" type="text" data-tour="edit" onClick={() => go("select")}>{step === "select" || selecting ? "完成编辑" : "编辑模板"}</Button></>}
          <Button className={"toolbar-btn" + (chat ? " is-active" : "")} type="text" onClick={() => go("send")}>AI 对话</Button>
        </div>
      </header>
      <div className="app-body" data-sample-page="" data-pane-overlay={narrow && (chat || selecting) ? "" : undefined}>
        {catalog ? <Catalog modules={modules} status="ready" title={title} profile={stageProfile}
          initialModule={step === "module" ? "" : "monthly_comparison"}
          sections={[section]} fields={[]} savedBlocks={[]} addDisabled="体验副本不写入正式报告"
          onSelectModule={name => { if (name === "monthly_comparison") go("ask"); }} onQuote={() => go("send")}
          onAdd={() => {}} onLocate={() => {}} onRetry={() => {}} /> : <>
          <aside className="pane-outline" aria-label="报告目录"><div className="editor-tabs"><span className="editor-tab active">正文</span></div>
            {preview.chapters.map(ch => <div key={ch.id} className="story-chapter">
              <strong>{ch.title}</strong>{ch.sections.map(s => <div key={s.id} aria-current={s.id === section.id}>{s.title}</div>)}
            </div>)}
          </aside>
          <div className="pane-center" data-report-canvas="">
            <header className="canvas-head"><div className="canvas-eyebrow">{title}</div><h1 className="canvas-title">{section.title}</h1></header>
            <div className="report-sheet">
              <div className="story-figures" data-tour="figures">
                <div role={step === "select" ? "button" : undefined} tabIndex={step === "select" ? 0 : undefined} data-tour="sales" aria-label="每月售票量图表" className="block-card"
                  onKeyDown={e => { if (step === "select" && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); go("line"); } }}
                  onClick={step === "select" ? () => go("line") : undefined}>
                  <BlockRenderer theme={preview.theme} block={edited ? line : bar} />
                </div>
                <div className="block-card"><BlockRenderer theme={preview.theme} block={occupancy} /></div>
              </div>
              <p>五月售票 5,680 张，六月售票 4,820 张。同期上座率从 79% 升到 88%。</p>
            </div>
          </div>
        </>}
        <PanelDock split={!narrow && (selecting || chat)} overlay={narrow}>
          {selecting && <RightPanel onClose={() => go("select")} activeTab="inspector">
            <h3>每月售票量（张）</h3><p>图表类型</p>
            <div className="story-shapes"><Button aria-pressed="true">柱状</Button><Button data-tour="line" onClick={() => go("browse")}>折线</Button></div>
          </RightPanel>}
          {chat && <RightPanel onClose={() => go("ask")} activeTab="chat" footer={<div className="chat-input-wrap" data-tour="question">
            <p>{step === "send" ? question : "体验对话已完成"}</p>
            <div className="chat-input-bar"><small>示例对话 · 不调用模型</small><span className="chat-input-space" />
              <Button type="text" disabled={step !== "send"} aria-label="发送示例问题" icon={<SendOutlined />} onClick={() => go("answer")} />
            </div></div>}>
            <div className="chat-list"><small>引用模块 · 月度对比</small>
              {step === "answer" && <><div className="chat-msg chat-msg-user"><div className="chat-bubble">{question}</div></div>
                <div className="chat-bubble" data-tour="reply"><strong>示例回复</strong><p>{reply}</p></div></>}
            </div>
          </RightPanel>}
        </PanelDock>
      </div>
    </div>
  </NumberDisplayContext.Provider>;
}
