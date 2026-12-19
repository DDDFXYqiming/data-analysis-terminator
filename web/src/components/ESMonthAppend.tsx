import { useState } from "react";
import { Alert, Button, Space } from "antd";
import { commitESMonthAppend, humanError, reviewESMonthAppend } from "../api";
import type { components } from "../api-types.gen";

type Schemas = components["schemas"];

export default function ESMonthAppend({ profile, endpoints, onBusy, onImported, onPreview }: {
  profile: string;
  endpoints: Schemas["ESMonthSource"];
  onBusy: (busy: boolean) => void;
  onImported: (outcome?: "uncertain") => void;
  onPreview: () => void;
}) {
  const { source, target } = endpoints;
  const [month, setMonth] = useState("");
  const [review, setReview] = useState<Schemas["ESMonthReview"]>();
  const [receipt, setReceipt] = useState<Schemas["ESMonthReceipt"]>();
  const [busy, setBusy] = useState<"review" | "commit">();
  const [error, setError] = useState("");

  const check = async () => {
    setError(""); setReview(undefined); setReceipt(undefined);
    setBusy("review"); onBusy(true);
    try {
      setReview(await reviewESMonthAppend(profile, { source, month }));
    } catch (err) {
      setError(humanError(err));
    } finally {
      setBusy(undefined); onBusy(false);
    }
  };

  const apply = async () => {
    if (!review?.review || busy) return;
    setError("");
    setBusy("commit"); onBusy(true);
    try {
      const out = await commitESMonthAppend(profile, { source, month, review: review.review });
      setReceipt(out);
      if (out.status !== "complete") onImported("uncertain");
      else if (out.added || out.verified) onImported();
    } catch (err) {
      // A lost response is not proof that nothing was written.
      onImported("uncertain");
      setError(humanError(err));
    } finally {
      setBusy(undefined); onBusy(false);
    }
  };

  return <section aria-label="从 Elasticsearch 补入月份">
    <p>从部署已授权的只读索引 <code>{source}</code> 补到当前方案 <code>{target}</code></p>
    <p className="inspect-note">一次只补一个缺失月份。已有月份和来源数据不会改动。同号多行按来源文档保留，不合并成一行</p>
    <Space wrap>
      <label htmlFor="es-append-month">待补月份</label>
      <input id="es-append-month" type="month" value={month} disabled={Boolean(busy)}
        onChange={event => {
          setMonth(event.target.value); setReview(undefined); setReceipt(undefined); setError("");
        }} />
      <Button disabled={!month || Boolean(busy)} loading={busy === "review"} onClick={() => void check()}>
        预检月份
      </Button>
    </Space>
    {error && <Alert type="error" showIcon title={error} />}
    {review && <>
      <p>目标已有月份：{review.targetMonths.length ? review.targetMonths.join("、") + (review.moreTargetMonths ? " 等" : "") : review.issues.length ? "未完成核对" : "无"}</p>
      <details open={Boolean(review.issues.length)}>
        <summary>字段核对（{review.fields.length} 项）</summary>
        <ul>{review.fields.map(field => <li key={field.target}>
          <code>{field.target}</code>：{field.handling === "derived" ? "按目标方案重新计算"
            : field.source ? "读取 " + field.source + " 后按目标类型转换"
            : field.handling === "month" ? "由所选月份补齐" : "无明确来源"}
        </li>)}</ul>
      </details>
      {review.issues.length > 0 && <Alert type="error" showIcon title="预检未通过，未写入"
        description={<ul>{review.issues.map((issue, i) => <li key={i}>{issue}</li>)}</ul>} />}
      {review.review && <p>{month} 来源 {review.rows} 行，目标已核对 {review.alreadyPresent} 行，预计新增 {review.estimatedNew} 行</p>}
      {review.review && review.estimatedNew > 0 && receipt?.status !== "complete" && <Button
        type="primary" disabled={Boolean(busy)} loading={busy === "commit"} onClick={() => void apply()}>
        {receipt ? "重试未完成记录" : "确认仅追加此月"}
      </Button>}
      {(receipt?.status === "complete" || review.review && review.estimatedNew === 0) && <Button onClick={onPreview}>
        重新取数查看统计结果
      </Button>}
      {receipt && <Alert showIcon type={receipt.status === "complete" ? "success" : "warning"}
        title={receipt.status === "complete" ? "月份已核对完成" : "尚未核对全部写入结果"}
        description={`本次确认新增 ${receipt.added} 行；目标已核对 ${receipt.verified}/${receipt.rows} 行。${
          receipt.status === "complete" ? "" : "可在此重试，仅补入仍缺失的记录。"
        }`} />}
    </>}
  </section>;
}
