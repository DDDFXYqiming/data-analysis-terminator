import { useEffect, useRef, useState } from "react";
import { CopyOutlined, MessageOutlined } from "@ant-design/icons";
import { message } from "antd";

interface Quote {
  text: string;
  id: string;
  x: number;
  y: number;
}

export function ReadingTools({ root, onQuote }: {
  root: React.RefObject<HTMLElement | null>;
  onQuote?: (id: string, text: string) => void;
}) {
  const [quote, setQuote] = useState<Quote | null>(null);
  const toolbar = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const pane = root.current;
    if (!pane) return;
    const clear = () => setQuote(null);
    const select = () => {
      const selection = window.getSelection();
      if (!selection?.rangeCount || selection.isCollapsed) return clear();
      const range = selection.getRangeAt(0);
      const parent = range.commonAncestorContainer;
      const card = (parent instanceof Element ? parent : parent.parentElement)?.closest<HTMLElement>(".block-card");
      const text = selection.toString().trim();
      if (!card?.dataset.sortId || !pane.contains(card) || !text) return clear();
      const box = range.getBoundingClientRect();
      const area = pane.getBoundingClientRect();
      if (box.bottom < area.top || box.top > area.bottom) return clear();
      const above = box.top - 46;
      const y = above >= area.top ? above : Math.min(innerHeight - 44, box.bottom + 8);
      const x = Math.max(8, Math.min((box.left + box.right) / 2 - 84, innerWidth - 196));
      setQuote({ text, id: card.dataset.sortId, x, y });
    };
    const key = (event: KeyboardEvent) => {
      if (event.key === "Escape") clear();
      if (event.type === "keyup" && event.shiftKey && /^(Arrow(Left|Right|Up|Down)|Home|End|PageUp|PageDown)$/.test(event.key)) select();
    };
    const outside = (event: PointerEvent) => {
      if (!toolbar.current?.contains(event.target as Node)) clear();
    };
    pane.addEventListener("pointerup", select);
    document.addEventListener("keydown", key);
    document.addEventListener("keyup", key);
    document.addEventListener("pointerdown", outside);
    document.addEventListener("scroll", clear, true);
    window.addEventListener("resize", clear);
    return () => {
      pane.removeEventListener("pointerup", select);
      document.removeEventListener("keydown", key);
      document.removeEventListener("keyup", key);
      document.removeEventListener("pointerdown", outside);
      document.removeEventListener("scroll", clear, true);
      window.removeEventListener("resize", clear);
    };
  }, [root]);
  if (!quote) return null;
  return <div className="reading-tools" role="group" aria-label="选中文字" ref={toolbar}
    style={{ left: quote.x, top: quote.y }} onMouseDown={e => e.preventDefault()}>
    <button onClick={async () => {
      try { await navigator.clipboard.writeText(quote.text); setQuote(null); message.success("已复制"); }
      catch { message.info("请直接按 Ctrl+C 复制所选文字"); }
    }}><CopyOutlined />复制</button>
    {onQuote && <button onClick={() => {
      onQuote(quote.id, quote.text);
      setQuote(null);
    }}><MessageOutlined />引用到对话</button>}
  </div>;
}
