import { useEffect, useState } from "react";
import { Alert, Button, Spin } from "antd";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { artifactUrl } from "../api";

/**
 * Markdown 成品：默认按文档渲染（GFM 表格可用），也可切到源码。
 *
 * 这里只吃后端生成本地文件，不把正文交给任何外部渲染服务；
 * raw HTML 不启用，正文里出现的 HTML 标签按文本显示，避免把报告内容当页面执行。
 */
export default function MarkdownArtifact({
  jobId,
  name,
  source,
}: {
  jobId: string;
  name: string;
  source: boolean;
}) {
  const [text, setText] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let alive = true;
    setText(null);
    setErr(null);
    fetch(artifactUrl(jobId, name))
      .then((r) => (r.ok ? r.text() : Promise.reject(new Error(`HTTP ${r.status}`))))
      .then((t) => alive && setText(t))
      .catch((e: any) => alive && setErr(String(e?.message || e)));
    return () => {
      alive = false;
    };
  }, [jobId, name, attempt]);

  if (err) {
    return (
      <Alert
        type="error"
        showIcon
        message={`Markdown 读取失败：${err}`}
        action={
          <Button size="small" onClick={() => setAttempt((n) => n + 1)}>
            重试
          </Button>
        }
      />
    );
  }
  if (text === null) return <Spin />;
  if (source) return <pre className="artifact-raw">{text}</pre>;

  return (
    <div className="artifact-markdown">
      <ReactMarkdown remarkPlugins={[remarkGfm]}>{text}</ReactMarkdown>
    </div>
  );
}
