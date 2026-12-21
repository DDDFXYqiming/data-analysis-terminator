import { useLayoutEffect, useRef, useState } from "react";

type Rect = { left:number; top:number; width:number; height:number };
type Bounds = { width:number; height:number };
const key = "terminator.chat-window.v1";
const margin = 12;
const clamp = (n:number, lo:number, hi:number) => Math.max(lo, Math.min(n, hi));

function read(): Rect | null {
  try {
    const p = JSON.parse(localStorage.getItem(key) || "null");
    if (p && [p.left,p.top,p.width,p.height].every(Number.isFinite)) return p;
  } catch {}
  return null;
}

function fit(bounds:Bounds, saved:Rect|null, full:boolean): Rect {
  const w = bounds.width - margin*2, h = bounds.height - margin*2;
  const width = full ? w : clamp(saved?.width ?? 396, 336, w);
  const height = full ? h : clamp(saved?.height ?? Math.min(548, h-58), 340, h);
  return {
    width, height,
    left:clamp(saved?.left ?? bounds.width-width-margin,margin,bounds.width-width-margin),
    top:clamp(saved?.top ?? margin,margin,bounds.height-height-margin),
  };
}

function move(p:Rect, bounds:Bounds, edge:string, x:number, y:number, snap:boolean) {
  const maxX = bounds.width-margin, maxY = bounds.height-margin;
  const limit = (n:number, lo:number, hi:number) => {
    const v = clamp(n,lo,hi);
    return snap && v-lo<8 ? lo : snap && hi-v<8 ? hi : v;
  };
  if (!edge) return {...p,left:limit(p.left+x,margin,maxX-p.width),top:limit(p.top+y,margin,maxY-p.height)};
  const right = p.left+p.width, bottom = p.top+p.height;
  const left = edge.includes("w") ? limit(p.left+x,margin,right-336) : p.left;
  const top = edge.includes("n") ? limit(p.top+y,margin,bottom-340) : p.top;
  return {left,top,
    width:(edge.includes("e") ? limit(right+x,p.left+336,maxX) : right)-left,
    height:(edge.includes("s") ? limit(bottom+y,p.top+340,maxY) : bottom)-top};
}

export function useFreePanel(enabled:boolean) {
  const ref = useRef<HTMLElement>(null);
  const [bounds,setBounds] = useState<Bounds>({width:0,height:0});
  const [saved,setSaved] = useState(read);
  const [full,setFull] = useState(false);
  const [live,setLive] = useState<Rect|null>(null);
  const drag = useRef<{start:Rect; x:number; y:number; id:number; edge:string; last:Rect}|null>(null);
  const cancel = () => { drag.current=null; setLive(null); };
  useLayoutEffect(()=>{
    const body = ref.current?.closest<HTMLElement>(".app-body");
    if (!enabled || !body) { cancel();setFull(false);return; }
    const update = () => {
      if (!body.clientWidth || !body.clientHeight) return;
      cancel();
      setBounds({width:body.clientWidth,height:body.clientHeight});
    };
    const escape = (e:KeyboardEvent) => {
      if (e.key==="Escape" && drag.current) { e.preventDefault(); e.stopPropagation(); cancel(); }
    };
    update();
    const observer=new ResizeObserver(update);
    observer.observe(body);
    window.addEventListener("keydown",escape,true);
    window.addEventListener("blur",cancel);
    return ()=>{observer.disconnect();window.removeEventListener("keydown",escape,true);window.removeEventListener("blur",cancel);};
  },[enabled]);
  const active=enabled && bounds.width>=360 && bounds.height>=364;
  const rect=live ?? fit(bounds,saved,full);
  const commit=(p:Rect|null)=>{
    setSaved(p);
    try { if(p)localStorage.setItem(key,JSON.stringify(p));else localStorage.removeItem(key); } catch {}
  };
  const toggle=()=>{cancel();setFull(v=>!v)};
  const reset=()=>{cancel();setFull(false);commit(null)};
  const handle=(edge:string)=>({
    onPointerDown(e:React.PointerEvent<HTMLElement>){
      if(!active || full || drag.current || e.button!==0 || !e.isPrimary)return;
      e.preventDefault();
      e.currentTarget.setPointerCapture(e.pointerId);
      drag.current={start:rect,last:rect,id:e.pointerId,x:e.clientX,y:e.clientY,edge};
      setLive(rect);
    },
    onPointerMove(e:React.PointerEvent<HTMLElement>){
      const d=drag.current;
      if(!d || d.id!==e.pointerId)return;
      d.last=move(d.start,bounds,d.edge,e.clientX-d.x,e.clientY-d.y,true);
      setLive(d.last);
    },
    onPointerUp(e:React.PointerEvent<HTMLElement>){
      const d=drag.current;
      if(d && d.id===e.pointerId){commit(d.last);cancel()}
    },
    onLostPointerCapture:cancel,
    onPointerCancel:cancel,
  });
  const keyboard=(e:React.KeyboardEvent)=>{
    if(!active || full || drag.current || !["ArrowLeft","ArrowRight","ArrowUp","ArrowDown"].includes(e.key))return;
    e.preventDefault();
    const step=e.altKey?1:16;
    const x=e.key==="ArrowLeft"?-step:e.key==="ArrowRight"?step:0;
    const y=e.key==="ArrowUp"?-step:e.key==="ArrowDown"?step:0;
    commit(move(rect,bounds,e.shiftKey?"se":"",x,y,false));
  };
  const aligned=live && (rect.left===margin || rect.top===margin ||
    rect.left+rect.width===bounds.width-margin || rect.top+rect.height===bounds.height-margin);
  return {ref,active,style:active?rect:undefined,full,toggle,reset,handle,keyboard,dragging:!!live,aligned};
}
