import { ExclamationCircleOutlined } from "@ant-design/icons";
import { Popover } from "antd";
import type { ReferenceIssue } from "../findings";

// Only suppress the generated suffix in the interactive preview. Keep the
// original text, validation results and exported report intact.
export function previewCopy(row?: { text: string; issues: ReferenceIssue[] } | null) {
  return row?.issues.some(issue => issue.kind === "manual_review")
    ? row.text.replace(/〔手写内容待核对〕$/, "") : row?.text;
}

export function ReferenceNotes({ issues, at }: { issues: ReferenceIssue[]; at?: string }) {
  if (!issues.length) return null;
  const review = issues.filter(issue => issue.kind === "manual_review");
  const errors = issues.filter(issue => issue.kind !== "manual_review");
  return <>
    {review.length > 0 && <Popover arrow={false} trigger={['click']} placement="topLeft"
      content={<ul className="reference-review">{review.map((issue, i) =>
        <li key={i}>{at && `${at} · `}{issue.ref}</li>)}</ul>}>
      <button type="button" className="review-marker" aria-label="内容待核对" onClick={e => e.stopPropagation()}>
        <ExclamationCircleOutlined />
      </button>
    </Popover>}
    {errors.length > 0 && <ul className="reference-notes" aria-label="引用待核对">
      {errors.map(({ metric, ref, reason }, i) => <li key={i}>{at && `${at}：`}{metric && `${metric} · `}{ref} · {reason}</li>)}
    </ul>}
  </>;
}
