import { useLayoutEffect, useRef } from "react";
import { Button, Modal, Select } from "antd";

interface Props {
  metric: string;
  field: string;
  fields: string[];
  draft: string;
  onDraftChange: (value: string) => void;
  disabled: boolean;
  onSave: (field: string) => void;
}

export default function GroupFieldEditor({
  metric, field, fields, draft, onDraftChange, disabled, onSave,
}: Props) {
  const blocked = disabled || draft === field || !fields.includes(draft);
  const dialog = useRef<ReturnType<typeof Modal.confirm> | null>(null);
  useLayoutEffect(() => () => {
    dialog.current?.destroy();
    dialog.current = null;
  }, [blocked, draft, field]);
  const impact = `引用共享指标「${metric}」的所有表和图都会按新字段统计，试跑和下次生成的报告也会改变。已有成品需重新生成。`;
  return (
    <div className="ins-field">
      <label>共享指标分组</label>
      <div className="ins-control">
        <Select aria-label="共享指标分组字段" size="small"
          value={draft} options={fields.map((value) => ({ value, label: value }))}
          disabled={disabled} onChange={onDraftChange} />
        <div className="ins-hint">{impact}</div>
        <Button size="small" disabled={blocked} onClick={() => {
          if (blocked || dialog.current) return;
          dialog.current = Modal.confirm({
            title: `从「${field}」改为按「${draft}」统计？`,
            content: impact,
            okText: "保存分组",
            cancelText: "取消",
            onOk: () => { if (dialog.current) onSave(draft); },
            afterClose: () => { dialog.current = null; },
          });
        }}>保存分组</Button>
      </div>
    </div>
  );
}
