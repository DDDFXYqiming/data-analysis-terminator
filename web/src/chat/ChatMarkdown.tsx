import { Component, lazy, memo, Suspense, useEffect, useId, useMemo, useRef, useState, type ReactNode } from "react";
import { Image } from "antd";
import {csvParseRows} from "d3-dsv";
import Markdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";
import remarkMath from "remark-math";
import rehypeRaw from "rehype-raw";
import rehypeSanitize from "rehype-sanitize";
import rehypeKatex from "rehype-katex";
import rehypeHighlight from "rehype-highlight";
import { localStyles, schema } from "./chatMarkup";
import "katex/dist/katex.min.css";
import "./ChatMarkdown.css";

const Diagram=lazy(()=>import("./ChatDiagram").then(m=>({default:m.ChatDiagram})));

function Picture({src,alt}:{src:string;alt:string}) {
  const [show,setShow]=useState(false);
  if(!/^https?:\/\//i.test(src)) return <span>{alt || "图片地址不可用"}</span>;
  return show ? <Image src={src} referrerPolicy="no-referrer" alt={alt} width="100%" /> :
    <button type="button" title={src} onClick={()=>setShow(true)}>加载外部图片 · {alt || "预览"}</button>;
}

function Snippet({lang,text,children}:{lang:string;text:string;children:ReactNode}) {
  const [status,setStatus]=useState("复制");
  const [numbers,setNumbers]=useState(false);
  async function copy(){
    try {await navigator.clipboard.writeText(text);setStatus("已复制")}
    catch {setStatus("请手动复制")}
    setTimeout(()=>setStatus("复制"),2000);
  }
  const code=<div className="chat-snippet">
    <div><strong>{lang || "代码"}</strong>
      <button type="button" aria-pressed={numbers} onClick={()=>setNumbers(!numbers)}>行号</button>
      <button type="button" onClick={copy}>{status}</button>
    </div>
    <pre>{numbers && <span aria-hidden="true">{text.split("\n").map((_,i)=>i+1).join("\n")}</span>}{children}</pre>
  </div>;
  if(lang==="csv" && text.length<60000) {
    const [headers,...rows]=csvParseRows(text);
    if(headers?.length && headers.length<=50 && rows.length<=250 && rows.every(r=>r.length===headers.length)) return <>
      <div className="chat-table" tabIndex={0}><table>
        <thead><tr>{headers.map((cell,i)=><th key={i}>{cell}</th>)}</tr></thead>
        <tbody>{rows.map((row,i)=><tr key={i}>{row.map((v,j)=><td key={j}>{v}</td>)}</tr>)}</tbody>
      </table></div><details><summary>CSV 原文</summary>{code}</details>
    </>;
  }
  return lang==="mermaid" ? <>
    <Suspense fallback={<p>加载图表…</p>}><Diagram source={text}/></Suspense>
    <details><summary>图表源代码</summary>{code}</details>
  </> : code;
}

function plain(node:{value?:unknown;children?:unknown[]}):string {
  return typeof node.value==="string"?node.value:node.children?.map(child=>plain(child as typeof node)).join("") ?? "";
}

function renderComponents(prefix:string,pending:boolean):Components {
  return {
  table:({children})=><div className="chat-table" tabIndex={0}><table>{children}</table></div>,
  a:({href,children,id})=>href && /^(https?:\/\/|mailto:|#)/i.test(href)
    ? <a id={id} href={href.startsWith("#")?"#"+prefix+href.slice(1):href} target={href.startsWith("#")?undefined:"_blank"} rel="noopener noreferrer">{children}</a>
    : <span>{children}</span>,
  img:({src,alt})=><Picture key={String(src)} src={typeof src==="string"?src:""} alt={alt??""}/>,
  pre:({node,children})=>{
    const code=node?.children[0];
    const lang=code?.type==="element"?String(code.properties.className).match(/language-([\w+-]+)/)?.[1]:"";
    if(pending && lang==="mermaid") return <p>正在接收图表…</p>;
    return <Snippet lang={lang??""} text={node?plain(node).replace(/\n$/,""):""}>{children}</Snippet>;
  },
  };
}

class MessageBoundary extends Component<{children:ReactNode;text:string}> {
  state={failed:false};
  static getDerivedStateFromError(){return {failed:true}}
  render(){return this.state.failed?<div className="chat-user-text">{this.props.text}</div>:this.props.children}
}

export const ChatMarkdown=memo(function ChatMarkdown({text,pending=false}:{text:string;pending?:boolean}) {
  const [partial,setPartial]=useState(text);
  const latest=useRef(text);
  useEffect(()=>{latest.current=text},[text]);
  useEffect(()=>{
    if(!pending) return;
    const timer=setInterval(()=>setPartial(latest.current),180);
    return ()=>clearInterval(timer);
  },[pending]);
  return <RenderedMessage text={pending?partial:text} pending={pending}/>;
});

const RenderedMessage=memo(function RenderedMessage({text,pending}:{text:string;pending:boolean}) {
  const prefix="dat-"+useId()+"-";
  const components=useMemo(()=>renderComponents(prefix,pending),[prefix,pending]);
  return <div className="chat-markdown"><MessageBoundary text={text}>
    <Markdown remarkPlugins={[remarkGfm,remarkMath]}
      rehypePlugins={[rehypeRaw,localStyles,[rehypeSanitize,{...schema,clobberPrefix:prefix}],
        [rehypeKatex,{trust:false,maxSize:12,maxExpand:500,strict:"ignore"}],
        [rehypeHighlight,{plainText:["mermaid","math"]}]]}
      remarkRehypeOptions={{footnoteLabel:"脚注"}}
      components={components}>{text}</Markdown>
  </MessageBoundary></div>;
});
