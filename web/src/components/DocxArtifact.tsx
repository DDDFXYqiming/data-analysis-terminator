import { useEffect, useRef, useState } from "react";
import { Alert, Button, Spin } from "antd";
import { artifactUrl } from "../api";

/**
 * DOCX 成品：本地懒加载 docx-preview，把 Word 文件按自身版式渲染出来。
 *
 * 浏览器没有 Word 的分页引擎，字体和纸张也未必一致，所以这里只做近似预览；
 * 分页差异在界面上明说，最终以 Word 打开为准。
 */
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
      /*
       * 每次渲染放进自己的 mount，而不是直接写 body。
       * 快速切文件时旧的一次 renderAsync 可能还没结束，它会写进已经被
       * 摘掉的节点，不会把新文件盖回旧内容。
       */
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
          // altChunk 允许把原始 HTML 塞进文档，预览不执行它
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
