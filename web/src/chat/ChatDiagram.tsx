import { useEffect, useRef, useState } from "react";
import mermaidUrl from "mermaid/dist/mermaid.min.js?url";

export function ChatDiagram({source}:{source:string}) {
  const frame=useRef<HTMLIFrameElement>(null);
  const [height,setHeight]=useState(150);
  useEffect(()=>{
    const el=frame.current;
    if(!el) return;
    const nonce=crypto.getRandomValues(new Uint32Array(4)).join("");
    const url=new URL(mermaidUrl,location.href).href;
    const receive=(event:MessageEvent)=>{
      if(event.source!==el.contentWindow || event.data?.key!==nonce) return;
      if(event.data.ready) {
        const css=getComputedStyle(el);
        el.contentWindow?.postMessage({source,accent:css.getPropertyValue("--primary").trim(),
          ink:css.getPropertyValue("--ink").trim(),fill:css.getPropertyValue("--selection").trim()},"*");
      } else if(Number.isFinite(event.data.height)) setHeight(Math.max(90,Math.min(480,event.data.height)));
    };
    window.addEventListener("message",receive);
    function render(){
      el!.srcdoc=String.raw`<!doctype html><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="default-src 'none';script-src 'nonce-${nonce}';style-src 'unsafe-inline';base-uri 'none';form-action 'none'">
        <style>body{margin:0;font:13px system-ui;color:#465b6b}svg{display:block;max-width:none!important}a{pointer-events:none}</style>
        <div>正在绘制图表…</div>
        <script nonce="${nonce}" src="${url}"></script>
        <script nonce="${nonce}">
        const key="${nonce}",root=document.querySelector("div");
        addEventListener("message",async e=>{
          if(e.source!==parent)return;
          const {source,accent,ink,fill}=e.data;
          try{
            if(source.length>24000||/%%\s*\{|^\s*---|^\s*click\s/im.test(source))throw Error();
            mermaid.initialize({startOnLoad:false,securityLevel:"strict",suppressErrorRendering:true,theme:"base",
              themeVariables:{primaryColor:fill,primaryTextColor:ink,primaryBorderColor:accent,lineColor:accent,fontSize:"13px"},
              flowchart:{htmlLabels:false}});
            const {svg}=await mermaid.render("diagram",source);
            root.innerHTML=svg;
            const chart=root.querySelector("svg");
            chart.querySelectorAll("a").forEach(a=>a.replaceWith(...a.childNodes));
            const box=chart.viewBox.baseVal;
            if(box.width>0){
              const ratio=/^\s*pie\b/i.test(source)?Math.min(1,innerWidth/box.width):1;
              chart.setAttribute("width",box.width*ratio);chart.setAttribute("height",box.height*ratio);
            }
          }catch{root.textContent="图表未能绘制，请展开查看源代码。"}
          parent.postMessage({key,height:root.offsetHeight+20},"*");
        },{once:true});
        parent.postMessage({key,ready:true},"*");
        </script>`;
    }
    const theme=new MutationObserver(render);

    const visible=new IntersectionObserver(entries=>{
      if(entries.some(e=>e.isIntersecting)){visible.disconnect();theme.observe(document.documentElement,{attributes:true,attributeFilter:["data-skin"]});render()}
    },{rootMargin:"240px"});
    visible.observe(el);
    return ()=>{visible.disconnect();theme.disconnect();window.removeEventListener("message",receive)};
  },[source]);
  return <iframe ref={frame} sandbox="allow-scripts" title="Mermaid 图表" style={{height,width:"100%",border:0}}/>;
}
