import { useRef, useState } from "react";
import { Alert, Button, Checkbox, Input, Modal, Space } from "antd";
import { profileImportRequest, type ProfileImportReview } from "../api";

type Props = { onClose: () => void; onSaved: () => void; onOpen: (name: string) => void };
type Selection = { files: File[]; label: string; directory: boolean };

function defaultName(label: string) {
  const value = label.replace(/\.zip$/i, "").toLowerCase().replace(/[^a-z0-9_]+/g, "_")
    .replace(/^_+|_+$/g, "");
  return /^[a-z][a-z0-9_]{1,48}$/.test(value) ? value : "imported_profile";
}

export default function ProfileImportModal({ onClose, onSaved, onOpen }: Props) {
  const folder = useRef<HTMLInputElement>(null);
  const zip = useRef<HTMLInputElement>(null);
  const [selected, setSelected] = useState<Selection>();
  const [name, setName] = useState("");
  const [sourceIndex, setSourceIndex] = useState("");
  const [isElastic, setIsElastic] = useState(false);
  const [review, setReview] = useState<ProfileImportReview>();
  const [confirmed, setConfirmed] = useState(false);
  const [saved, setSaved] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const running = useRef(false);
  const reset = () => { setReview(undefined); setConfirmed(false); setError(""); };

  function select(list: FileList | null, directory: boolean) {
    if (running.current) return;
    const files = Array.from(list ?? []);
    if (!files.length) return;
    const label = directory ? files[0].webkitRelativePath.split("/")[0] : files[0].name;
    setSelected(undefined);
    setSourceIndex("");
    setIsElastic(false);
    reset();
    if (files.length > 160 || files.reduce((sum, item) => sum + item.size, 0) > 16 * 1024 * 1024) {
      setError("请选择不超过 160 个文件、共 16 MB 的方案目录或 ZIP");
      return;
    }
    setSelected({ files, directory, label });
    setName(defaultName(label));
  }

  async function submit() {
    if (running.current || !selected || !name.trim()) return;
    running.current = true;
    setBusy(true);
    setError("");
    try {
      if (review) {
        const receipt = await profileImportRequest(selected.files, selected.directory, name, sourceIndex, review, confirmed);
        setSaved(receipt.name);
        onSaved();
      } else {
        const checked = await profileImportRequest(selected.files, selected.directory, name, sourceIndex);
        setIsElastic(checked.engine === "elasticsearch");
        setReview(checked);
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : "操作失败，请稍后再试");
      setReview(undefined);
      setConfirmed(false);
    } finally {
      running.current = false;
      setBusy(false);
    }
  }

  const blocked = review?.findings.some(item => item.level === "error");
  return <Modal open title="导入已有方案" onCancel={busy ? undefined : onClose}
    closable={!busy} keyboard={!busy} mask={{ closable: !busy }} width={660}
    footer={saved ? [
      <Button key="close" onClick={onClose}>完成</Button>,
      <Button key="open" type="primary" onClick={() => onOpen(saved)}>打开编辑</Button>,
    ] : [
      <Button key="cancel" disabled={busy} onClick={onClose}>取消</Button>,
      <Button key="action" type="primary" loading={busy}
        disabled={!selected || !name.trim() || !!(review && (blocked || !confirmed))}
        onClick={() => void submit()}>{review ? "确认导入为新方案" : "预检方案"}</Button>,
    ]}>
    {saved ? <Alert type="success" showIcon title={"已导入方案 " + saved}
      description="导入没有读取业务数据或调用模型。开始取数或生成前，请先通过「方案 → 查看数据来源与范围」核对本机连接和账期。" />
      : <Space orientation="vertical" size={12} style={{ width: "100%" }}>
        <p>选择原 DAT 方案目录或 ZIP。导入只复制方案配置，不导入业务数据，也不会连接旧机器。</p>
        <Space wrap>
          <Button disabled={busy} onClick={() => folder.current?.click()}>选择方案目录</Button>
          <Button disabled={busy} onClick={() => zip.current?.click()}>选择 ZIP</Button>
          <span>{selected?.label || "尚未选择文件"}</span>
        </Space>
        <input hidden type="file" multiple ref={folder} aria-label="方案目录文件"
          {...{ webkitdirectory: "" }} onChange={e => { select(e.currentTarget.files, true); e.currentTarget.value = ""; }} />
        <input hidden type="file" ref={zip} accept=".zip" aria-label="方案 ZIP 文件"
          onChange={e => { select(e.currentTarget.files, false); e.currentTarget.value = ""; }} />
        {selected && <label>新方案标识
          <Input value={name} disabled={busy} maxLength={49} onChange={e => { setName(e.target.value); reset(); }} />
        </label>}
        {selected && isElastic && <label>本机已授权的 Elasticsearch 索引（可改）
          <Input value={sourceIndex} placeholder={review?.index || "请输入索引名"}
            disabled={busy} maxLength={255} onChange={e => { setSourceIndex(e.target.value); reset(); }} />
        </label>}
        {error && <Alert type="error" showIcon title={error} />}
        {review && <>
          <Alert type={blocked ? "error" : "info"} showIcon
            title={blocked ? "预检发现需要修正的问题" : "预检完成"}
            description={<>
              <div>方案：{review.title}（{review.name}）</div>
              {review.renamed && <div>原名已存在，导入会另存为 {review.name}，不会覆盖原方案</div>}
              <div>数据源：{review.engine === "duckdb" ? "本地数据集" : "Elasticsearch · " + (review.index || "未指定索引")}</div>
              <div>账期：{review.period}</div>
              <div>{review.counts.chapters} 章 / {review.counts.sections} 节 / {review.counts.metrics} 个指标 / {review.counts.ledgers} 张台账</div>
            </>} />
          {!!review.findings.length && <ul style={{ paddingInlineStart: 22 }}>
            {review.findings.map((item, index) => <li key={index}>
              {item.level === "error" ? "需修正" : "提醒"} · {item.location}：{item.message}
            </li>)}
          </ul>}
          <details><summary>将导入 {review.files.length} 个文件</summary><ul>
            {review.files.map(path => <li key={path}>{path}</li>)}
          </ul></details>
          {!!review.skipped.length && <details><summary>跳过 {review.skipped.length} 个备份、数据或非方案文件</summary><ul>
            {review.skipped.map(path => <li key={path}>{path}</li>)}
          </ul></details>}
          {!blocked && <Checkbox checked={confirmed} disabled={busy} onChange={e => setConfirmed(e.target.checked)}>
            我已核对上面的数据源类型和账期，取数前会确认本机授权及数据范围
          </Checkbox>}
        </>}
      </Space>}
  </Modal>;
}
