import { useEffect, useState } from "react";
import { Alert, Button, Spin } from "antd";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { artifactUrl } from "../api";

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
