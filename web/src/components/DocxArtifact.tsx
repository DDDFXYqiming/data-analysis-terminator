import { useEffect, useRef, useState } from "react";
import { Alert, Button, Spin } from "antd";
import { artifactUrl } from "../api";

export default function DocxArtifact({
  jobId,
  name,
  sourceUrl,
}: {
  jobId?: string;
  name?: string;
  sourceUrl?: string;
}) {
  const bodyRef = useRef<HTMLDivElement>(null);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let alive = true;
    let mount: HTMLDivElement | null = null;

    const run = async () => {
      const el = bodyRef.current;
      if (!el) {
        setLoading(false);
        return;
      }
      setLoading(true);
      setErr(null);
      el.innerHTML = "";
      mount = document.createElement("div");
      mount.className = "artifact-docx-mount";
      el.appendChild(mount);
      const target = mount;
      try {
        const res = await fetch(sourceUrl ?? artifactUrl(jobId ?? "", name ?? ""));
        if (!res.ok) {
          const detail = await res.json().catch(() => null);
          throw new Error(typeof detail?.detail === "string" ? detail.detail : `HTTP ${res.status}`);
        }
        const blob = await res.blob();
        const { renderAsync } = await import("docx-preview");
        if (!alive) return;
        await renderAsync(blob, target, undefined, {
          className: "artifact-docx-page",
          inWrapper: true,
          breakPages: true,
          ignoreLastRenderedPageBreak: true,
          useBase64URL: true,
          renderAltChunks: false,
        });
      } catch (e: any) {
        if (alive) setErr(String(e?.message || e));
      } finally {
        if (alive) setLoading(false);
      }
    };

    run();
    return () => {
      alive = false;
      mount?.remove();
    };
  }, [jobId, name, attempt, sourceUrl]);

  return (
    <div className="artifact-docx">
      <Alert
        type="info"
        showIcon
        className="artifact-note"
        message="DOCX 按自身版式渲染"
        description="浏览器用本机字体近似排版，分页和行距可能和 Word 不同，最终以 Word 为准。"
      />
      {err && (
        <Alert
          type="error"
          showIcon
          message={`DOCX 渲染失败：${err}`}
          action={
            <Button size="small" onClick={() => setAttempt((n) => n + 1)}>
              重试
            </Button>
          }
        />
      )}
      <div className="artifact-docx-stage">
        {loading && (
          <div className="artifact-docx-loading">
            <Spin />
          </div>
        )}
        <div ref={bodyRef} className="artifact-docx-body" />
      </div>
    </div>
  );
}
