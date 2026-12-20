import { useEffect, useRef, useState } from "react";
import { Button, Modal } from "antd";
import { dryRunLedgers, humanError } from "../api";
import { ledgerTrialKey } from "../ledgerFieldChoices";
import { headerScopeMessage } from "../ledgerHeaderReview";
import type { components } from "../api-types.gen";

type Preview = components["schemas"]["LedgerPreview"];
export type HeaderDeadline = { profile:string; revision:string; dataVersion:number; disabled:boolean };

export function useHeaderReview(scope: HeaderDeadline, config: Record<string,unknown> | undefined, preview = "") {
  const signature = JSON.stringify([scope.profile,scope.revision,scope.dataVersion,scope.disabled,config,preview]);
  const current = useRef(signature);
  current.current = signature;
  const [result, setResult] = useState<{stamp:string; value:Preview}>();
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const inFlight = useRef<AbortController | undefined>(undefined);
  const visible = result?.stamp === signature ? result.value : undefined;
  useEffect(() => {
    setResult(undefined);
    setPending(false);
    setError("");
    return () => { inFlight.current?.abort(); inFlight.current = undefined; };
  }, [signature]);

  const cancel = () => { inFlight.current?.abort(); inFlight.current = undefined; setPending(false); };
  async function run(mode:"snapshot"|"live"|"verify", withToken?:string) {
    if (scope.disabled || !config || !scope.revision || inFlight.current) return;
    setError("");
    const request = new AbortController();
    inFlight.current = request;
    setPending(true);
    if (mode !== "verify") setResult(undefined);
    let timedOut = false;
    const timeout = window.setTimeout(() => { timedOut = true; request.abort(); }, mode === "live" ? 180_000 : 25_000);
    try {
      const value = await dryRunLedgers(scope.profile, config, 1, request.signal, {
        headerReviewMode:mode, profileRevision:scope.revision,
        ...(mode === "live" ? { reviewKey:ledgerTrialKey() } : {}),
        ...(withToken ? {headerReviewToken:withToken} : {}),
      });
      if (inFlight.current !== request || current.current !== signature) return;
      if (mode !== "verify") setResult({stamp:signature,value});
      return value;
    } catch (e) {
      if (inFlight.current === request && current.current === signature) {
        setResult(undefined);
        setError(timedOut ? "预检超时，已取消等待，可重新核对" : humanError(e));
      }
    } finally {
      window.clearTimeout(timeout);
      if (inFlight.current === request) { inFlight.current = undefined; setPending(false); }
    }
  }
  const live = () => {
    Modal.confirm({title:"对已选指标做一次真实试跑？", okText:"确认试跑", cancelText:"不试跑",
      content:"优先复用当前已核实结果；没有快照的指标可能扫描全量。同一个指标选了多张表只试跑一次，不会调用模型。",
      onOk:()=>{ if (current.current === signature) void run("live"); },
    });
  };
  return {visible,pending,error,cancel,live,run};
}

export function LedgerHeaderReviewPanel({review, disabled}: {review:ReturnType<typeof useHeaderReview>; disabled:boolean}) {
  return <div className="dry-run-note" aria-label="批建表真实取数预检">
    <p>预检不写入工作簿，不上传本地文件或示例数据。选择当前已核对快照不会发起指标查询；快照不足才需要明确试跑。</p>
    <Button size="small" disabled={disabled || review.pending} onClick={()=>void review.run("snapshot")}>核对当前快照</Button>
    <Button size="small" disabled={disabled || review.pending} onClick={review.live}>使用真实试跑补齐</Button>
    {review.pending && <Button size="small" onClick={review.cancel}>取消预检</Button>}
    {review.pending && <p role="status">正在核对已选工作表…</p>}
    {review.error && <p role="alert">{review.error}</p>}
    {review.visible && <details open>
      <summary>{review.visible.headerReviewToken ? "当前映射已核对" : "还有未核对的工作表，不能提交"}</summary>
      <ul>{review.visible.sheets.map(sheet=><li key={JSON.stringify([sheet.ledger,sheet.sheetIndex])}>
        <strong>{sheet.sheetName ?? sheet.ledger}</strong> · {sheet.metric} / {sheet.exportScope?.source ?? "结果集未确认"}：
        {headerScopeMessage(sheet)}
        {sheet.exportScope?.returned != null && <span>（上游返回 {sheet.exportScope.returned}，筛后 {sheet.exportScope.filtered ?? "未知"}，
          预计写入 {sheet.totalRows ?? "未知"}，未入表 {sheet.exportScope.remaining ?? "未知"}）</span>}
        {!!sheet.columnChecks?.length && <ul>{sheet.columnChecks.map(check=><li key={check.column}>
          第 {check.column} 列 {check.label}（{check.key}）：{check.status === "missing" ? "已选键完全缺失" :
            check.status === "partial" ? `${check.missing} 行缺键、${check.nulls} 行明确空` :
            check.status === "all_null" ? "明确空值，不用零替代" : `${check.zeros} 行为真零`}
        </li>)}</ul>}
      </li>)}</ul>
    </details>}
  </div>;
}
