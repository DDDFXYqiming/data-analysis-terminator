import { useEffect, useState } from "react";
import { Alert, Button, Spin } from "antd";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { artifactUrl } from "../api";

function Publication({text}:{text:string}) {
  const [dark,setDark]=useState(false);
  const headings=Array.from(text.matchAll(/^#{1,3} +(.+)$/gm));
  return <section className="publication-reader" data-night={dark}>
    <div className="document-controls">
      <label>目录 <select aria-label="定位报告章节" value="" onChange={e=>{
        const box=e.currentTarget.closest(".publication-reader")?.querySelector(".artifact-markdown");
        const target=box?.querySelectorAll("h1,h2,h3")[Number(e.target.value)];
        if(box && target) box.scrollTop+=target.getBoundingClientRect().top-box.getBoundingClientRect().top-16;
      }}><option value="" disabled>跳至章节</option>
        {headings.map((m,i)=><option key={i} value={i}>{m[1]}</option>)}
      </select></label>
      <Button size="small" type="text" aria-pressed={dark} onClick={()=>setDark(!dark)}>{dark?"浅色阅读":"深色阅读"}</Button>
    </div>
    <div className="artifact-markdown" tabIndex={0}>
      <ReactMarkdown remarkPlugins={[remarkGfm]} components={{
        table:({children})=><div className="md-scroll"><table>{children}</table></div>
      }}>{text}</ReactMarkdown>
    </div>
  </section>;
}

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

  return <Publication text={text}/>;
}
