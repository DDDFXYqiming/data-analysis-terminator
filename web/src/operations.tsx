import { useEffect, useState } from "react";
import { Button, Modal } from "antd";
import type { components } from "./api-types.gen";

type Schema = components["schemas"];
type Spec = Schema["Generate"] | Schema["ImportRows"] | Schema["SaveBody"] | Schema["SaveLedgers"] | Schema["MoveLedgerTable"] | Schema["RenameProfile"] | Schema["EditProfileField"] | Schema["SaveSharedBindings"];
type Input<T> = T extends Spec ? Omit<T, "requestId"> : never;
type Receipt = Schema["Receipt"];
export type Approval = { ticket: Schema["Review"]; request: string };
const base = "/api/operations";
const label = { generate: "生成报告", import: "导入数据", body: "保存正文", ledgers: "保存台账",
  "move-ledger-table": "迁入台账", "rename-profile": "修改档案显示名", "edit-field": "修改字段", "shared-bindings": "保存共享规则绑定" };
const key = (profile: string) => "dat.operation.v1/" + encodeURIComponent(profile);
const changed = "dat.operation.changed";

class OperationResponseError extends Error {}
export class ImportWriteUncertain extends Error {}

async function request<T>(path: string, body?: string | FormData): Promise<T> {
  const response = await fetch(base + path, body === undefined ? { cache: "no-store" } : {
    method: "POST", body, headers: typeof body === "string" ? { "Content-Type": "application/json" } : {},
  });
  if (!response.ok) {
    const data = await response.json().catch(() => null);
    if (typeof data?.detail === "string") throw new OperationResponseError(data.detail);
    if (typeof data?.detail?.message === "string") throw new OperationResponseError(data.detail.message);
    throw new Error("操作未通过核对，请检查参数和当前方案。");
  }
  return response.json();
}

const receipt = (id: string) => request<Receipt>("/" + id);

function track(profile: string, id?: string) {
  try {
    if (id) sessionStorage.setItem(key(profile), id);
    else sessionStorage.removeItem(key(profile));
  } catch {
    return;
  }
  window.dispatchEvent(new Event(changed));
}

function remembered(profile: string) {
  try { return sessionStorage.getItem(key(profile)); } catch { return null; }
}

function describe(r: Receipt) {
  const progress = r.kind === "import" && r.result?.appendCheck
    ? `索引 ${r.result.index} 的整行追加：已确认写入 ${r.result.success} 条、明确拒写 ${r.result.failed} 条、未获确认 ${r.result.unconfirmed} 条`
    : "";
  switch (r.status) {
    case "done":
      if (r.kind === "import") return `导入成功 ${r.result?.success} 条，失败 ${r.result?.failed} 条`;
      if (r.kind === "generate") {
        const gaps = r.result?.findingGaps;
        return `生成 ${r.result?.outputs} 个文件${r.result?.mock ? "（模拟数据）" : ""}${typeof gaps === "number" && gaps > 0 ? `，${gaps} 处核心发现未生成` : ""}`;
      }
      return label[r.kind] + "已完成，请重新读取后再编辑";
    case "running": return progress ? progress + "。还在执行，请勿重复提交。" : label[r.kind] + "进行中，请勿重复提交";
    case "review": return "尚未收到执行结果，正在核对原请求";
    case "changed": return "参数或版本已变化，请重新审阅";
    case "expired": return "确认已过期，请重新审阅";
    case "rejected": return "已拒绝，没有执行";
    case "failed":
      if (r.kind === "generate" && r.result?.reportStatus === "cancelled") return "上次报告生成已停止，没有发布新成品。";
      if (r.kind === "import" && (r.result?.partialWrite || progress) && typeof r.result?.message === "string") return r.result.message;
      return label[r.kind] + "失败，请先核对已写入的内容";
    case "unknown": return progress
      ? "服务已重启。" + progress + "；未确认的记录也可能尚未提交。请先核对索引，勿重复提交。"
      : "服务已重启，原操作结果未知。请先核对数据或历史报告，勿重复提交。";
  }
}

export async function prepare(spec: Input<Spec>, file?: File): Promise<Approval> {
  const previous = remembered(spec.profile);
  if (previous) {
    const old = await receipt(previous);
    if (["running", "review", "unknown"].includes(old.status) ||
        (spec.kind === "import" && old.status === "failed" && old.result?.partialWrite)) throw new Error(describe(old));
  }
  const requestId = Array.from(crypto.getRandomValues(new Uint8Array(16)), n => n.toString(16).padStart(2, "0")).join("");
  const raw = JSON.stringify({ ...spec, requestId });
  const merge = spec.kind === "import" && spec.mergeFields;
  const form = new FormData();
  if (merge) {
    if (!file && !spec.uploadToken) throw new Error("请重新选择文件核对合并变化");
    form.append("request", raw);
    if (file) form.append("file", file);
  }
  const ticket = await request<Schema["Review"]>(merge ? "/review-merge" : "/review", merge ? form : raw);
  if (ticket.profile !== spec.profile || ticket.kind !== spec.kind || ticket.requestId !== requestId ||
      ticket.status !== "review" || ticket.revision !== spec.revision) throw new Error("操作核对失败，请重新审阅");
  return { ticket, request: raw };
}

export async function reject({ ticket }: Approval) {
  return request<Receipt>(`/${ticket.id}/reject`, JSON.stringify({ proof: ticket.proof }));
}

export async function execute({ ticket, request: raw }: Approval, file?: File) {
  const data = new FormData();
  data.append("proof", ticket.proof);
  data.append("request", raw);
  if (file) data.append("file", file);
  track(ticket.profile, ticket.id);
  let result: Receipt;
  try {
    result = await request<Receipt>(`/${ticket.id}/confirm`, data);
  } catch (error) {
    const recovered = await receipt(ticket.id).catch(() => null);
    if (!recovered || recovered.status === "review") {
      const message = "连接中断，正在核对原操作，暂勿重复提交。";
      if (ticket.kind === "import") throw new ImportWriteUncertain(message);
      throw new Error(message);
    }
    if (recovered.status === "changed" || recovered.status === "failed") {
      if (ticket.kind === "import" && recovered.status === "failed" && recovered.result?.partialWrite) {
        throw new ImportWriteUncertain(describe(recovered));
      }
      if (recovered.status === "failed" && recovered.result?.appendCheck) {
        throw new OperationResponseError(describe(recovered));
      }
      track(ticket.profile);
      if (recovered.status === "changed" && !(error instanceof OperationResponseError)) {
        throw new OperationResponseError(typeof recovered.result?.message === "string"
          ? recovered.result.message : describe(recovered));
      }
      if (ticket.kind === "import" && recovered.status === "failed" && !(error instanceof OperationResponseError)) {
        throw new ImportWriteUncertain("导入失败且未收到完整回执，部分记录可能已写入。请先核对索引，勿重复提交。");
      }
      throw error;
    }
    result = recovered;
  }
  if (result.id !== ticket.id || result.profile !== ticket.profile || result.kind !== ticket.kind ||
      result.requestId !== ticket.requestId) throw new Error("返回的操作与本次请求不符，请核对历史记录。");
  if (result.status !== "unknown" && result.status !== "running" && result.status !== "review" &&
      !(result.kind === "import" && result.status === "failed" && (result.result?.partialWrite || result.result?.appendCheck))) track(ticket.profile);
  if (result.status !== "done" && !(result.kind === "generate" && result.status === "running")) {
    if (result.kind === "import" && (result.result?.partialWrite || ["running", "unknown"].includes(result.status))) {
      throw new ImportWriteUncertain(describe(result));
    }
    throw new Error(describe(result));
  }
  return result.result ?? {};
}

export async function confirmAction(
  input: Input<Spec>, stillCurrent: () => boolean, file?: File, onOperation?: (id: string) => void,
) {
  const approval = await prepare(input, file);
  if (!stillCurrent()) {
    await reject(approval);
    throw new Error("当前方案或草稿已变化，请重新核对。");
  }
  const accepted = await new Promise<boolean>(resolve => {
    Modal.confirm({
      title: "确认" + label[input.kind] + "？",
      width: 530,
      content: <div className="operation-impact">
        {approval.ticket.impact.map((line, i) => <div key={i}>{line}</div>)}
        {input.kind === "import" && <details><summary>查看实际列映射</summary>
          {Object.entries(input.mapping).map(([source, target]) => <div key={source}>{source} → {target || "忽略"}</div>)}
        </details>}
        <small>此确认只可使用一次，5 分钟内有效。</small>
      </div>,
      okText: "确认" + label[input.kind],
      okButtonProps: { danger: input.kind === "import" && input.recreate || approval.ticket.impact.some(x => x.startsWith("将移除")) },
      cancelText: "取消操作",
      onOk: () => resolve(true),
      onCancel: () => resolve(false),
    });
  });
  if (!accepted || !stillCurrent()) {
    await reject(approval);
    if (accepted) throw new Error("当前方案或草稿已变化，请重新核对。");
    return null;
  }
  onOperation?.(approval.ticket.id);
  return execute(approval, input.kind === "import" && input.archiveToken ? undefined : file);
}

export function OperationRecovery({ profile, displayedJob, onHistory }: { profile: string; displayedJob?: string; onHistory: () => void }) {
  const [record, setRecord] = useState<{ id: string; text: string; dismiss: boolean; history: boolean; complete?: boolean }>();
  const [attempt, refresh] = useState(0);
  useEffect(() => {
    let live = true;
    let timer: number | undefined;
    let generation = 0;
    const check = () => {
      const epoch = ++generation;
      window.clearTimeout(timer);
      setRecord(undefined);
      const id = remembered(profile);
      if (!id || !/^[a-f0-9]{32}$/.test(id)) return;
      const poll = async () => {
        if (!live || epoch !== generation) return;
        try {
          const r = await receipt(id);
          if (!live || epoch !== generation || r.profile !== profile || r.id !== id) return;
          const pending = r.status === "running" || r.status === "review";
          if (r.kind !== "generate" || (r.status !== "running" && r.status !== "done")) {
            setRecord({ id, text: describe(r), dismiss: !pending, history: r.kind === "generate" });
          }
          if (pending) timer = window.setTimeout(poll, 2000);
          else if (r.kind === "generate" && r.status === "done" && remembered(profile) === id) {
            setRecord({ id, text: describe(r), dismiss: true, history: true, complete: true });
          }
        } catch {
          if (!live || epoch !== generation) return;
          setRecord({ id, text: "无法核对上次操作，恢复连接后将重新查询。请勿重复提交。", dismiss: false, history: false });
          timer = window.setTimeout(poll, 5000);
        }
      };
      timer = window.setTimeout(poll, 1100);
    };
    check();
    window.addEventListener(changed, check);
    window.addEventListener("online", check);
    return () => {
      live = false;
      window.clearTimeout(timer);
      window.removeEventListener(changed, check);
      window.removeEventListener("online", check);
    };
  }, [profile, attempt]);
  if (!record || record.id !== remembered(profile) || (record.complete && displayedJob && record.id.startsWith(displayedJob))) return null;
  return <div className="operation-recovery" role="status">
    <span>{record.text} · {record.id.slice(0, 8)}</span>
    {record.history && <Button type="link" size="small" onClick={onHistory}>历史报告</Button>}
    {record.dismiss ? <Button size="small" onClick={() => track(profile)}>已核对</Button>
      : <Button size="small" onClick={() => refresh(n => n + 1)}>查询状态</Button>}
  </div>;
}
