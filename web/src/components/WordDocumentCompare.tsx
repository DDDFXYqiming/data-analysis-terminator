import { Alert, Button, Checkbox } from "antd";
import { useEffect, useRef, useState } from "react";
import type { components } from "../api-types.gen";

type Result = components["schemas"]["WordCompareResult"];
type Side = components["schemas"]["WordSectionSide"];
type Slot = "reference" | "delivery";
const labels = { reference: "参考稿", delivery: "已下载的成品" };
const types = { table: "表格", visual: "图形或图片", nested: "嵌套对象（人工核对）" };
const sectionStates = {
  matched: "已按标题配对", reference_only: "仅参考稿", delivery_only: "仅成品", ambiguous: "无法可靠配对",
};

function sectionName(side?: Side | null) {
  return side?.path.join(" / ") || "未编号正文";
}

function Inventory({ side, label }: { side?: Side | null; label: string }) {
  return <section aria-label={label + "图表结构"}>
    <strong>{label}：{side ? sectionName(side) : "未配对"}</strong>
    {side && (side.objects.length ? <ol>
      {side.objects.map((item, i) => <li key={i}>
        {types[item.kind]}
        {item.caption ? " · " + item.caption : item.kind !== "nested" ? " · 未识别题注" : ""}
        {item.kind === "table" && <> · {item.xmlRows} 原生行 · {item.repeatRows} 行标记为重复表头</>}
        {Boolean(item.repeatedLabels?.length) && <div>重复表头：{item.repeatedLabels?.join(" / ")}</div>}
      </li>)}
    </ol> : <p>未识别到独立图表</p>)}
  </section>;
}

function Review({ result }: { result: Result }) {
  const [onlyChanges, setOnlyChanges] = useState(true);
  const sections = onlyChanges
    ? result.sections.filter(s => s.state !== "matched" || s.findings.length > 0)
    : result.sections;
  const layout = onlyChanges ? result.layout.filter(row => row.state !== "same") : result.layout;
  const label = (totals: Result["referenceTotals"]) =>
    [totals.sections + " 个标题", totals.tables + " 张原生表", totals.visuals + " 个图形或图片"].join(" · ");
  return <section aria-label="Word 差异清单">
    <h4>参考稿与成品差异清单</h4>
    <p>参考稿：{label(result.referenceTotals)}<br/>成品：{label(result.deliveryTotals)}</p>
    <Alert type="warning" showIcon title="结构清单不等于内容和分页验收"
      description="业务数字、统计口径和实际分页请打开两份 Word 核对。"/>
    <Checkbox checked={onlyChanges} onChange={e => setOnlyChanges(e.target.checked)}>只看差异和待核对项</Checkbox>
    <h4>按章节和图表顺序</h4>
    {sections.length ? sections.map((item, i) => <details key={i}>
      <summary>{sectionStates[item.state]} · {sectionName(item.reference ?? item.delivery)}
        {item.findings.length ? " · " + item.findings.length + " 项" : " · 未发现结构差异"}</summary>
      {item.findings.length > 0 && <ul>{item.findings.map((line, i) => <li key={i}>{line}</li>)}</ul>}
      <Inventory side={item.reference} label="参考稿"/>
      <Inventory side={item.delivery} label="成品"/>
    </details>) : <p>当前可比较范围内没有章节或图表结构差异</p>}
    <h4>可读取的版式值</h4>
    {layout.length ? <ul>
      {layout.map(row => <li key={row.label}>
        {row.label}：参考 {row.reference ?? "未识别"} / 成品 {row.delivery ?? "未识别"}
        {row.state === "manual" && " · 待人工核对"}
      </li>)}
    </ul> : <p>{result.layout.length ? "未发现可读取版式差异" : "没有可比较的共同版式字段"}</p>}
    <details><summary>核对范围与限制</summary><ul>{result.warnings.map(item => <li key={item}>{item}</li>)}</ul></details>
  </section>;
}

export default function WordDocumentCompare({ disabled }: { disabled?: boolean }) {
  const [files, setFiles] = useState<Partial<Record<Slot, File>>>({});
  const [review, setReview] = useState<Result>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const current = useRef<AbortController | null>(null);
  const referenceInput = useRef<HTMLInputElement>(null);
  const deliveryInput = useRef<HTMLInputElement>(null);
  const inputs = { reference: referenceInput, delivery: deliveryInput };
  const choose = (slot: Slot, file?: File) => {
    current.current?.abort();
    setReview(undefined);
    setBusy(false);
    setError("");
    if (file && (!/\.docx$/i.test(file.name) || file.size > 16 * 1024 * 1024)) {
      setFiles(old => ({ ...old, [slot]: undefined }));
      setError(labels[slot] + "：请选择不超过 16 MiB 的 .docx 文件");
    } else {
      setFiles(old => ({ ...old, [slot]: file }));
    }
  };
  useEffect(() => () => current.current?.abort(), []);
  async function compare() {
    if (!files.reference || !files.delivery) return;
    current.current?.abort();
    const ctrl = new AbortController();
    current.current = ctrl;
    setError("");
    setReview(undefined);
    setBusy(true);
    try {
      const upload = new FormData();
      upload.set("reference", files.reference);
      upload.set("delivery", files.delivery);
      const response = await fetch("/api/word-style/compare", { method: "POST", body: upload, signal: ctrl.signal });
      const result = await response.json();
      if (!response.ok) throw Error(typeof result.detail === "string" ? result.detail : "无法核对这两份 Word");
      if (!ctrl.signal.aborted) setReview(result as Result);
    } catch (e) {
      if (!ctrl.signal.aborted) setError(e instanceof Error ? e.message : "无法核对这两份 Word");
    } finally {
      if (!ctrl.signal.aborted) setBusy(false);
    }
  }
  return <section className="output-word-import" aria-label="核对参考稿与 Word 成品">
    <h4>对照参考稿和已下载的 Word</h4>
    <p>只读取你选择的两份文件，不调整当前方案，也不读取报告档案。</p>
    {(["reference", "delivery"] as const).map(slot => <div key={slot}>
      <Button size="small" disabled={disabled} onClick={() => inputs[slot].current?.click()}>
        选择{labels[slot]}
      </Button>{" "}
      <span>{files[slot]?.name ?? "尚未选择"}</span>
      <input type="file" hidden ref={inputs[slot]} accept=".docx" aria-label={labels[slot]} disabled={disabled}
        onChange={e => {
          const file = e.currentTarget.files?.[0];
          e.currentTarget.value = "";
          if (file) choose(slot, file);
        }}/>
    </div>)}
    <Button size="small" loading={busy} disabled={disabled || !files.reference || !files.delivery}
      onClick={() => void compare()}>生成 Word 差异清单</Button>
    {error && <Alert type="error" showIcon title={error}/>}
    {review && <Review result={review}/>}
  </section>;
}
