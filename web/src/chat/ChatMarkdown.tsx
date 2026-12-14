import React from "react";

/**
 * 基础 Markdown 渲染。
 *
 * 只覆盖对话里真会用到的几种：**加粗**、`行内代码`、```代码块```、
 * 无序/有序列表、标题、段落。
 *
 * 为什么不引第三方库：
 * - 需求就这几种，`react-markdown` 连插件一起装是 100KB+ 的代价
 * - 更关键的是**安全**：这里全程构造 React 元素树，不用
 *   `dangerouslySetInnerHTML`，所以模型返回什么都不会被当成 HTML 执行。
 *   引库也要走同样的约束，不如自己写清楚。
 */

interface Props {
  text: string;
}

/** 处理一行里的 `行内代码` 和 **加粗**。 */
function renderInline(line: string, keyPrefix: string): React.ReactNode[] {
  const out: React.ReactNode[] = [];
  /*
   * 一次扫过去，避免嵌套替换带来的顺序问题（先替换 ** 再替换 ` 会把
   * 代码块里的星号也吃掉）。用交替匹配：行内代码优先级高于加粗。
   */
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

    // 代码块：``` 开头，吞到下一个 ``` 为止
    if (/^\s*```/.test(line)) {
      flushList();
      const lang = line.replace(/^\s*```/, "").trim();
      const buf: string[] = [];
      i += 1;
      while (i < lines.length && !/^\s*```/.test(lines[i])) {
        buf.push(lines[i]);
        i += 1;
      }
      // 跳过结束的 ```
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

    // 标题 ### / ## / #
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

    // 无序列表：- / *
    const ul = /^\s*[-*]\s+(.*)$/.exec(line);
    if (ul) {
      if (listBuf.length && listOrdered) flushList();
      listOrdered = false;
      listBuf.push(ul[1]);
      i += 1;
      continue;
    }

    // 有序列表：1. 2.
    const ol = /^\s*\d+\.\s+(.*)$/.exec(line);
    if (ol) {
      if (listBuf.length && !listOrdered) flushList();
      listOrdered = true;
      listBuf.push(ol[1]);
      i += 1;
      continue;
    }

    // 空行：结束列表，不产出元素
    if (!line.trim()) {
      flushList();
      i += 1;
      continue;
    }

    // 普通段落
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
