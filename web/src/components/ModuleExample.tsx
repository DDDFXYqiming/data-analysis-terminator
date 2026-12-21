import { memo, useState } from "react";
import { Button } from "antd";
import { ReloadOutlined, ArrowRightOutlined } from "@ant-design/icons";
import { calculate, exampleInput, genres, libraries, periods, totalOf, wordInput, type ExampleKind, type Example } from "../catalogExamples";

function MiniPlot({ kind, input }: {kind: ExampleKind; input: number[]}) {
  const max = Math.max(...input, 1);
  if (kind === "target" || kind === "concentration") {
    const parts = kind === "target" ? [Math.min(input[0], input[1]), Math.max(input[1]-input[0], 0)] : input;
    const total = totalOf(parts) || 1;
    return <svg className="mini-ring" viewBox="0 0 60 60">
      {parts.map((v, i) => <circle key={i} r="22" cx="30" cy="30" fill="none" stroke="currentColor"
        strokeWidth="9" transform="rotate(-90 30 30)" pathLength="100" opacity={Math.max(.22, 1-i*.34)}
        strokeDasharray={`${Math.max(0, 100*v/total-1)} 100`}
        strokeDashoffset={-100*totalOf(parts.slice(0,i))/total} />)}
    </svg>;
  }
  if (kind === "range") {
    const x = (v: number) => 5+(v-1)*3;
    return <svg className="mini-range" viewBox="0 0 100 38">
      <path d="M5 19H95" stroke="currentColor" opacity=".23" strokeWidth="4" />
      <path d={`M${x(Math.min(...input))} 19H${x(max)}`} stroke="currentColor" strokeWidth="4" />
      {input.map(n => <circle key={n} cx={x(n)} cy="19" r="4" fill="var(--canvas)" stroke="currentColor" strokeWidth="2" />)}
    </svg>;
  }
  if (["count", "sum", "daily", "change", "filter"].includes(kind)) {
    return <span className="mini-columns">{input.map((n,i) => <i key={i} style={{height:`${Math.max(3,100*n/max)}%`,
      opacity: kind === "filter" ? (n>7 ? 1 : .3) : .45+.55*(n/max)}} />)}</span>;
  }
  if (kind === "latest" || kind === "unique") {
    return <span className="mini-records">{[0,1,2].map(i => <i key={i} />)}</span>;
  }
  if (kind === "summary") return <span className="mini-quote">“</span>;
  return null;
}

function Plot({demo, mini=false,caption}:{demo:Example;mini?:boolean;caption?:string}) {
  const {values,labels,result,plot,rows}=demo;
  const max=Math.max(...values,1);
  if (!mini && rows) return <table className="lab-table">
    <thead><tr>{rows[0].map((s,i)=><th key={i}>{s}</th>)}</tr></thead>
    <tbody>{rows.slice(1).map((row,i)=><tr key={i}>{row.map((s,j)=><td key={j}>{s}</td>)}</tr>)}</tbody>
  </table>;
  if(plot==="line") {
    const points=values.map((n,i)=>[4+(labels.length-values.length+i)*172/(Math.max(values.length,labels.length)-1),45-39*n/max]);
    const coords=points.map(p=>p.join(",")).join(" ");
    return <svg className="lab-spark" viewBox="0 0 180 50" aria-label={result} role="img">
      <path d={`M${points[0][0]},49 L${coords.split(" ").join(" L")} L176,49Z`} fill="var(--selection)" />
      <polyline pathLength="1" points={coords} fill="none" stroke="var(--sky-line)" strokeWidth="2.5" strokeLinejoin="round" />
      {points.map(([x,y],i)=><circle key={i} cx={x} cy={y} r="3" fill="var(--canvas)" stroke="var(--primary)" strokeWidth="1.4"><title>{labels[labels.length-values.length+i]} · {values[i]}</title></circle>)}
    </svg>;
  }
  if(plot==="stack") return <span className="lab-stack">
    <span>{values.map((v,i)=><i key={i} style={{width:(v/(totalOf(values)||1)*100)+"%"}}/>)}</span>
    <small>{labels.join(" / ")}</small></span>;
  if(plot==="bars" || plot==="table") return <span className="lab-bars">{values.slice(0,3).map((n,i)=>
    <span key={labels[i]}><small>{labels[i]}</small><i style={{width:n/max*100+"%"}}/><b>{n}</b></span>)}</span>;
  if(!mini) return null;
  return <span className="lab-expression">{caption||values.join("  ·  ")}<ArrowRightOutlined/></span>;
}

export const MiniExample=memo(function MiniExample({kind}:{kind:ExampleKind}) {
  const input=exampleInput(kind);
  const words=wordInput(kind);
  const demo=calculate(kind,input,0,words);
  if (demo.rows && demo.plot==="table") {
    const [headers,...rows]=demo.rows;
    const columns=headers.map((_,i)=>i).filter(i=>headers[i]!=="合计");
    return <span className="lab-mini lab-grid" aria-hidden="true" style={{gridTemplateColumns:"auto repeat("+(columns.length-1)+",minmax(0,1fr))"}}>
      {columns.map(i=><small key={i}>{headers[i]}</small>)}
      {rows.flatMap((row,r)=>columns.map(i=>
        <span key={r+"-"+i} data-label={i===0} data-highlight={i>0 && i===columns.length-1 && row[i]!=="普通"}>{row[i]}</span>
      ))}
    </span>;
  }
  if (["target", "concentration", "range", "count", "sum", "daily", "change", "filter", "latest", "unique", "summary"].includes(kind)) {
    return <span className="lab-mini mini-preview" aria-hidden="true">
      <MiniPlot kind={kind} input={input} />
      <strong>{demo.result}</strong>
    </span>;
  }
  const caption = kind==="latest" ? words.join(" → ") : kind==="terms" ? words[0]+" · 查“"+words[1]+"”" :
    words.length ? words.map(w=>w ? w.replace(/ /g,"␣") : "空").join(" · ") :
    kind==="filter" ? input.join(" · ")+" 天" : kind==="burst"?input.join(" · ")+" 分钟" :
    kind==="ratio" || kind==="target" ? input.join(" ÷ ") :
    kind==="change"||kind==="summary" ? input.join(" → ") : undefined;
  return <span className={"lab-mini is-"+(kind==="filter"||kind==="burst"?"text":demo.plot)} aria-hidden="true">
    <Plot demo={demo} mini caption={caption}/><strong>{kind==="filter"?"超过 7 天 · ":kind==="burst"?"5 分钟内 · ":""}{demo.result}</strong>
  </span>;
});

const switches: Partial<Record<ExampleKind,string[]>> = {
  share:["按分馆","按渠道"], matrix:["按分馆","按渠道"], rolling:["2 个月","3 个月","4 个月"],
  latest:["保留最新","保留最早"], burst:["5 分钟","10 分钟"], filter:["7 天","14 天"], bands:["7 天","14 天"],
  warning:["30 次","40 次"], check:["30 次","40 次"], low:["30 次","40 次"], case:["30 次","40 次"],
  sample:["取前 2 条","取前 3 条"], project:["取前 2 条","取前 3 条"],
};

export function ModuleExample({kind,onUse,chat}:{kind:ExampleKind;onUse:()=>void;chat:boolean}) {
  const [values,setValues]=useState(()=>exampleInput(kind));
  const [words,setWords]=useState(()=>wordInput(kind));
  const [option,setOption]=useState(0);
  const demo=calculate(kind,values,option,words);
  const labels=kind==="share" || kind==="matrix" ? libraries.flatMap(n=>[n+" · 到馆",n+" · 线上"])
    : kind==="rolling"?periods : ["rank","movement","sample","project","delta"].includes(kind)?libraries
    : ["bars","pareto","concentration"].includes(kind)?genres
    : kind==="burst"?values.map((_,i)=>"发生时间 "+(i+1)+"（分钟）"):kind==="problem"?["排队","缺书","噪声"]:kind==="sentiment"?["正向","中性","负向"]
    : kind==="bands"||kind==="filter"?values.map((_,i)=>`借期 ${i+1}（天）`):demo.labels;
  const choices=switches[kind];
  const min = kind === "range" ? 1 : 0;
  const max = kind === "range" ? 28 : kind === "weighted" ? 100 : 999999;
  // Keep a blank edit local until blur. The demo always gets bounded integers.
  const [blank, setBlank] = useState<number | null>(null);
  const wordLabels=kind==="latest"?["08:15","11:40","16:05"]:kind==="terms"?["原文","待核词"]:[];
  return <section className="module-lab" aria-label="独立示例">
    <div>
      <header><strong>示例输入</strong>
        <Button size="small" type="text" icon={<ReloadOutlined/>} onClick={()=>{setValues(exampleInput(kind));setWords(wordInput(kind));setOption(0);setBlank(null)}}>还原</Button>
      </header>
      {choices && <div className="lab-choices">
        {choices.map((label, index) => <button key={label} type="button" aria-pressed={option === index}
          onClick={() => setOption(index)}>{label}</button>)}
      </div>}
      <div className="lab-fields">
        {words.length ? words.map((value,i) => {
          const label = wordLabels[i] || "记录 " + (i+1);
          return <label key={i}>{label}<input aria-label={label} maxLength={60} value={value}
            onChange={e => setWords(words.map((w,j) => i === j ? e.target.value : w))}/></label>;
        }) : values.map((value,i) => <label key={i}>{labels[i]}
          <input type="number" min={min} max={max} step={1} aria-label={labels[i]}
            value={blank === i ? "" : value} onBlur={() => setBlank(null)}
            onChange={e => {
              const n = e.currentTarget.valueAsNumber;
              setBlank(Number.isFinite(n) ? null : i);
              const bounded = Number.isFinite(n) ? Math.max(min, Math.min(max, Math.round(n))) : min;
              setValues(values.map((v,j) => i === j ? bounded : v));
            }} />
        </label>)}
      </div>
      {kind==="rolling" && <div className="lab-window">
        <Plot demo={{...demo,rows:undefined}}/>
        <span>移动均值 · 至少 {option+2} 个有效月份</span>
      </div>}
    </div>
    <div aria-live="polite"><header><strong>输出示例</strong><span>随输入更新</span></header>
      <div className="lab-output"><Plot demo={demo}/><b key={demo.result}>{demo.result}</b></div>
      <p>{demo.explanation}</p>
      <Button type="primary" size="small" onClick={onUse}>用我的数据试试{chat?" · 对话配置":""}<ArrowRightOutlined/></Button>
    </div>
  </section>;
}
