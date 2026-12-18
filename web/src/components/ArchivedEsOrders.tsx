import { useEffect, useState } from "react";
import { Alert, Button, Select } from "antd";
import type { ArchiveSelection } from "../api";

type Point = { store: string; base: number; complaints: number; rate: string };
type Summary = { status: "ready" | "not_applicable" | "not_retained" | "not_authorized" | "expired" | "unavailable";
  month: string; metric: string; points: Point[] };
type Row = { order: string; day: string; store: string; cancelled: boolean; complaint: boolean };
type Orders = { page: number; total: number; rows: Row[] };

export default function ArchivedEsOrders({ file }: { file: ArchiveSelection }) {
  const [summary, setSummary] = useState<Summary>();
  const [opened, setOpened] = useState(false);
  const [store, setStore] = useState("");
  const [cohort, setCohort] = useState("all");
  const [page, setPage] = useState(1);
  const [orders, setOrders] = useState<Orders>();
  const [problem, setProblem] = useState("");
  const [asked, setAsked] = useState(false);
  const [retry, setRetry] = useState(0);
  const path = `/api/profiles/${encodeURIComponent(file.profile)}/archive-order-evidence`;
  const args = {archive: file.archive, filename: file.filename, version: file.version};
  useEffect(() => {
    const c = new AbortController();
    fetch(`${path}?${new URLSearchParams(args)}`, {signal: c.signal, cache: "no-store"})
      .then(r => { if (!r.ok) throw Error(); return r.json(); })
      .then(s => { if (!c.signal.aborted) setSummary(s); })
      .catch(() => { if (!c.signal.aborted) setSummary({status: "unavailable", month: "", metric: "", points: []}); });
    return () => c.abort();
  }, [path, file.archive, file.filename, file.version, retry]);

  useEffect(() => {
    if (!opened || !asked || summary?.status !== "ready") return;
    const c = new AbortController();
    setOrders(undefined);
    setProblem("");
    fetch(`${path}/orders?${new URLSearchParams(args)}`,
      {signal: c.signal, cache: "no-store", method: "POST", headers: {"Content-Type": "application/json"},
        body: JSON.stringify({store, cohort, page})})
      .then(async r => {
        if (r.status === 403) throw Error("该版明细授权已撤回或到期");
        if (r.status === 410) throw Error("该版明细已不再留存，不会改读当前订单");
        if (!r.ok) throw Error("该版订单暂时无法核对");
        return r.json();
      })
      .then(rows => { if (!c.signal.aborted) setOrders(rows); })
      .catch(e => { if (!c.signal.aborted) { setOrders(undefined); setProblem(e.message); } });
    return () => c.abort();
  }, [path, file.archive, file.filename, file.version, opened, asked, store, cohort, page, summary?.status, retry]);

  // Once shown, periodically recheck access without keeping order pages on
  // screen after withdrawal or expiry. Access is also verified for every read.
  useEffect(() => {
    if (!opened || summary?.status !== "ready") return;
    const controller = new AbortController();
    const check = () => {
      fetch(`${path}?${new URLSearchParams(args)}`, {signal: controller.signal, cache: "no-store"})
        .then(r=>r.ok ? r.json() : {status: "unavailable"})
        .then(next => {
          if (!controller.signal.aborted && next.status !== "ready") {
            setOrders(undefined); setSummary(next);
          }
        })
        .catch(() => {
          if (!controller.signal.aborted) { setOrders(undefined); setSummary({status:"unavailable",month:"",metric:"",points:[]}); }
        });
    };
    const timer = setInterval(check, 15_000);
    window.addEventListener("focus", check);
    return () => { controller.abort(); clearInterval(timer); window.removeEventListener("focus",check); };
  }, [path, file.archive, file.filename, file.version, opened, summary?.status]);

  if (!summary || summary.status === "not_applicable") return null;
  const point = summary.points?.find(p=>p.store === store);
  const area = summary.points?.find(p=>p.store === "");
  if (summary.status !== "ready" || !area) {
    const message = ({not_applicable: "", not_retained: "此版未留存可核对的订单", not_authorized: "此版订单未授权或授权已失效",
      expired: "此版订单留存已到期", unavailable: "此版订单依据暂时无法读取", ready: "此版未留存可核对的订单"})[summary.status];
    return opened ? <Alert type="info" title={message} action={<Button onClick={()=>{setRetry(x=>x+1);}}>重新核对</Button>} />
      : <Button type="link" onClick={()=>setOpened(true)}>查看历史数字依据</Button>;
  }
  return <section aria-label="此版数字依据" style={{padding: "8px 12px"}}>
    {!opened ? <Button type="link" onClick={()=>setOpened(true)}>查看此版 {area.rate}% 的订单依据</Button>
    : <>
      <Button type="link" onClick={()=>{setOpened(false); setOrders(undefined); setAsked(false);}}>返回原成品</Button>
      <p>{summary.month} · {summary.metric}</p>
      <label>门店范围 <Select value={store} style={{minWidth:180}} options={summary.points.map(p=>({value:p.store,label:p.store||"报告范围"}))}
        onChange={value=>{setOrders(undefined); setStore(value);setPage(1);}} /></label>
      {point && <p>{point.rate ? `${point.rate}%` : "基数为零"} · 投诉 {point.complaints} 单 / 有效 {point.base} 单</p>}
      <label>订单口径 <Select value={cohort} style={{minWidth:128}} options={[
        {value:"all",label:"全部"},{value:"base",label:"有效"},{value:"complaints",label:"投诉"},{value:"cancelled",label:"已取消"}
      ]} onChange={value=>{setOrders(undefined);setCohort(value);setPage(1);}} /></label>
      {!asked && <Button onClick={()=>setAsked(true)}>查看生成当时的订单</Button>}
      {problem && <Alert type="warning" title={problem} action={<Button onClick={()=>{setRetry(x=>x+1);}}>重试</Button>} />}
      {orders && <><p>找到 {orders.total} 单</p><table><caption>生成当时的订单</caption>
        <thead><tr><th>订单号</th><th>日期</th><th>门店</th><th>口径</th></tr></thead>
        <tbody>{orders.rows.map(row=><tr key={row.order}><td>{row.order}</td><td>{row.day}</td><td>{row.store}</td>
          <td>{row.cancelled ? "取消" : row.complaint ? "有效 · 投诉" : "有效"}</td></tr>)}</tbody></table>
        {orders.total > 50 && <><Button disabled={page <= 1} onClick={()=>{setOrders(undefined);setPage(page-1);}}>上一页</Button>
          <Button disabled={page*50 >= orders.total} onClick={()=>{setOrders(undefined);setPage(page+1);}}>下一页</Button></>}
      </>}
    </>}
  </section>;
}
