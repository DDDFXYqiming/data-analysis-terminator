import "./RenameProfileModal.css";
import { useLayoutEffect, useRef, useState } from "react";
import { Button, Input, Modal, message, type InputRef } from "antd";
import { CopyOutlined } from "@ant-design/icons";
import { humanError, renameProfile } from "../api";
import type { ProfileMeta } from "../types";

type Props = {
  profile: string;
  profiles: ProfileMeta[];
  profileTitle: string;
  initialTitle?: string;
  blocked: boolean;
  onClose: () => void;
  afterClose: () => void;
  onRenamed: (title?: string) => Promise<void>;
};

export default function RenameProfileModal({
  profile, profiles, profileTitle, initialTitle, blocked, onClose, afterClose, onRenamed,
}: Props) {
  const renameInput = useRef<InputRef>(null);
  const [renameDraft, setRenameDraft] = useState("");
  const [renameBusy, setRenameBusy] = useState(false);
  useLayoutEffect(() => {
    if (initialTitle !== undefined) setRenameDraft(initialTitle);
  }, [initialTitle]);
  const renameError = (() => {
    const t = renameDraft.trim();
    if (!t) return "显示名不能为空";
    if (t.length > 50) return `最多 50 个字（现在 ${t.length} 个）`;
    if (t.includes("..") || t.includes("{report_period}")) {
      return "显示名不能包含 .. 或日期占位符 {report_period}";
    }
    const bad = [...new Set(t.split("").filter((c) => '/\\:*?"<>|'.includes(c) || c.charCodeAt(0) < 32))];
    if (bad.length) return `不能用这些字符：${bad.join(" ")}`;
    if (t === profileTitle) return "";
    const lower = t.toLowerCase();
    const dup = profiles.find(
      (p) => p.name !== profile && (p.description || "").toLowerCase() === lower
    );
    if (dup) return `已经有 profile 叫这个名了（${dup.name}）`;
    return "";
  })();
  const renameInFlight = useRef(false);

  const submitRename = async () => {
    if (!profile || renameInFlight.current || renameError || renameDraft.trim() === profileTitle) return;
    const title = renameDraft.trim();
    if (blocked) { message.info("先处理草稿，再修改方案名"); return; }
    renameInFlight.current = true;
    setRenameBusy(true);
    try {
      const res = await renameProfile(profile, title);
      await onRenamed(res.unchanged ? undefined : res.title);
      onClose();
      message.success(
        res.unchanged ? "名字没变" : `已改名为「${res.title}」`
      );
    } catch (e) {
      message.error(`改名失败：${humanError(e)}`);
    } finally {
      renameInFlight.current = false;
      setRenameBusy(false);
    }
  };

  return (
    <Modal
      title="修改方案显示名"
      open={initialTitle !== undefined}
      focusable={{ focusTriggerAfterClose: false }}
      afterOpenChange={(open) => {
        if (open) renameInput.current?.focus({ cursor: "all" });
        else afterClose();
      }}
      onCancel={() => { if (!renameInFlight.current) onClose(); }}
      onOk={submitRename}
      okText={renameBusy ? "改名中…" : "确认改名"}
      cancelText="取消"
      confirmLoading={renameBusy}
      closable={!renameBusy}
      cancelButtonProps={{ disabled: renameBusy }}
      okButtonProps={{ disabled: !!renameError || renameDraft.trim() === profileTitle }}
      width={460}
    >
      <div className="rename-profile">
        <label htmlFor="rename-profile-title">显示名</label>
        <Input
          id="rename-profile-title"
          ref={renameInput}
          value={renameDraft}
          placeholder="例如 云海市图书馆月报"
          maxLength={50}
          disabled={renameBusy}
          suffix={<span className="rename-count">{renameDraft.length} / 50</span>}
          aria-invalid={!!renameError}
          aria-describedby={renameError ? "rename-error rename-info" : "rename-info"}
          status={renameError ? "error" : undefined}
          onChange={(e) => setRenameDraft(e.target.value)}
          onPressEnter={(e) => { if (!e.nativeEvent.isComposing) void submitRename(); }}
        />
        {renameError && <div id="rename-error" role="alert">{renameError}</div>}
        <div className="rename-id">
          <span>系统标识</span>
          <code>{profile}</code>
          <Button type="text" aria-label="复制系统标识" title="复制系统标识"
            icon={<CopyOutlined />} onClick={async () => {
              try {
                await navigator.clipboard.writeText(profile);
                message.success("已复制系统标识");
              } catch {
                message.info("请选中系统标识后手动复制");
              }
            }} />
        </div>
        <div id="rename-info">改名只影响显示名，系统标识、分享链接和历史报告不变。</div>
      </div>
    </Modal>
  );
}
