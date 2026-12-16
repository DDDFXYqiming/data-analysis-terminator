import { useLayoutEffect, useMemo, useRef, useState } from "react";
import { Button, Checkbox, Input, Select, Space } from "antd";
import type { components } from "../api-types.gen";
import { readingChecklist } from "../readingChecklist";

type Draft = components["schemas"]["ReportReview"];
type Decision = components["schemas"]["DecisionEdit"];
type Pane = "source" | "result" | "checklist";
const names = {source:"历史原文",result:"识别内容",checklist:"核对清单"} as const;

function Content({block:b}: {block:Draft["blocks"][number]}) {
  return <>
    {b.image && <img src={b.image} alt={b.text} loading="lazy"/>}
    {b.rows.length ? <div className="reading-table"><table><tbody>{b.rows.map((row,j) =>
      <tr key={j}>{row.map((v,k) => <td key={k}>{v}</td>)}</tr>)}</tbody></table></div>
      : b.level ? <strong style={{fontSize: Math.max(15,21-b.level*2)}}>{b.text}</strong> : <div>{b.text}</div>}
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

  const root = useRef<HTMLDivElement>(null);
  const opener = useRef<HTMLElement | null>(null);
  const summary = useMemo(() => readingChecklist(draft.blocks,draft.confirmed,draft.decisions),[draft]);
  const selected = summary.items[current];


  // Resize can expose a previously hidden pane or reflow a long table.
  // Follow the actual row within its own scroller, never move the dialog.
  useLayoutEffect(() => {
    if (preview) return;
    const lists = root.current?.querySelectorAll<HTMLElement>("[data-list]");
    if (!lists) return;
    const follow = () => lists.forEach(list => {
      const row = list.children[current] as HTMLElement | undefined;
      if (!list.clientHeight || !row) return;
      const offset = row.getBoundingClientRect().top - list.getBoundingClientRect().top;
      if (offset < 0 || offset + row.offsetHeight > list.clientHeight) list.scrollTop += offset - 8;
    });
    follow();
    const observer = new ResizeObserver(follow);
    lists.forEach(list => observer.observe(list));
    return () => observer.disconnect();
  },[current,pane,preview]);

  function leaveDetails() {
    setDetails(false);
    opener.current?.focus({preventScroll:true});
  }

  function save(status:Decision["status"], advance=false) {
    decide(current,{status, month, revision:draft.revision,
      note:notes[current] ?? draft.decisions[current]?.note ?? ""});
    leaveDetails();
    if (advance) {
      const next = summary.items.find(i=>i.index>current && i.state==="待确认");
      if (next) setCurrent(next.index);
    }
  }

  function marker(i:number) {
    return {
      className: current === i ? "reading-current" : "",
      "aria-current": current === i ? true : undefined,
      onClick: () => setCurrent(i),
    };
  }

  return <>
    {!preview && <div className="reading-counts">
      章节确认 {summary.agreed}/{summary.headings} · 表格 {summary.tables} · 图片 {summary.pictures} · {draft.materials.length ? "附加材料待核实" : "缺少明细"}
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
            {b.original}
          </article>)}</div>
      </section>
      <section><h4>识别内容</h4>
        <div data-list="result">{draft.blocks.map((b,i) =>
          <article key={i} {...marker(i)}>
            <Space wrap>
              <Checkbox disabled={!!b.note || busy} checked={draft.confirmed.includes(i)}
                onChange={() => toggle(i)}>确认{b.kind}</Checkbox>
              <Button size="small" type="link" onClick={() => setPane("source")}>{b.position}</Button>
            </Space>
            <Content block={b}/>
          </article>)}</div>
      </section>
      <section><h4>核对清单</h4>
        <div className="reading-side">
          <div data-list="checklist">{summary.items.map(item =>
            <button type="button" key={item.index} {...marker(item.index)}>
              <small>{draft.blocks[item.index].position} · {item.state}</small>
              <span>{item.label}</span>
            </button>)}</div>
          <aside>
            <small>{draft.blocks[current].position}</small>
            <strong>{selected.question}</strong>
            <Button size="small" onClick={e => {
              opener.current=e.currentTarget;
              setMonth(draft.decisions[current]?.month || "");
              setDetails(true);
            }}>
              查看详情{notes[current] ? " · 有草稿" : ""}
            </Button>
          </aside>
        </div>
      </section>
    </div>
    {details && !preview && <div className="reading-detail">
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
