import { useEffect, useState } from "react";
import { Button, Checkbox, Pagination } from "antd";
import { isRow } from "../chartData";
import type { Block } from "../types";

type Source = {
  fields:Record<string,string>; keys:Record<string,string>; metric:string;
  ticket?:string; selected?:string[]; version?:number;
};
type Page = {columns:string[]; rows:(string|null)[][]; version:number; total:number};
type DetailProblem = {message:string; retry:boolean};

async function detailProblem(response: Response): Promise<DetailProblem> {
  const payload = await response.json().catch(() => null);
  const detail = isRow(payload?.detail) ? payload.detail : null;
  if (response.status === 403) return {message: detail?.code === "row_not_allowed"
    ? "当前行不在获准的展示范围内。" : "无权查看明细，请联系方案管理员。", retry:false};
  if (response.status === 410) return {message:"此版明细不可用，请恢复对应的本地数据版本。", retry:false};
  if (response.status === 409) return {message:detail?.code === "detail_version_changed"
    ? "方案或数据版本已变化，请返回汇总后重新取数。" : "明细入口已过期，请返回汇总后重新取数。", retry:false};
  return {message:"暂时不能读取明细，请稍后重试。", retry:response.status >= 500};
}

export function detailSource(block: Block) {
  const source = block.data?._tableDetail;
  if (block.sample || !isRow(source) || source.metric !== block.metric ||
      !isRow(source.fields) || !isRow(source.keys) || (block.config.rows ?? "items") !== "items") return;
  return source as Source;
}

export function DetailFields({block, update}:{block:Block; update:(patch:Record<string,unknown>)=>void}) {
  const source = detailSource(block);
  const fields = Array.isArray(block.config.detail_fields) ? block.config.detail_fields : [];
  if (!source && !fields.length && block.data?.engine !== "duckdb") return null;
  return <details className="header-editor">
    <summary>查看行明细</summary>
    {source ? <>
      <p className="ins-hint">本地原始记录 · 同时匹配 {Object.entries(source.keys).map(([key,value])=>
        key===value ? key : key+" → "+value).join("、")}。仅表内查看，不随汇总导出。</p>
      <Checkbox.Group options={Object.entries(source.fields).map(([value,label])=>({value,label}))}
        value={fields} onChange={detail_fields=>update({detail_fields})}/>
      {JSON.stringify(fields)!==JSON.stringify(source.selected??[]) &&
        <p className="ins-hint">保存后重新取数，即可按新设置查看。</p>}
    </> : <p className="ins-hint">{block.data?.engine==="duckdb"?"未获授权或当前分组不支持明细。":"请先重新取数，示例不能查看明细。"}</p>}
    {!!fields.length && <Button type="link" size="small" onClick={()=>update({detail_fields:[]})}>关闭明细</Button>}
  </details>;
}

export function DetailPanel({ticket,index,close}:{ticket:string;index:number;close:()=>void}) {
  const [page,setPage] = useState(1);
  const [retry,setRetry] = useState(0);
  const [result,setResult] = useState<Page>();
  const [error,setError] = useState<DetailProblem>();
  useEffect(()=>{
    const controller = new AbortController();
    const {signal} = controller;
    let timer:number;
    async function read(verifyOnly=false) {
      try {
        const response = await fetch("/api/reports/table-details", {method:"POST",signal,cache:"no-store",
          headers:{"Content-Type":"application/json"},body:JSON.stringify({ticket,index,page,verifyOnly})});
        if (!response.ok) {
          const problem = await detailProblem(response);
          if (!signal.aborted) {
            setResult(undefined);
            setError(problem);
          }
          return;
        }
        const data:Page = await response.json();
        if(signal.aborted) return;
        if(!verifyOnly) setResult(data);
        timer = window.setTimeout(()=>void read(true),5000);
      } catch {
        if(signal.aborted) return;
        setResult(undefined);
        setError({message:"暂时无法连接明细服务。", retry:true});
      }
    }
    void read();
    return ()=>{controller.abort(); window.clearTimeout(timer);};
  },[ticket,index,page,retry]);
  return <section className="table-detail" aria-label="当前行明细" onClick={e=>e.stopPropagation()}>
    <div><strong>{result ? "本地数据 v"+result.version+" · 共 "+result.total+" 条" : "行明细"}</strong>
      <Button type="link" size="small" onClick={close}>返回汇总</Button></div>
    {error ? <p role="alert">{error.message}
      {error.retry && <Button size="small" onClick={()=>{setError(undefined);setRetry(x=>x+1);}}>重试</Button>}</p>
      : !result ? <span role="status">正在核对明细…</span>
      : !result.total ? <span>当前范围没有匹配的记录。</span> : <>
      <table><thead><tr>{result.columns.map((c,i)=><th key={i}>{c}</th>)}</tr></thead>
        <tbody>{result.rows.map((r,i)=><tr key={i}>{r.map((v,j)=><td key={j}>{v??"—"}</td>)}</tr>)}</tbody></table>
      <Pagination size="small" hideOnSinglePage current={page} total={result.total} pageSize={20} showSizeChanger={false}
        onChange={p=>{setResult(undefined);setPage(p);}}/>
    </>}
  </section>;
}
