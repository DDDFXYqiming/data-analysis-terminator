import { Alert, Button } from "antd";
import { useEffect, useRef, useState } from "react";
import type { WordStylePreview } from "../wordStyle";
import WordDocumentCompare from "./WordDocumentCompare";

function fontSummary(font: NonNullable<WordStylePreview["body"]>) {
  return [
    font.asiatype && `中文 ${font.asiatype}`,
    font.latin && `西文 ${font.latin}`,
    font.size != null && `${font.size} 磅`,
    font.line_spacing_pt ? `固定行距 ${font.line_spacing_pt} 磅`
      : font.line_spacing != null && `行距 ${font.line_spacing} 倍`,
    font.first_line_chars != null && `首行缩进 ${font.first_line_chars} 字`,
    font.space_before_pt != null && `段前 ${font.space_before_pt} 磅`,
    font.space_after_pt != null && `段后 ${font.space_after_pt} 磅`,
    font.align && ({ left: "左对齐", right: "右对齐", center: "居中", justify: "两端对齐" })[font.align],
    font.bold != null && (font.bold ? "加粗" : "不加粗"),
  ].filter((value): value is string => typeof value === "string").join(" · ");
}

export default function WordStyleImport({ disabled, onApply }: {
  disabled?: boolean;
  onApply: (result: WordStylePreview) => void;
}) {
  const input = useRef<HTMLInputElement>(null);
  const current = useRef<AbortController | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [applied, setApplied] = useState(false);
  const [preview, setPreview] = useState<WordStylePreview>();
  useEffect(() => () => current.current?.abort(), []);
  const load = async (file: File) => {
    current.current?.abort();
    setPreview(undefined);
    setError("");
    setApplied(false);
    if (!/\.docx$/i.test(file.name) || file.size > 16 * 1024 * 1024) {
      setBusy(false);
      setError("请选择不超过 16 MiB 的 .docx 文件");
      return;
    }
    const controller = new AbortController();
    current.current = controller;
    setBusy(true);
    try {
      const data = new FormData();
      data.append("file", file);
      const response = await fetch("/api/word-style/preview", { method: "POST", body: data, signal: controller.signal });
      const result = await response.json();
      if (!response.ok) throw Error(typeof result.detail === "string" ? result.detail : "无法读取参考 Word 版式");
      if (!controller.signal.aborted) setPreview(result as WordStylePreview);
    } catch (e) {
      if (!controller.signal.aborted) setError(e instanceof Error ? e.message : "无法读取参考 Word 版式");
    } finally {
      if (!controller.signal.aborted) setBusy(false);
    }
  };
  return <><section className="output-word-import" aria-label="复用参考 Word 版式">
    <Button size="small" loading={busy} disabled={disabled} onClick={() => input.current?.click()}>从参考 Word 预览版式</Button>
    <input ref={input} type="file" hidden accept=".docx" aria-label="选择参考 Word"
      onChange={e => {
        const file = e.currentTarget.files?.[0];
        e.currentTarget.value = "";
        if (file) void load(file);
      }}/>
    {error && <Alert type="error" showIcon title={error}/>}
    {applied && <span role="status">已应用到排版草稿，保存设置后生效</span>}
    {preview && <section aria-label="参考 Word 版式预览">
      <h4>参考 Word 版式预览</h4>
      <p>仅列出会应用的设置。未列出的设置沿用当前方案，应用后仍需保存。</p>
      <dl>
        {preview.page?.size && <><dt>纸张</dt><dd>{preview.page.size}</dd></>}
        {preview.page?.margin_cm && <><dt>上／下／左／右页边距</dt><dd>{preview.page.margin_cm.join(" / ")} cm</dd></>}
        {preview.body && <><dt>正文</dt><dd>{fontSummary(preview.body)}</dd></>}
        {Object.entries(preview.headings).map(([level, font]) =>
          <div key={level}><dt>{["报告标题", "章标题", "小节标题", "下一级标题"][Number(level) - 1]}</dt>
            <dd>{fontSummary(font)}</dd></div>)}
        {preview.table && <><dt>跨页重复表头</dt><dd>{preview.table.repeat_header_row ? "开启"
          : "关闭。保留现有续表配置，但依赖重复表头的续表提示将不会显示。"}</dd></>}
        {preview.footer && <><dt>页码</dt><dd>{preview.footer.page_number ? "开启" : "关闭"}</dd></>}
      </dl>
      <ul>{preview.warnings.map(warning => <li key={warning}>{warning}</li>)}</ul>
      <Button size="small" type="primary" disabled={disabled} onClick={() => { onApply(preview); setPreview(undefined); setApplied(true); }}>
        应用到排版草稿
      </Button>{" "}
      <Button size="small" onClick={() => setPreview(undefined)}>不应用</Button>
    </section>}
  </section><WordDocumentCompare disabled={disabled}/></>;
}
