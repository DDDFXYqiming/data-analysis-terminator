import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Button, Checkbox, Input, Select, Space } from "antd";
import type { components } from "../api-types.gen";
import ReadingRecognition from "./ReadingRecognition";
import { inReadingFilter, readingChecklist, readingTrialSummary, type ReadingFilter } from "../readingChecklist";

type Draft = components["schemas"]["ReportReview"];
type Trial = components["schemas"]["TrialReview"];
type Decision = components["schemas"]["DecisionEdit"];
type Pane = "source" | "result" | "checklist";
const names = {source:"历史原文",result:"识别内容",checklist:"核对清单"} as const;

function styledText(text:string, emphasis:string[] = []) {
  const terms=emphasis.filter(t=>t && text.indexOf(t)>=0 && text.indexOf(t)===text.lastIndexOf(t))
    .map(t=>({value:t,start:text.indexOf(t)})).sort((a,b)=>a.start-b.start);
  let cursor=0;
  const out=[];
  for(const {value,start} of terms) {
    if(start<cursor)continue;
    out.push(text.slice(cursor,start),<strong key={start}>{value}</strong>);
    cursor=start+value.length;
  }
  out.push(text.slice(cursor));
  return out;
}

function Content({block:b}: {block:Draft["blocks"][number]}) {
  return <>
    {b.image && <img src={b.image} alt={b.text} loading="lazy"/>}
    {b.rows.length ? <div className="reading-table"><table><tbody>{b.rows.map((row,j) =>
      <tr key={j}>{row.map((v,k) => <td key={k}>{v}</td>)}</tr>)}</tbody></table></div>
      : b.level ? <strong style={{fontSize: Math.max(15,21-b.level*2)}}>{b.text}</strong> : <div>{styledText(b.text,b.emphasis)}</div>}
    {b.note && <div className="reading-note">{b.note}</div>}
  </>;
}

export default function ReadingWorkspace({draft, preview, busy, toggle, notes, update, decide}: {
  draft: Draft; preview: boolean; busy: boolean; toggle: (index:number) => void;
  decide: (index:number,edit:Decision)=>void;
  notes: Record<number,string>; update: (index:number,text:string) => void;
}) {
  const [current,setCurrent] = useState(0);
  const [pane,setPane] = useState<Pane>("source");
  const [details,setDetails] = useState(false);
  const [month,setMonth] = useState("");
  const [filter,setFilter] = useState<ReadingFilter>("all");
  const [focusSource,setFocusSource] = useState(false);
  const [checkedTrial,setCheckedTrial] = useState<{key:string; value:Trial|null}>();
  const trialKey = draft.id + "/" + draft.revision;

  const root = useRef<HTMLDivElement>(null);
  const opener = useRef<HTMLElement | null>(null);
  const summary = useMemo(() => readingChecklist(draft.blocks,draft.confirmed,draft.decisions),[draft]);
  const filtered = summary.items.filter(item => inReadingFilter(item.state, filter));
  const selected = filtered.find(item => item.index === current);
  const trialText = !draft.evidence.length ? "缺少已配对的期间明细，未核数" :
    checkedTrial?.key !== trialKey ? "正在读取试算状态" :
    checkedTrial.value ? readingTrialSummary(checkedTrial.value) : "暂时无法读取试算状态";

  useEffect(() => {
    if (!draft.evidence.length) return;
    const controller = new AbortController();
    fetch(`/api/report-reviews/${encodeURIComponent(draft.id)}/trial`, {signal:controller.signal})
      .then(async response => {
        if (!response.ok) throw new Error();
        const value: Trial = await response.json();
        if (!controller.signal.aborted) setCheckedTrial({key:trialKey, value});
      })
      .catch(() => {
        if (!controller.signal.aborted) setCheckedTrial({key:trialKey, value:null});
      });
    return () => controller.abort();
  },[draft.id,draft.evidence.length,trialKey]);


  useLayoutEffect(() => {
    if (preview) return;
    const lists = root.current?.querySelectorAll<HTMLElement>("[data-list]");
    if (!lists) return;
    const follow = () => lists.forEach(list => {
      const row = list.querySelector<HTMLElement>(`[data-reading-index="${current}"]`);
      if (!list.clientHeight || !row) return;
      const offset = row.getBoundingClientRect().top - list.getBoundingClientRect().top;
      if (offset < 0 || offset + row.offsetHeight > list.clientHeight) list.scrollTop += offset - 8;
    });
    follow();
    const observer = new ResizeObserver(follow);
    lists.forEach(list => observer.observe(list));
    return () => observer.disconnect();
  },[current,filter,pane,preview]);

  useLayoutEffect(() => {
    if (!focusSource || preview) return;
    root.current?.querySelector<HTMLElement>(`[data-list="source"] [data-reading-index="${current}"] button`)
      ?.focus({preventScroll:true});
    setFocusSource(false);
  },[current,focusSource,preview]);

  function locateSource(index:number) {
    setCurrent(index);
    setPane("source");
    setFocusSource(true);
  }

  function leaveDetails() {
    setDetails(false);
    opener.current?.focus({preventScroll:true});
  }

  function save(status:Decision["status"], advance=false) {
    decide(current,{status, month, revision:draft.revision,
      note:notes[current] ?? draft.decisions[current]?.note ?? ""});
    leaveDetails();
    if (advance) {
      const next = filtered.find(i=>i.index>current && i.state==="待确认");
      if (next) setCurrent(next.index);
    }
  }

  function marker(i:number) {
    return {
      "data-reading-index": i,
      className: current === i ? "reading-current" : "",
      "aria-current": current === i ? true : undefined,
      onClick: () => setCurrent(i),
    };
  }

  return <>
    {!preview && <ReadingRecognition key={draft.id} draft={draft} locate={locateSource}/>}
    {!preview && <div className="reading-counts">
      <div>识别结构：章节 {summary.headings} · 表格 {summary.tables} · 可读图片 {summary.pictures}
        {summary.unreadPictures > 0 && " · 未读取图片 " + summary.unreadPictures}</div>
      <div>人工核对：章节 {summary.agreed}/{summary.headings} 已确认 · {summary.count("issues")} 项需处理或复核</div>
      <div>明细：{draft.evidence.length ? `${draft.evidence.length} 份已配对期间明细` : "无已配对期间明细"}
        {draft.materials.length > 0 && ` · 补充原图 ${draft.materials.length} 份（不是统计明细）`}</div>
      <div role="status">数据核对：{trialText}</div>
    </div>}
    {!preview && <div className="reading-panes">{(Object.keys(names) as Pane[]).map(key =>
      <Button key={key} type={pane===key ? "primary" : "default"} onClick={() => setPane(key)}>{names[key]}</Button>
    )}</div>}
    <div className="reading-grid" hidden={preview} data-pane={pane} ref={root}>
      <section><h4>历史原文 · 只读摘录</h4>
        <div data-list="source">{draft.blocks.map((b,i) =>
          <article key={i} {...marker(i)}>
            <button type="button" className="reading-locate">{b.position}</button>
            {b.image && <img src={b.image} alt={b.original} loading="lazy"/>}
            {styledText(b.original,b.emphasis)}
          </article>)}</div>
      </section>
      <section><h4>识别内容</h4>
        <div data-list="result">{draft.blocks.map((b,i) =>
          <article key={i} {...marker(i)}>
            <Space wrap>
              <Checkbox disabled={!!b.note || busy} checked={draft.confirmed.includes(i)}
                onChange={() => toggle(i)}>确认{b.kind}</Checkbox>
              <Button size="small" type="link" onClick={() => locateSource(i)}>{b.position}</Button>
            </Space>
            <Content block={b}/>
          </article>)}</div>
      </section>
      <section><h4>核对清单</h4>
        <div className="reading-side">
          <div className="reading-filter">
            <Select aria-label="筛选核对清单" value={filter}
              onChange={value => {
                setFilter(value);
                setDetails(false);
                const entries = summary.items.filter(item => inReadingFilter(item.state,value));
                if (!entries.some(item => item.index === current) && entries.length) setCurrent(entries[0].index);
              }}
              options={([
                ["all","全部"],["issues","需处理或复核"],["pending","待确认或已跳过"],["confirmed","已确认"],
              ] as const).map(([value,label]) => ({value,label:`${label}（${summary.count(value)}）`}))}/>
          </div>
          <div data-list="checklist">{!filtered.length && <p className="reading-filter-empty">没有符合筛选条件的条目</p>}
            {filtered.map(item =>
            <button type="button" key={item.index} {...marker(item.index)}>
              <small>{draft.blocks[item.index].position} · {item.state}</small>
              <span>{item.label}</span>
            </button>)}</div>
          {selected && <aside>
            <small>{draft.blocks[current].position}</small>
            <strong>{selected.question}</strong>
            <Space wrap>
              <Button size="small" onClick={() => locateSource(current)}>查看对应原文</Button>
              <Button size="small" onClick={e => {
                opener.current=e.currentTarget;
                setMonth(draft.decisions[current]?.month || "");
                setDetails(true);
              }}>
                查看详情{notes[current] ? " · 有草稿" : ""}
              </Button>
            </Space>
          </aside>}
        </div>
      </section>
    </div>
    {details && selected && !preview && <div className="reading-detail">
      <p>{selected.context} · {draft.blocks[current].position}</p>
      <label htmlFor="reading-answer">{selected.question}</label>
      <Input.TextArea id="reading-answer" autoFocus rows={3} maxLength={2000} value={notes[current] ?? draft.decisions[current]?.note ?? ""}
        onChange={e => update(current,e.target.value)} placeholder="暂记答案，切换条目后仍保留"/>
      <p><label>依赖证据期间 <Select aria-label="依赖证据期间" style={{minWidth:170}} value={month}
        onChange={setMonth} options={[{value:"",label:"仅核对原文，不依赖明细"},
          ...Object.keys(draft.periods).map(m=>({value:m,label:m}))]}/></label></p>
      <small>提交后备注随决定保存。绑定期间时，该期报告或明细变化会把本项标为待复核。</small>
      <Space wrap>
        <Button onClick={leaveDetails}>返回清单</Button>
        <Button disabled={busy} onClick={()=>save("skipped",true)}>暂时跳过</Button>
        <Button disabled={busy} onClick={()=>save("pending")}>{draft.decisions[current]?.status==="confirmed" ? "撤回确认" : "保存为待确认"}</Button>
        <Button type="primary" disabled={busy || !!draft.blocks[current].note} onClick={()=>save("confirmed")}>保存并确认</Button>
      </Space>
    </div>}
    {preview && <div className="reading-grid reading-preview"><section><h4>已确认内容 · 统计未核实</h4>
      <div>{draft.blocks.map((b,i) => draft.confirmed.includes(i) ?
        <article key={i}><Content block={b}/></article> : null)}</div>
    </section></div>}
  </>;
}
