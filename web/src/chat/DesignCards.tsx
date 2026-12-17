import { useEffect, useState } from "react";
import { selectAnswer, type DesignCard, type ModuleCard, type SelectedDesignAnswer } from "./designCards";
import "./DesignCards.css";

function ModuleDirectory({ card, active, onModule }: { card: ModuleCard; active: boolean; onModule: (name: string) => void }) {
  const [filter, setFilter] = useState("");
  const words = filter.trim().toLocaleLowerCase().split(/\s+/).filter(Boolean);
  const results = card.modules.filter(item => words.every(word =>
    [item.label,item.name,item.description,...item.params].some(text=>text.toLocaleLowerCase().includes(word))));
  return <>
    <label>搜索本页模块<input aria-label="搜索本页模块" value={filter} onChange={e=>setFilter(e.target.value)} /></label>
    <p>本页 {card.modules.length} 项 / 匹配 {card.matched} 项{card.hasMore && "；其他匹配可继续问 AI 或到模块库搜索"}</p>
    {!results.length && <p>本页没有匹配模块</p>}
    <ul>{results.map(item => <li key={item.name}><details>
      <summary>{item.label}{item.label !== item.name && `（${item.name}）`}</summary>
      {item.description && <p>{item.description}</p>}
      <p>参数：{item.params.join("、") || "此页没有列出参数，可向 AI 查询完整定义"}</p>
      <button type="button" disabled={!active} onClick={()=>onModule(item.name)}>引用 {item.label}</button>
    </details></li>)}</ul>
  </>;
}

export function DesignCardHost({card, scope, interactive, onAnswer, onModule}: {
  card: DesignCard; scope: string; interactive: boolean;
  onAnswer: (selection: SelectedDesignAnswer) => void; onModule: (name: string) => void;
}) {
  const [time, setTime] = useState(Date.now);
  useEffect(()=>{
    const now=Date.now();
    setTime(now);
    if(card.expiresAt <= now) return;
    const timer=window.setTimeout(()=>setTime(Date.now()),Math.min(2_147_483_647,card.expiresAt-now+1));
    return ()=>window.clearTimeout(timer);
  },[card.expiresAt]);
  const stale = card.scope !== scope || time >= card.expiresAt;
  const active = interactive && !stale;
  return <section className="design-chat-card" aria-label={card.kind === "modules" ? "模块选择卡" : "建档口径选择卡"}>
    <strong>{card.title}</strong>
    {stale && <p role="status">这张卡的草稿范围已变化或已经过期，可直接用文字说明。</p>}
    {card.kind === "modules" ? <ModuleDirectory card={card} active={active} onModule={onModule}/> :
      <>
        <div className="design-chat-card-options">{card.options.map(option=><button type="button" key={option.id} disabled={!active}
          onClick={()=>onAnswer(selectAnswer(card,option))}>{option.label}</button>)}</div>
        <p>选项只填入输入框，发送后才算回答；也可以改写、自由回答或暂不决定。</p>
      </>}
    <p className="design-chat-card-fallback">{card.fallback}</p>
  </section>;
}
