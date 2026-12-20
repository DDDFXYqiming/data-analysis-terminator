import {useEffect, useState} from "react";
import {Alert, Button, Spin} from "antd";
import {decisionDetail, decisionsFor, describeThreshold, ruleOriginal, scopes, type DecisionHistory} from "../businessRules";

const purpose = {ranking:"榜单门槛", sample:"子表样本", exception:"异常人工复核", terminology:"摘要术语", shared_threshold:"共享数值阈值"};
const action = {apply:"采用", restore:"恢复", disable:"停用"};
const output = {html:"HTML", docx:"Word", markdown:"Markdown", ledger:"Excel", narrative:"生成摘要"};
const when = (at: number | null) => at ? new Date(at * 1000).toLocaleString() : "未记录";

function condition(item: DecisionHistory) {
  if (item.purpose === "shared_threshold") return `${item.target.field ?? "数值字段"} ${describeThreshold(item.target.test)} ${item.target.unit ?? ""}；缺失不进入有效分母`;
  if (item.terminology) return `「${item.terminology.source}」改为「${item.terminology.preferred}」`;
  const days = `营业不足 ${item.threshold ?? "—"} 天`;
  if (item.purpose === "sample") return days + "的已核实新店不计入指定子表";
  if (item.purpose === "exception") return days + `且有效订单超过 ${item.ordersAbove ?? "—"} 单时，交给人工复核`;
  return days + "的门店单列，订单仍计入全区";
}

export default function BusinessRuleHistory({profile, revision}: {profile: string; revision: number}) {
  const [expanded, setExpanded] = useState(false);
  const [entries, setEntries] = useState<DecisionHistory[]>([]);
  const [before, setBefore] = useState<number | null>(null);
  const [page, setPage] = useState<number>();
  const [version, setVersion] = useState<number>();
  const [detail, setDetail] = useState<Awaited<ReturnType<typeof decisionDetail>>>();
  const [original, setOriginal] = useState<Awaited<ReturnType<typeof ruleOriginal>>>();
  const [sourceAttempt, setSourceAttempt] = useState(0);
  const [error, setError] = useState("");
  useEffect(() => {
    if (!expanded) return;
    const ctl = new AbortController();
    setEntries([]);setBefore(null);setPage(undefined);setVersion(undefined);setError("");
    void decisionsFor(profile, undefined, ctl.signal).then(data => {
      if (!ctl.signal.aborted) {setEntries(data.decisions);setBefore(data.before);}
    }).catch(() => {if (!ctl.signal.aborted) setError("未能读取规则决定");});
    return () => ctl.abort();
  }, [profile, revision, expanded]);

  useEffect(() => {
    if (page === undefined || !expanded) return;
    const ctl = new AbortController();
    void decisionsFor(profile, page, ctl.signal).then(data => {
      if (!ctl.signal.aborted) {setEntries(prev => [...prev, ...data.decisions]);setBefore(data.before);}
    }).catch(() => {if (!ctl.signal.aborted) setError("未能读取更早的决定");});
    return () => ctl.abort();
  }, [profile, page, expanded]);

  useEffect(() => {
    setDetail(undefined);setSourceAttempt(0);setOriginal(undefined);
    if (!expanded || version === undefined) return;
    const ctl = new AbortController();
    void decisionDetail(profile, version, ctl.signal).then(data => {
      if (!ctl.signal.aborted) setDetail(data);
    }).catch(() => {if (!ctl.signal.aborted) setError("未能读取此规则详情");});
    return () => ctl.abort();
  }, [profile, version, expanded]);

  useEffect(() => {
    if (!sourceAttempt || version === undefined || detail?.version !== version) return;
    const ctl = new AbortController();
    void ruleOriginal(profile, version, ctl.signal).then(data => {
      if (!ctl.signal.aborted) setOriginal(data);
    }).catch(() => {if (!ctl.signal.aborted) setOriginal({status:"unavailable"});});
    return () => ctl.abort();
  }, [sourceAttempt, profile, version, detail?.version]);

  return <details onToggle={event => setExpanded(event.currentTarget.open)}>
    <summary>全部规则决定与历史成品</summary>
    {error && <Alert type="warning" showIcon message={error}/>}
    {expanded && !entries.length && <p>当前没有已读取的规则决定。</p>}
    {expanded && entries.map(item => <p key={item.version}>
      v{item.version} · {purpose[item.purpose]} · {scopes[item.scope]} {item.period} · {action[item.operation]}{!item.shared&&" · "+when(item.confirmedAt)}{" "}
      <Button size="small" type="link" onClick={() => {setVersion(item.version);setError("");}}>查看规则 v{item.version}</Button>
    </p>)}
    {expanded && before != null && <Button size="small" onClick={() => setPage(before)}>加载更早的决定</Button>}
    {expanded && version !== undefined && !detail && !error && <Spin size="small"/>}
    {expanded && detail && detail.version === version && <section aria-label={`规则 v${detail.version}详情`}>
      <h3>规则 v{detail.version} · {purpose[detail.purpose]}</h3>
      <dl>
        <dt>条件与处理</dt><dd>{condition(detail)}</dd>
        <dt>适用位置</dt><dd>{detail.target.block?.section ?? detail.target.section ?? detail.target.metric ?? detail.target.rule_id ?? "已登记对象"}</dd>
        <dt>适用范围</dt><dd>{scopes[detail.scope]} · {detail.scopeLabel}{detail.period ? " · "+detail.period : " · 长期条件"}</dd>
        <dt>确认动作</dt><dd>{action[detail.operation]}{!detail.shared&&" · "+when(detail.confirmedAt)}
          {detail.shared ? " · 原方案确认身份不共享" : " · "+(detail.confirmedBy ?? "确认人未核实")}
          {detail.confirmPeriod&&" · 确认时核对 "+detail.confirmPeriod}</dd>
        <dt>该版状态</dt><dd>{detail.enabled ? "当时启用" : "当时停用"}</dd>
        {!detail.shared&&<><dt>确认回执</dt><dd>{detail.confirmationId ?? "旧版本无可核验的确认回执"}</dd></>}
        {detail.previous && <><dt>此前生效的条件</dt><dd>v{detail.previous.version} · {condition(detail.previous)}</dd></>}
        {detail.restoredFrom != null && <><dt>采用的历史条件</dt><dd>v{detail.restoredFrom}</dd></>}
        <dt>采用理由</dt><dd>{detail.shared ? "原方案的说明不共享" : detail.reason || "未留存人工说明"}</dd>
        <dt>原对话来源</dt><dd>{detail.sourceState === "shared" ? "原方案的对话来源不共享" : detail.sourceState === "not_recorded" ? "来源未留存" :
          detail.sourceState === "unverified" ? "原话作者未核实；来源仅留存，不开放读取" :
          <><span>从对话进入审阅，实际条件以确认版本为准。 </span><Button size="small" onClick={() => {setOriginal(undefined);setSourceAttempt(n=>n+1);}}>按权限查看原话</Button>
            {original?.status === "restricted" && <p role="status">无权查看原话；仅显示已确认的规则与理由。</p>}
            {original?.status === "unavailable" && <p role="status">原话已不可用，或与确认时的记录不一致。</p>}
            {original?.status === "not_recorded" && <p role="status">来源未留存。</p>}
            {original?.status === "available" && <blockquote>{original.text}</blockquote>}
          </>}
        </dd>
      </dl>
      <h4>本方案按此版本生成的结果（最多 25 份）</h4>
      {!detail.reports.length && <p>暂无带此规则使用记录的成品。旧成品没有记录时不会推断。</p>}
      {detail.reports.map(report => <div key={report.name}>
        <p>{report.title || report.name} · {report.generatedAt.replace("T", " ")}</p>
        <ul>{report.uses.map((use,i) => <li key={i}>{use.period || "本次数据范围"} · {output[use.output]} · {use.location || use.metric}{use.sourceRevision ? ` · ES 来源 ${use.sourceRevision}` : use.sourceVersion ? ` · 数据 v${use.sourceVersion}` : ""}{use.output==="narrative"&&"（仅记录摘要处理，不推断导出位置）"}</li>)}</ul>
        {report.files.map(file => <p key={file.rel}><a href={`/api/reports/history/${encodeURIComponent(report.name)}/files?path=${encodeURIComponent(file.rel)}`}
          download={file.name}>下载 {file.name}</a></p>)}
      </div>)}
    </section>}
  </details>;
}
