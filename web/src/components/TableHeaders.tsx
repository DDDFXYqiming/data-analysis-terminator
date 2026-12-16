import { Button, Input, Switch } from "antd";
import { ArrowLeftOutlined, ArrowRightOutlined } from "@ant-design/icons";

type Column = Record<string, unknown> & {key:string};
const groupOf = (c: Column) => String(c.header_group ?? "").trim();

function runs(columns: Column[]) {
  const spans: {start:number; end:number; title:string}[] = [];
  columns.forEach((column, i) => {
    const title = groupOf(column);
    const last = spans[spans.length-1];
    if (title && last?.title === title) last.end++;
    else spans.push({start:i, end:i+1, title});
  });
  return spans;
}

export function TableHeaders({columns}:{columns:Column[]}) {
  const spans = runs(columns);
  const grouped = spans.some(s => s.title);
  const label = (i:number) => String(columns[i].label ?? columns[i].key);
  return <thead>
    <tr>{spans.map(({start,end,title}) => title
      ? <th scope="colgroup" colSpan={end-start} key={start}>{title}</th>
      : <th scope="col" rowSpan={grouped ? 2 : undefined} key={start}>{label(start)}</th>)}</tr>
    {grouped && <tr>{columns.map((c,i) => groupOf(c) && <th scope="col" key={i}>{label(i)}</th>)}</tr>}
  </thead>;
}

export function HeaderEditor({columns,repeat,update}:{
  columns:Column[]; repeat:unknown; update:(patch:Record<string,unknown>)=>void;
}) {
  const spans = runs(columns);
  const visible = columns.filter(c => !c.header_hidden).length;
  const patch = (index:number, values:Record<string,unknown>) =>
    update({columns:columns.map((c,i)=>i===index ? {...c,...values} : c)});
  function move(start:number,end:number,to:number) {
    const next = [...columns];
    const moved = next.splice(start,end-start);
    next.splice(to < start ? to : to-moved.length,0,...moved);
    update({columns:next});
  }
  function arrows(name:string,start:number,end:number,left:number,right:number) {
    return <>
      <Button size="small" type="text" title={'左移'+name} aria-label={'左移'+name} disabled={!start}
        icon={<ArrowLeftOutlined/>} onClick={()=>move(start,end,left)}/>
      <Button size="small" type="text" title={'右移'+name} aria-label={'右移'+name} disabled={end===columns.length}
        icon={<ArrowRightOutlined/>} onClick={()=>move(start,end,right)}/>
    </>;
  }
  return <details className="header-editor">
    <summary>多级表头与列顺序</summary>
    <p className="ins-hint">相邻列填写相同组名即可合并，留空则独立跨行。</p>
    {columns.map((c,i)=><div key={i}>
      <span title={c.key}>{String(c.label || c.key)}</span>
      <Input size="small" aria-label={'组名 '+c.key} value={String(c.header_group ?? "")}
        maxLength={60} placeholder="独立列" onChange={e=>patch(i,{header_group:e.target.value})}/>
      {arrows('列 '+c.key,i,i+1,i-1,i+2)}
      <Switch size="small" aria-label={'显示列 '+c.key} title="显示列" checked={!c.header_hidden}
        disabled={!c.header_hidden && visible===1} onChange={v=>patch(i,{header_hidden:!v})}/>
    </div>)}
    {spans.map(({start,end,title},i)=>title && <div key={'g'+start}>
      <strong>{title} · {end-start} 列</strong>
      {arrows('组 '+title,start,end,spans[i-1]?.start,spans[i+1]?.end)}
    </div>)}
    {spans.some(s=>s.title) && <label>Word 跨页表头
      <select value={typeof repeat==='boolean'?String(repeat):''}
        onChange={e=>update({repeat_headers:e.target.value===''?null:e.target.value==='true'})}>
        <option value="">跟随文档</option><option value="true">重复两行</option><option value="false">不重复</option>
      </select></label>}
  </details>;
}
