import "./ChatPanel.css";
import { ScrollCue } from "../components/ScrollCue";
import React, { lazy, Suspense, useEffect, useRef, useState } from "react";
import { humanError } from "../api";
import { Button, Checkbox, Dropdown, Tooltip, message } from "antd";
import {
  AppstoreOutlined, BarChartOutlined, FileTextOutlined, TableOutlined, ToolOutlined, PushpinOutlined, PushpinFilled, MessageOutlined, ArrowRightOutlined, AimOutlined, CloseOutlined,
  LoadingOutlined,
  SendOutlined,
  StopOutlined,
} from "@ant-design/icons";
import { RightPanel } from "../components/RightPanel";
import type { ChatMessage } from "./types";
import { noticeText, type ChatNotice } from "./notices";
import { ChangeDiff } from "../components/PendingChanges";
import type { PendingChange, Receipt } from "../useDraftOps";
import type { ChatStep } from "./state";
import { replyStatus, replyWarnings } from "./receipts";
import { retryRequest } from "./task";
import { ReferencePicker, type ScopeItem } from "./ReferencePicker";

const CHAT_INPUT_MIN = 37;
const CHAT_INPUT_MAX = 240;

const ChatMarkdown = lazy(() => import("./ChatMarkdown").then(m => ({ default: m.ChatMarkdown })));

interface Props {
  messages: ChatMessage[];
  queue: { steering: string[]; followUp: string[] };
  delivered: string[];
  settled: boolean;
  notices?: ChatNotice[];
  enqueue: (action: "steer" | "followUp" | "clear", text: string) => Promise<{ok: boolean}>;
  operation: "generate" | "import" | "save" | null;
  onOperation: (proceed: boolean) => void;
  savedDraft: React.RefObject<{ text: string; resuming: boolean; scroll?: number }>;
  draftSeed?: { text: string; nonce: number };
  onSend: (text: string, target?: string, resuming?: boolean, trialId?: string) => boolean;
  onRetryTrial?: (message: ChatMessage) => void;
  trial: { id: string; metric: string } | null;
  reference: string;
  options: ScopeItem[];
  onReturn: () => void;
  hasProfile: boolean;
  onReference: (value: string) => void;
  invalidReference: boolean;
  onReset: () => void;
  onStop?: () => void;
  onCompact: () => void;
  compacting: boolean;
  compactFeedback: string;
  busy?: boolean;
  steps?: ChatStep[];
  receipts: Receipt[];
  pending: PendingChange[];
  undoableIds: string[];
  onAccept: (id: string) => void;
  onReject: (id: string) => void;
  onUndo: (id: string) => void;
  focusLabel: string;
  onSeedUsed: () => void;
  onLocate?: () => void;
  onModelSettings: () => void;
  pinned?: boolean;
  floating: boolean;
  overlay: boolean;
  onPin: () => void;
  onClose: () => void;
  rightTabs?: import("../components/RightPanel").RightPanelTab[];
  onRightTabChange?: (key: string) => void;
}

const HINTS = [
  "帮我新建一个小节",
  "给这一节加一个表格块",
  "检查一下指标计划",
  "这个指标需要什么参数？",
  "这一节为什么是空的？",
  "报告里有哪些章节？",
];

function trialReceiptText(receipt: NonNullable<ChatMessage["trialReceipt"]>) {
  if (receipt.status === "pending") return "试跑摘要待服务端核验";
  if (receipt.status === "attached") return "已附试跑摘要 · 服务端已核验";
  if (receipt.status === "not_sent") return "本轮请求未发送成功，试跑摘要未附";
  if (receipt.status === "unconfirmed") return "本轮回复未确认完成，试跑摘要未附";
  if (receipt.reason === "expired") return "本轮未附 · 试跑摘要已过期";
  if (receipt.reason === "stale") return "本轮未附 · 统计条件或方案已变化";
  if (receipt.reason === "mismatch") return "本轮未附 · 试跑摘要与当前选区不匹配";
  if (receipt.reason === "invalid") return "本轮未附 · 试跑摘要引用无效";
  return "本轮未附 · 试跑摘要不可用";
}

const BOTTOM_THRESHOLD = 80;

function ReplyMeta({ message }: { message: ChatMessage }) {
  const outcome = replyStatus(message);
  const warnings = replyWarnings(message);
  if (!message.model && !message.thinkingLevel && !warnings.length && !outcome) return null;
  return (
    <div className="chat-msg-meta">
      {outcome && !message.historical && <span className="chat-msg-outcome">{outcome}</span>}
      {(message.model || message.thinkingLevel || (message.historical && outcome)) && (
        <details className="reply-details">
          <summary>回复详情</summary>
          {message.historical && outcome && <span>{outcome}</span>}
          {message.model && <span>模型 · {message.model}</span>}
          <span>{!message.thinkingLevel ? "模型默认档位" : message.thinkingLevel === "off" ? "思考已关闭" : `思考档位 · ${message.thinkingLevel}`}</span>
        </details>
      )}
      {warnings.map(text => (
        <span key={text} className="chat-msg-meta-tag chat-msg-meta-warn">{text}</span>
      ))}
    </div>
  );
}

export function ChatPanel({
  messages,
  savedDraft, draftSeed, operation, onOperation, queue, delivered, settled, notices = [], enqueue,
  onSend, reference, options, onReference, invalidReference, onReturn, hasProfile,
  onRetryTrial,
  onReset,
  onStop, onCompact, compacting, compactFeedback,
  busy = false,
  steps = [], receipts, pending, undoableIds, trial,
  onAccept, onReject, onUndo, focusLabel, onSeedUsed, pinned, onPin, onLocate, onModelSettings,
  onClose, floating, overlay,
  rightTabs,
  onRightTabChange,
}: Props) {
  const [draft, setDraft] = useState(() => savedDraft.current.text);
  const [shareTrial, setShareTrial] = useState(false);
  const [showFocus, setShowFocus] = useState(false);
  const adjustButton = useRef<HTMLButtonElement | HTMLAnchorElement>(null);
  const designing = reference === "plan";
  const pinnedScope = options.find(item => item.value === reference);
  const scopeIcon = pinnedScope?.kind === "module" ? <AppstoreOutlined/> :
    pinnedScope?.kind === "section" ? <FileTextOutlined/> :
    pinnedScope?.kind === "metric" ? <BarChartOutlined/> : <TableOutlined/>;
  const adjust = () => setShowFocus(true);
  const focusInput = () => requestAnimationFrame(() => taRef.current?.focus({preventScroll:true}));
  const closePicker = () => {
    setShowFocus(false);
    requestAnimationFrame(() => adjustButton.current?.focus({ preventScroll: true }));
  };
  useEffect(() => { setShareTrial(false); }, [trial?.id, reference]);
  const onDraftChange = (text: string) => {
    savedDraft.current.text = text;
    if (!text.trim()) savedDraft.current.resuming = false;
    setDraft(text);
  };
  useEffect(() => {
    if (!draftSeed?.nonce) return;
    onDraftChange(draftSeed.text);
    onSeedUsed();
    taRef.current?.focus({ preventScroll: true });
  }, [draftSeed?.nonce]);
  const [queueBusy, setQueueBusy] = useState(false);
  const queueMessage = async (action: "steer" | "followUp" | "clear") => {
    if (queueBusy || !busy || settled) return;
    setQueueBusy(true);
    try {
      await enqueue(action, draft.trim());
      if (action !== "clear" && savedDraft.current.text === draft) onDraftChange("");
      if (action === "clear") message.info("已清空尚未投递的消息");
    } catch (e) {
      message.warning(humanError(e));
    } finally {
      setQueueBusy(false);
    }
  };
  const listRef = useRef<HTMLDivElement>(null);
  const taRef = useRef<HTMLTextAreaElement>(null);
  const stickRef = useRef(savedDraft.current.scroll === undefined);

  const manualHeightRef = useRef<number | null>(null);

  useEffect(() => {
    const ta = taRef.current;
    if (!ta) return;
    if (manualHeightRef.current !== null) {
      ta.style.height = `${manualHeightRef.current}px`;
      return;
    }
    ta.style.height = "auto";
    ta.style.height = `${Math.min(ta.scrollHeight, CHAT_INPUT_MAX)}px`;
  }, [draft]);

  useEffect(() => {
    const ta = taRef.current;
    if (!ta) return;
    const remember = () => {
      const h = ta.offsetHeight;
      manualHeightRef.current =
        h >= CHAT_INPUT_MAX - 1 ? CHAT_INPUT_MAX : h > CHAT_INPUT_MIN ? h : null;
    };
    ta.addEventListener("mouseup", remember);
    return () => ta.removeEventListener("mouseup", remember);
  }, []);

  const scrollToBottom = () => {
    const el = listRef.current;
    if (!el) return;
    el.scrollTop = el.scrollHeight;
  };

  const handleScroll = () => {
    const el = listRef.current;
    if (!el) return;
    const distance = el.scrollHeight - el.scrollTop - el.clientHeight;
    stickRef.current = distance < BOTTOM_THRESHOLD;
    savedDraft.current.scroll = stickRef.current ? undefined : el.scrollTop;
  };

  useEffect(() => {
    if (stickRef.current) scrollToBottom();
  }, [messages, steps]);

  useEffect(() => {
    const list = listRef.current;
    if (!list) return;
    stickRef.current = savedDraft.current.scroll === undefined;
    if (stickRef.current) scrollToBottom();
    else list.scrollTop = savedDraft.current.scroll ?? 0;
    const observer = new ResizeObserver(() => {
      if (stickRef.current) scrollToBottom();
    });
    observer.observe(list);
    return () => observer.disconnect();
  }, []);

  const canSend = draft.trim().length > 0 && !busy && !invalidReference;
  const interrupted = ["stopped", "error"].includes(messages[messages.length - 1]?.status ?? "")
    ? messages[messages.length - 2] : undefined;
  const resume = () => {
    if (interrupted?.role !== "user" || draft.trim()) return;
    onReference(interrupted.reference ?? "none");
    savedDraft.current.resuming = true;
    const prefix = "请先核对当前草稿和操作回执，只继续尚未完成的部分，避免重复创建。原需求：";
    onDraftChange(interrupted.content.startsWith(prefix) ? interrupted.content : prefix + interrupted.content);
    taRef.current?.focus();
  };
  const retry = () => {
    const request = retryRequest(interrupted, busy);
    if (!request) return;
    onReference(request.reference);
    onSend(request.text, request.reference, true);
  };

  const send = () => {
    if (!canSend) return;
    const text = draft.trim();
    if (!onSend(text, reference, savedDraft.current.resuming, shareTrial ? trial?.id : undefined)) return;
    setShareTrial(false);
    onDraftChange("");
    manualHeightRef.current = null;
    if (stickRef.current) {
      requestAnimationFrame(scrollToBottom);
    }
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key !== "Enter" || e.shiftKey) return;
    if (e.nativeEvent.isComposing) return;
    e.preventDefault();
    send();
  };

  const byId = new Map(receipts.map(item => [item.id, item]));
  const waiting = new Map(pending.map(item => [item.id, item]));
  const renderReview = (step: ChatStep) => {
    const id = step.operationId;
    if (!id) return null;
    const receipt = byId.get(id);
    if (!receipt) return null;
    const item = waiting.get(id);
    const label = item?.summary || receipt.title || step.summary || step.target || receipt.targetId;
    const canUndo = receipt.status === "已应用" && id === undoableIds[0];
    return (
      <div key={id} className="chat-review" data-operation-id={id}>
        <div key={receipt.status} className="chat-review-state" role="status" data-receipt={receipt.status}>{receipt.status === "已应用" ? "已应用 · 未保存" : receipt.status}</div>
        <div className="pending-summary">{label}</div>
        {item && <>
          <ChangeDiff item={item} />
          <div className="pending-actions">
            <Button size="small" type="primary" aria-label={`接受提案 ${label}`}
              danger={item.kind === "deleteChapter" || item.kind === "deleteSection"}
              onClick={() => onAccept(id)}>接受</Button>
            <Button size="small" aria-label={`拒绝提案 ${label}`} onClick={() => onReject(id)}>拒绝</Button>
          </div>
        </>}
        {canUndo && <Button size="small" onClick={() => onUndo(id)}>
          {undoableIds.length > 1 ? `撤销这批 ${undoableIds.length} 项` : "撤销接受"}
        </Button>}
      </div>
    );
  };

  const renderStep = (step: ChatStep, count = 1, repeats = 0) => {
    const receipt = step.operationId ? byId.get(step.operationId) : undefined;
    const label = receipt ? receipt.status : ({
      running: "进行中", stopped: "已停止", done: "已完成", failed: "失败",
    })[step.state];
    return (
      <li key={step.stepId} data-step-id={step.stepId} data-operation-id={step.operationId}
        className={`chat-step is-${step.state}`}>
        <span className="chat-step-tool">{step.tool === "list_modules" ? "查询模块目录" : step.tool === "request_operation" ? "请求人工核对" : step.tool === "extend_profile_plan" ? "校验补充方案"
          : step.tool === "preview_profile_plan" ? "校验新方案草稿" : step.tool}</span>
        {count > 1 && <span className="chat-step-note">{count} 次请求{repeats > 0 && ` · ${repeats} 次重复`}</span>}
        <span className="chat-step-note">{label}{step.stage ? ` · ${step.summary || step.stage}` : ""}{step.ms != null && ` · ${step.ms} ms`}</span>
        {(step.target || receipt) && <span className="chat-target">
          {[step.target, receipt?.title, receipt?.targetId].filter(Boolean).join(" · ")}
        </span>}
        {!step.stage && step.summary && <span className="chat-target">{step.summary}</span>}
        {step.state === "failed" && <span className="chat-target">{step.error || "工具未正常完成"}</span>}
      </li>
    );
  };

  const renderSteps = (list: ChatStep[]) => {
    const groups: {step: ChatStep; count: number; repeats: number}[] = [];
    for (const step of list) {
      const last = groups[groups.length - 1];
      const repeat = step.summary === "相同条件，已复用本轮目录" ? 1 : 0;
      if (step.tool === "list_modules" && last?.step.tool === step.tool &&
          !["failed","stopped"].includes(step.state) && !["failed","stopped"].includes(last.step.state)) {
        last.count++;
        last.repeats += repeat;
        if (step.state === "running" || last.step.state !== "running") last.step = step;
      } else groups.push({step,count:1,repeats:repeat});
    }
    return groups.map(group => renderStep(group.step, group.count, group.repeats));
  };

  return (
    <RightPanel
      onClose={onClose}
      tabs={rightTabs}
      activeTab="chat"
      onTabChange={onRightTabChange}
      floating={floating}
      overlay={overlay}
      clear={{scope:designing?"本次设计对话":"当前报告对话",disabled:busy || (!messages.length && !draft),run:onReset}}
      actions={<>
        {pinned !== undefined && <Tooltip title={pinned ? "改为临时浮窗" : "固定到右侧"}>
          <Button size="small" type="text" aria-label={pinned ? "改为临时浮窗" : "固定到右侧"}
            aria-pressed={pinned} icon={pinned ? <PushpinFilled /> : <PushpinOutlined />} onClick={onPin} />
        </Tooltip>}
      </>}
      footer={
        <div className="chat-input-wrap">
          {!designing && (pinnedScope || invalidReference) && <div className="chat-pin">
            <Tooltip title={invalidReference ? "重新选择引用" : focusLabel} trigger={["hover","focus"]}>
              <button type="button" className="chat-pin-name" disabled={busy && !onLocate}
                onClick={invalidReference || !onLocate ? adjust : onLocate}>
                {scopeIcon}<span>{invalidReference ? "引用已失效，请重新选择" : pinnedScope?.name}</span>
              </button>
            </Tooltip>
            <button type="button" disabled={busy} aria-label="取消引用"
              onClick={()=>{onReference("none");focusInput()}}><CloseOutlined/></button>
          </div>}
          {trial && (
            <Checkbox checked={shareTrial} disabled={busy} onChange={e => setShareTrial(e.target.checked)}>
              本轮引用当前指标的试跑摘要（发送时固定目标，由服务端核验）
            </Checkbox>
          )}
          {trial && shareTrial && (
            <div className="chat-trial-pending" role="status">已选试跑摘要 · 尚未发送，等待服务端核验</div>
          )}
          {showFocus && <ReferencePicker reference={reference} items={options} onCancel={closePicker}
            onApply={value => { onReference(value); setShowFocus(false); focusInput(); }} />}
          {operation && <div className="operation-proposal">
            <strong>等待你核对 · 尚未执行</strong>
            <div>{operation === "generate" ? "按当前方案生成新报告，可能调用模型。" :
              operation === "import" ? "请亲自选择文件，核对列映射和目标索引。" : "将已接受的更改写入当前方案。"}</div>
            <Button type="primary" size="small" disabled={busy} onClick={() => onOperation(true)}>
              {operation === "generate" ? "核对生成报告" : operation === "import" ? "选择导入文件" : "核对保存"}
            </Button>
            <Button size="small" onClick={() => onOperation(false)}>拒绝操作</Button>
          </div>}
          {interrupted && !busy && !draft.trim() && (
            <Button type="link" size="small" onClick={resume}>继续上次任务并补充条件</Button>
          )}
        {busy && <div className="chat-queue">
          {queue.steering.map((text, i) => <div key={"s"+i}>待补充 · {text}</div>)}
          {queue.followUp.map((text, i) => <div key={"f"+i}>待追问 · {text}</div>)}
          {delivered.map((text, i) => <div key={"d"+i}>已投递 · {text}</div>)}
          {queue.steering.length + queue.followUp.length > 0 &&
            <Button size="small" type="link" disabled={queueBusy || settled} onClick={() => void queueMessage("clear")}>清空未投递消息</Button>}
        </div>}
        <textarea
          ref={taRef}
          className="chat-input"
          value={draft}
          aria-label="对话输入"
          placeholder={busy ? "补充条件或排队追问" : designing ? "描述报告需求或要补充的内容" : "询问报告或描述想做的修改"}
          onChange={(e) => onDraftChange(e.target.value)}
          onKeyDown={handleKeyDown}
          rows={1}
        />
        <div className="chat-input-bar">
          {!designing && <Tooltip trigger={["hover","focus"]} title={
            reference === "none" ? "未引用选区 · 调整 AI 视野" : "调整 AI 视野 · " + focusLabel}>
            <Button size="small" type="text" ref={adjustButton} aria-label="调整 AI 视野" aria-haspopup="dialog"
              aria-expanded={showFocus} aria-pressed={reference !== "none"}
              disabled={busy} onClick={adjust} icon={<AimOutlined/>}/>
          </Tooltip>}
          <Dropdown trigger={["click"]} placement="topLeft" menu={{items:[
            {key:"model",label:"模型与思考档位",onClick:onModelSettings},
            ...(!designing ? [{key:"compact",label:"压缩较早的对话",
              disabled:busy || !messages.some(m => m.role === "assistant" && m.status === "ok"),onClick:onCompact}] : []),
            ...(!designing && reference !== "none" ? [{key:"stop",label:"取消引用并停止跟随",disabled:busy,
              onClick:()=>{onReference("none");focusInput()}}] : []),
            ...(!designing && reference !== "auto" ? [{key:"auto",label:"跟随当前选区",disabled:busy,
              onClick:()=>{onReference("auto");focusInput()}}] : []),
            ...(onLocate && !invalidReference ? [{key:"locate", label:"回到引用位置", onClick:onLocate}] : []),
          ]}}>
            <Button size="small" type="text" aria-label="对话工具" aria-haspopup="menu" icon={<ToolOutlined/>}/>
          </Dropdown>
          <span className="chat-input-space"/>
          {busy && onStop ? (
            <>
              {!compacting && <>
                <Button size="small" disabled={!draft.trim() || queueBusy || settled} onClick={() => void queueMessage("steer")}>中途补充</Button>
                <Button size="small" disabled={!draft.trim() || queueBusy || settled} onClick={() => void queueMessage("followUp")}>排队追问</Button>
              </>}
              <Button size="small" danger icon={<StopOutlined />} disabled={settled} onClick={onStop}>停止</Button>
            </>
          ) : (
            <Tooltip title="Enter 发送，Shift + Enter 换行" trigger={["hover","focus"]}>
            <Button
              type="primary"
              size="small"
              aria-label="发送"
              icon={<SendOutlined />}
              onClick={send}
              disabled={!canSend}
              loading={busy}
            />
            </Tooltip>
          )}
        </div>
        </div>
      }
    >
      {designing && <div className="chat-context-bar is-design">
        <strong>正在设计新报告</strong>
        <button type="button" onClick={onReturn} disabled={busy}>
          {hasProfile ? "返回当前方案" : "返回我的报告"}
        </button>
      </div>}
      <div className="chat-list" aria-label="对话记录" role="region" ref={listRef} onScroll={handleScroll}>
        {messages.length === 0 ? (
          <div className="chat-empty">
            {designing ? <div className="design-intro">
              <strong>{focusLabel}</strong>
              <p>说说数据来自哪里、希望回答什么问题。先审阅草稿，确认后再创建方案。</p>
            </div> : <div className="chat-welcome">
              <MessageOutlined />
              <strong>想怎样调整报告？</strong>
            </div>}
            <div className="chat-hints">
              {(reference === "plan" ? [
                "设计一份图书馆月报，按借阅记录数统计各分馆的借阅量",
                "请先列出还需要我确认的统计口径",
              ] : HINTS).map((h) => (
                <button
                  key={h}
                  type="button"
                  className="chat-hint"
                  onClick={() => {
                    onDraftChange(h);
                    taRef.current?.focus();
                  }}
                >
                  {h}<ArrowRightOutlined />
                </button>
              ))}
            </div>
          </div>
        ) : (
          messages.map((m) => (
            <div
              key={m.id}
              className={
                "chat-msg chat-msg-" +
                m.role +
                (m.status === "error" ? " chat-msg-error" : "")
              }
            >
              <div className="chat-bubble">
                {m.role === "assistant" ? (
                  <>
                    {m.supplements?.map((text, i) => <div key={i} className="chat-reference-label">已投递 · {text}</div>)}
                    {m.notices?.map((notice, i) => (
                      <div key={i} className={`chat-notice is-${notice.kind}-${notice.state}`} role="status">
                        {noticeText(notice)}
                      </div>
                    ))}
                    <Suspense fallback={<div className="chat-user-text">{m.content}</div>}>
                      <ChatMarkdown text={m.content} pending={m.status === "pending"} />
                    </Suspense>
                  </>
                ) : (
                  <div className="chat-user-text">
                    {m.referenceLabel && <div className="chat-reference-label">{m.referenceLabel}</div>}
                    {m.trialReceipt && (
                      <div className={`chat-trial-receipt is-${m.trialReceipt.status}`} role="status">
                        <span>{trialReceiptText(m.trialReceipt)}</span>
                        {m.trialReceipt.status === "not_attached" && onRetryTrial && (
                          <button type="button" onClick={() => onRetryTrial(m)}>重新试跑</button>
                        )}
                      </div>
                    )}
                    {m.content}
                  </div>
                )}
                {m.role === "assistant" && m.steps?.map(renderReview)}
                {m.steps?.length ? (
                  <details className="chat-msg-steps">
                    <summary>
                      工具步骤 · {m.steps.length} 次
                      {m.steps.some((s) => s.state === "failed") ? "（含失败）" : ""}
                    </summary>
                    <ul className="chat-steps">
                      {renderSteps(m.steps)}
                    </ul>
                  </details>
                ) : null}
                <ReplyMeta message={m} />
                {m.status === "error" && (
                  <div className="chat-msg-error-tag">
                    出错了
                    {m === messages[messages.length - 1] && interrupted?.role === "user" && (
                      <Button
                        type="link"
                        size="small"
                        className="chat-retry"
                        disabled={busy}
                        onClick={retry}
                      >
                        重试
                      </Button>
                    )}
                  </div>
                )}
                {m.status === "stopped" && (
                  <div className="chat-msg-stopped-tag">已停止</div>
                )}
              </div>
            </div>
          ))
        )}
        {!!compactFeedback && <p className="chat-notice" role="status">{compactFeedback}</p>}
        {(steps.length > 0 || busy) && (
          <div className="chat-msg chat-msg-assistant">
            <div className="chat-bubble chat-typing">
              {notices.map((notice, i) => (
                <div key={i} className={`chat-notice is-${notice.kind}-${notice.state}`} role="status">
                  {noticeText(notice)}
                </div>
              ))}
              {steps.length ? (
                <ul className="chat-steps">
                  {renderSteps(steps)}
                </ul>
              ) : (
                <>
                  <LoadingOutlined /> {compacting ? "压缩较早的对话…" : "正在想…"}
                </>
              )}
            </div>
          </div>
        )}
      </div>
      <ScrollCue target={listRef} />
    </RightPanel>
  );
}
