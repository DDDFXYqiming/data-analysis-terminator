import React from "react";


interface Props {
  text: string;
}

function renderInline(line: string, keyPrefix: string): React.ReactNode[] {
  const out: React.ReactNode[] = [];
  const re = /(`[^`]+`|\*\*[^*]+\*\*)/g;
  let last = 0;
  let m: RegExpExecArray | null;
  let i = 0;
  while ((m = re.exec(line)) !== null) {
    if (m.index > last) out.push(line.slice(last, m.index));
    const token = m[0];
    if (token.startsWith("`")) {
      out.push(
        <code className="chat-code-inline" key={`${keyPrefix}-c${i}`}>
          {token.slice(1, -1)}
        </code>
      );
    } else {
      out.push(<strong key={`${keyPrefix}-b${i}`}>{token.slice(2, -2)}</strong>);
    }
    last = m.index + token.length;
    i += 1;
  }
  if (last < line.length) out.push(line.slice(last));
  return out;
}

export function ChatMarkdown({ text }: Props) {
  const blocks: React.ReactNode[] = [];
  const lines = text.split("\n");

  let i = 0;
  let listBuf: string[] = [];
  let listOrdered = false;

  const flushList = () => {
    if (!listBuf.length) return;
    const items = listBuf.map((item, idx) => (
      <li key={`li-${blocks.length}-${idx}`}>{renderInline(item, `li-${blocks.length}-${idx}`)}</li>
    ));
    blocks.push(
      listOrdered ? (
        <ol className="chat-list" key={`ol-${blocks.length}`}>
          {items}
        </ol>
      ) : (
        <ul className="chat-list" key={`ul-${blocks.length}`}>
          {items}
        </ul>
      )
    );
    listBuf = [];
  };

  while (i < lines.length) {
    const raw = lines[i];
    const line = raw.replace(/\s+$/, "");

    if (/^\s*```/.test(line)) {
      flushList();
      const lang = line.replace(/^\s*```/, "").trim();
      const buf: string[] = [];
      i += 1;
      while (i < lines.length && !/^\s*```/.test(lines[i])) {
        buf.push(lines[i]);
        i += 1;
      }
      if (i < lines.length) i += 1;
      blocks.push(
        <div className="chat-codeblock-wrap" key={`pre-${blocks.length}`}>
          {lang && <span className="chat-codeblock-lang">{lang}</span>}
          <pre className="chat-codeblock">
            <code>{buf.join("\n")}</code>
          </pre>
        </div>
      );
      continue;
    }

    const h = /^(#{1,3})\s+(.*)$/.exec(line);
    if (h) {
      flushList();
      const level = h[1].length;
      const content = renderInline(h[2], `h-${blocks.length}`);
      const cls = `chat-h chat-h${level}`;
      blocks.push(
        level === 1 ? (
          <h3 className={cls} key={`h-${blocks.length}`}>{content}</h3>
        ) : level === 2 ? (
          <h4 className={cls} key={`h-${blocks.length}`}>{content}</h4>
        ) : (
          <h5 className={cls} key={`h-${blocks.length}`}>{content}</h5>
        )
      );
      i += 1;
      continue;
    }

    const ul = /^\s*[-*]\s+(.*)$/.exec(line);
    if (ul) {
      if (listBuf.length && listOrdered) flushList();
      listOrdered = false;
      listBuf.push(ul[1]);
      i += 1;
      continue;
    }

    const ol = /^\s*\d+\.\s+(.*)$/.exec(line);
    if (ol) {
      if (listBuf.length && !listOrdered) flushList();
      listOrdered = true;
      listBuf.push(ol[1]);
      i += 1;
      continue;
    }

    if (!line.trim()) {
      flushList();
      i += 1;
      continue;
    }

    flushList();
    blocks.push(
      <p className="chat-p" key={`p-${blocks.length}`}>
        {renderInline(line, `p-${blocks.length}`)}
      </p>
    );
    i += 1;
  }
  flushList();

  return <div className="chat-markdown">{blocks}</div>;
}
