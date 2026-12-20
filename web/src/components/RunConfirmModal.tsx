import { hasLedgerRoute } from "../blockTransfer";
import { useEffect, useMemo, useState } from "react";
import { Alert, Button, Modal, Tag } from "antd";
import type { MetricCheck, ProfileDetail, SourceCheck } from "../api";
import { runScope } from "../runScope";
import { fetchedAtLabel, sourceLabel } from "./ProfileSourceInfo";
import GenerationWork from "./GenerationWork";
import ReadingDeliveryChecks, {type ArchiveDeliveryRoute, type DeliveryLocation} from "./ReadingDeliveryChecks";

export interface RunConfirmProps {
  open: boolean;
  profile: string;
  detail: ProfileDetail | null;
  source: SourceCheck | null;
  fetchedAt?: string | null;
  checkError: string;
  onRetry: () => void;
  onSaveReportMonth: (month: string, revision: string) => Promise<void>;
  metrics: MetricCheck | null;
  useSaved: boolean;
  onUseSaved: (use: boolean) => void;
  changed: string[];
  blockedReason: string;
  submitting: boolean;
  onCancel: () => void;
  onConfirm: () => void;
  onOpenOutputSettings?: () => void;
  onOpenHistory?: () => void;
  onOpenBatch?: () => void;
  deliveryRoute:ArchiveDeliveryRoute;
  deliveryItem?:string;
  deliveryShowResolved?:boolean;
  onLocateDelivery?:(value:DeliveryLocation)=>void;
}

function pick(data: Record<string, unknown> | null | undefined, key: string): string {
  const value = data?.[key];
  if (value == null) return "";
  if (Array.isArray(value)) return value.join(", ");
  return String(value);
}

function duration(seconds: number): string {
  if (seconds < 60) return `${seconds} 秒`;
  const minutes = Math.floor(seconds / 60);
  const remainder = seconds % 60;
  return remainder ? `${minutes} 分 ${remainder} 秒` : `${minutes} 分钟`;
}

function timingLabel(stats: SourceCheck): string {
  if (stats.estimatedSeconds == null) return "暂无同方案的成功记录";
  const samples = stats.timingSamples ?? 0;
  const bounds = stats.timingRangeSeconds;
  if (samples > 1 && bounds && bounds[0] < bounds[1]) {
    const [lo, hi] = bounds;
    const span = hi < 60 ? `${lo}–${hi} 秒`
      : lo >= 60 && lo % 60 === 0 && hi % 60 === 0 ? `${lo / 60}–${hi / 60} 分钟`
      : `${duration(lo)}–${duration(hi)}`;
    return `约 ${span}（最近 ${samples} 次实测范围）`;
  }
  return `约 ${duration(stats.estimatedSeconds)}${samples === 1 ? "（参考最近 1 次成功运行）"
    : samples ? `（最近 ${samples} 次的中位数）` : ""}`;
}

export default function RunConfirmModal({
  open, profile, detail, source, fetchedAt, metrics, changed, useSaved, onUseSaved, blockedReason, submitting, onCancel, onConfirm, checkError, onRetry, onSaveReportMonth,
  onOpenOutputSettings, onOpenBatch, onOpenHistory, deliveryRoute, deliveryItem, deliveryShowResolved, onLocateDelivery,
}: RunConfirmProps) {
  const data = useMemo(() => {
    const parts = detail?.parts as Record<string, Record<string, unknown> | null> | undefined;
    return parts?.data ?? null;
  }, [detail]);

  const title = useMemo(() => {
    const parts = detail?.parts as Record<string, Record<string, unknown> | null> | undefined;
    const report = parts?.report;
    const t = report?.title;
    if (typeof t !== "string" || !t.trim()) return profile;
    if (!t.includes("{report_period}")) return t;
    const period = source?.profile === profile && source.reportPeriod;
    return t.split("{report_period}").join(period || "").trim() +
      (period ? "" : "（报告期以生成结果为准）");
  }, [detail, profile, source]);

  const indexPath = pick(data, "es_index");
  const adapter = pick(data, "adapter");
  const targetMonth = pick(data, "target_month");
  const [selectedMonth, setSelectedMonth] = useState("");
  const [switchingMonth, setSwitchingMonth] = useState(false);
  const [monthError, setMonthError] = useState("");
  useEffect(() => {
    setSelectedMonth(targetMonth);
    setMonthError("");
  }, [open, profile, targetMonth, detail?.revision]);
  const months = source?.profile === profile ? source.reportMonths : undefined;
  const latest = months?.[months.length - 1];
  const switching = selectedMonth !== targetMonth && !!selectedMonth;
  const openMonth = async () => {
    if (!detail || !months?.includes(selectedMonth) || switchingMonth) return;
    setSwitchingMonth(true);
    setMonthError("");
    try { await onSaveReportMonth(selectedMonth, detail.revision); }
    catch (error) { setMonthError(error instanceof Error ? error.message : "保存本期失败，请重新核对"); }
    finally { setSwitchingMonth(false); }
  };

  const monthField = pick(data, "month_field") || "data_month";
  const loaded = detail !== null;
  const checking = !loaded || !source || source.profile !== profile;
  const issue = checkError || (checking ? ""
    : source.dataset && !source.dataset.version ? "本地数据集尚无记录，请在「数据来源」中选择「导入数据」"
    : source.dataset && source.dataset.version !== detail?.dataset?.version ? "本地数据已更新，请重新检查"
    : !source.reachable ? "连接不到数据源，请检查 Elasticsearch 服务"
    : source.indexExists === false ? "索引不存在，请在「数据来源」中选择「导入数据」"
    : source.index && source.indexExists === null ? "索引状态未知，请检查连接和访问权限"
    : "");

  const outputs = useMemo(() => {
    const parts = detail?.parts as Record<string, Record<string, unknown> | null> | undefined;
    const files = parts?.report?.outputs as Record<string, unknown[]> | undefined;
    const render = parts?.render;
    const out: string[] = [];
    if (files?.markdown?.length) out.push("Markdown");
    if (files?.html?.length) out.push("HTML");
    if (files?.docx?.length) out.push("Word");
    type Sheet = Record<string, unknown> & { blocks?: Sheet[]; ledger_sheet?: string; metric?: string };
    const templates = render?.content_templates as { sections?: Record<string, { blocks?: Sheet[] }> } | undefined;
    if (Object.keys(render?.ledgers ?? {}).length || Object.values(templates?.sections ?? {}).some(
      section => Array.isArray(section?.blocks) && section.blocks.filter(b => b?.delivery_mode !== "hidden").flatMap(b => Array.isArray(b?.blocks) ? b.blocks : [b]).some(b => !!b && hasLedgerRoute(b) && b.ledger_sheet && b.metric)
    )) out.push("Excel 台账");
    return out;
  }, [detail]);

  const hasWordRows = useMemo(() => {
    if (!outputs.includes("Word")) return false;
    const render = detail?.parts?.render as {content_templates?: {sections?: Record<string,{blocks?: {type?: string}[]}>}} | undefined;
    return Object.values(render?.content_templates?.sections ?? {}).some(
      section => Array.isArray(section?.blocks) && section.blocks.some(block => block?.type === "row")
    );
  }, [detail, outputs]);

  const originBlocked=deliveryRoute.kind!=="ordinary";
  const checkStatus = metrics?.status;
  const metricBlocked = checkStatus === "blocked" && (!changed.length || useSaved);
  const blocked = checking || !metrics || metricBlocked || detail?.name!==profile || originBlocked || Boolean(issue || blockedReason) || submitting || switchingMonth || switching;
  const findings = metrics?.findings ?? [];
  const warningCount = findings.filter(f => f.severity !== "info").length;
  const story = profile.startsWith("mock_story_") && source?.reportPeriod?.endsWith("内置虚构数据");
  const stats = source?.profile === profile ? source : null;
  const scope = runScope(targetMonth, stats?.matchedRows, detail?.parts.metrics?.metrics, !!stats?.dataset);
  const prevent = issue || (originBlocked && (deliveryRoute.kind==="error"?deliveryRoute.message:"正在核对归档关系")) || (!submitting && blockedReason);
  if(open && deliveryRoute.kind==="archive"){
    return <Modal open title="正式交付检查" onCancel={onCancel} focusTriggerAfterClose={false} footer={null} width={850} destroyOnHidden>
      {changed.length>0 && <Alert showIcon type="warning" title="尚有未保存的编辑"
        description="提交正式复查前请先返回编辑器保存。未保存内容不会进入成品。" />}
      {changed.length===0 && <ReadingDeliveryChecks key={deliveryRoute.draft} draft={deliveryRoute.draft} expectedProfile={profile}
        initialItem={deliveryItem} initialShowResolved={deliveryShowResolved} onLocate={onLocateDelivery} onOpenCheckedBatch={onOpenBatch} close={onCancel} closeLabel="返回编辑器" />}
      {onOpenHistory&&<Button type="link" onClick={onOpenHistory}>查看历史原件</Button>}
    </Modal>;
  }
  return (
    <Modal
      open={open}
      title="生成报告"
      onCancel={submitting ? undefined : onCancel}
      closable={!submitting}
      focusTriggerAfterClose={!deliveryItem}
      mask={{ closable: !submitting }}
      width={540}
      destroyOnHidden
      footer={[
        ...(onOpenHistory ? [<Button key="history" type="link" disabled={submitting} onClick={onOpenHistory}>查看历史成品</Button>] : []),
        ...(onOpenBatch ? [<Button key="batch" disabled={submitting} onClick={onOpenBatch}>批量报告</Button>] : []),
        <Button key="cancel" onClick={onCancel} disabled={submitting}>取消</Button>,
        <Button key="run" type="primary" loading={submitting} disabled={blocked}
          onClick={() => { if (!blocked) onConfirm(); }}>
          {useSaved ? "使用已保存版本生成" : changed.length ? "先保存并重新核对" : "确认运行"}
        </Button>,
      ]}
    >
      <div className="run-confirm">
        <h3 className="run-report-title">{title}</h3>
        <dl className="run-confirm-list">
          <dt>数据源</dt>
          <dd>
            {issue ? <span className="run-confirm-bad">{issue}</span> : checking
              ? "正在核对方案和数据源…"
              : <span className="run-confirm-ok">{source ? sourceLabel(source, !!story) : "已就绪"}</span>}
            {issue && <Button type="link" size="small" disabled={submitting} onClick={onRetry}>重新检查</Button>}
          </dd>
          {stats && !issue && <>
            {!story && <><dt>最近成功取数</dt><dd>{fetchedAtLabel(fetchedAt)}</dd></>}
            <dt>默认范围</dt>
            <dd>
              {story ? "按示例中标注的统计期间生成" : <>{scope.range} · <strong>{scope.count}</strong></>}
              {scope.note && <div>{scope.note}</div>}
            </dd>
            {!story && <><dt>本期 / 目标月份</dt><dd>
              {targetMonth ? targetMonth.slice(0, 4) + "-" + targetMonth.slice(4) : "未指定本期（沿用方案全量范围）"}
              {months && months.length > 0 && !changed.length && <div>
                <select aria-label="选择目标月份" value={months.includes(selectedMonth) ? selectedMonth : ""}
                  style={{minWidth: 160, marginRight: 8, padding: "4px 8px", color: "inherit", background: "var(--bg-panel, Canvas)"}}
                  disabled={submitting || switchingMonth} onChange={event => setSelectedMonth(event.target.value)}>
                  <option value="" disabled>选择数据中已有的月份</option>
                  {[...months].reverse().map(month => <option key={month} value={month}>{month.slice(0, 4)}-{month.slice(4)}</option>)}
                </select>
                <Button size="small" disabled={!switching || submitting} loading={switchingMonth} onClick={() => void openMonth()}>保存本期</Button>
                {switching && <Button type="link" size="small" disabled={switchingMonth}
                  onClick={() => {setSelectedMonth(targetMonth);setMonthError("");}}>取消选择</Button>}
              </div>}
              {months && changed.length > 0 && <div>请先保存或放弃草稿，再更改本期。</div>}
              {latest && !targetMonth && <div>数据最新到 {latest.slice(0, 4) + "-" + latest.slice(4)}；要按某月生成，可在上方选择并保存。</div>}
              {latest && targetMonth && latest > targetMonth && <div role="status">数据中已有 {latest.slice(0, 4) + "-" + latest.slice(4)}，本期仍按已保存的月份。需要时可更新。</div>}
              {stats.reportMonthsUnavailable && <div>暂时无法核对可选月份，已保存的本期不变。</div>}
              {monthError && <div role="alert">{monthError}</div>}
            </dd></>}
            <dt>预估耗时</dt>
            <dd>{timingLabel(stats)}</dd>
            {!story && <><dt>本次计算</dt><dd>
              {changed.length && !useSaved ? "保存后重新核对每项计算" : <GenerationWork rows={stats.generationWork} />}
            </dd></>}
          </>}
          {stats && !!stats.llmMetrics.length && <><dt>模型调用</dt>
            <dd>涉及 {stats.llmMetrics.length} 个指标{stats.llmModel ? ` · ${stats.llmModel}` : ""}</dd></>}
        </dl>
        {hasWordRows && <p className="run-confirm-unknown">Word 优先保留并排比例。若列宽不足，图表和表格会按原顺序分行，不改变画布。</p>}
        {!!changed.length && <label className="draft-run"><input type="checkbox" checked={useSaved}
          onChange={event => onUseSaved(event.target.checked)} /> 使用已保存版本生成，保留当前草稿</label>}
        {!!changed.length && !useSaved && <Alert type="warning" showIcon
          title={`将先保存${changed.join("、")}`}
          description="全部保存成功后再核对实际配置，确认后才生成报告。中途失败时保留已保存的部分，其他改动可继续编辑。" />}
        {loaded && !outputs.length && <div className="run-confirm-unknown">
          按当前配置不生成文件
          {onOpenOutputSettings && <Button type="link" disabled={submitting} onClick={onOpenOutputSettings}>配置输出格式</Button>}
        </div>}
        <div aria-label="配置预检状态" role="status">
          {!metrics ? "配置预检尚未完成，正在检查…" :
            checkStatus === "passed" ? "配置预检通过（不核对成品值或业务判断）" :
            checkStatus === "blocked" ? "配置预检未通过：有明确的指标或勾稽绑定错误" :
            checkStatus === "incomplete" ? "配置预检未完成：部分来源字段未能核对" :
              "配置预检执行失败：不能确认指标绑定已核对"}
          {metrics && checkStatus !== "passed" && <Button type="link" onClick={onRetry}>重新检查配置</Button>}
        </div>
        <details className="run-check-details" open={metricBlocked || undefined}>
          <summary>查看运行范围和检查详情{warningCount ? ` · ${warningCount} 项需注意` : ""}</summary>
          <dl className="run-confirm-list">
            <dt>方案标识</dt><dd>{profile}</dd>
            <dt>数据位置</dt><dd>{story ? "内置示例" : source?.dataset
              ? `本机 · ${source.dataset.datasetId}`
              : <> {indexPath || "默认索引"}{adapter && ` · ${adapter}`}</>}</dd>
            <dt>默认筛选</dt><dd>{targetMonth ? `${monthField} = ${targetMonth}` : "全部月份"}，单独设置范围的指标除外</dd>
            <dt>文件格式</dt><dd>{outputs.length ? outputs.map(name => <Tag key={name}>{name}</Tag>) : "无"}</dd>
            <dt>模型指标</dt><dd>{stats?.llmMetrics.join("、") || (checking ? "检查中…" : "无")}</dd>
          </dl>
          {stats && !!stats.missingFields.length && <p>缺少字段类型声明：{stats.missingFields.join("、")}</p>}
          {stats && !stats.typesDeclared && <p>方案尚未声明字段类型。</p>}
          {!story && !source?.dataset && metrics?.checked.fields?.esMappingAvailable === false && <p>无法读取索引字段表，未核对字段引用。</p>}
          {findings.map((f, i) => <Alert key={i} type={f.severity === "blocking" ? "error" : f.severity === "warning" ? "warning" : "info"}
            title={f.message} description={[f.where?.join("、"), f.fix].filter(Boolean).join(" · ")} />)}
        </details>
        {metricBlocked && <div className="run-confirm-bad">请根据引用位置先修正绑定，再确认生成。</div>}
        {prevent && <div role="status" className="run-confirm-bad">{prevent}，暂不能运行。
          {deliveryRoute.kind==="error" && <Button type="link" onClick={onRetry}>重新核对来源</Button>}
        </div>}
      </div>
    </Modal>
  );
}
