import { useEffect, useRef, useState } from "react";
import { Button, message } from "antd";
import { fetchLedgerTransfers, humanError, type LedgerTransferOptions } from "../api";
import { confirmAction } from "../operations";

type Props = {
  profile: string;
  blocked: boolean;
  onMoved: () => Promise<void>;
};

export function LedgerTransfers({ profile, blocked, onMoved }: Props) {
  const [options, setOptions] = useState<LedgerTransferOptions>();
  const [loadingError, setLoadingError] = useState("");
  const [attempt, retry] = useState(0);
  const [moving, setMoving] = useState(false);
  const locked = useRef(false);
  const live = useRef({ profile, blocked, active: true });
  live.current = { profile, blocked, active: true };
  useEffect(() => {
    let current = true;
    live.current.active = true;
    setOptions(undefined);
    setLoadingError("");
    fetchLedgerTransfers(profile)
      .then(data => { if (current) setOptions(data); })
      .catch(error => { if (current) setLoadingError(humanError(error)); });
    return () => { current = false; live.current.active = false; };
  }, [profile, attempt]);

  async function move(candidate: LedgerTransferOptions["candidates"][number]) {
    const inProfile = () => live.current.active && live.current.profile === profile;
    if (!options || !inProfile() || live.current.blocked || candidate.reason || locked.current) return;
    locked.current = true;
    setMoving(true);
    let committed = false;
    try {
      const result = await confirmAction({ kind: "move-ledger-table", profile, revision: options.revision,
        section: candidate.section, index: candidate.index }, () => inProfile() && !live.current.blocked);
      if (!result || !inProfile()) return;
      committed = true;
      await onMoved();
      if (inProfile()) message.success(`「${candidate.sheet}」现在可在台账单独维护`);
    } catch (error) {
      if (inProfile()) message.warning(committed ? "工作表已迁入，页面没能刷新，请重新打开台账。" : humanError(error));
    } finally {
      locked.current = false;
      if (inProfile()) {
        setMoving(false);
        retry(n => n + 1);
      }
    }
  }

  if (loadingError) return <div className="dry-run-note" role="status">
    无法查看章节中的仅台账表：{loadingError}
    <Button type="link" size="small" onClick={() => retry(n => n + 1)}>重试</Button>
  </div>;
  if (!options?.candidates.length) return null;
  return <section className="ledger-transfers" aria-label="仅台账的章节表">
    <strong>仍挂在章节的仅台账表</strong>
    <p>迁入后仍只在 Excel 显示，可在此单独维护，不再依赖原小节。</p>
    {blocked && <p role="status">请先保存或放弃其他草稿，再迁入工作表。</p>}
    {options.candidates.map((candidate, i) => <div className="ledger-transfer-row"
      key={`${candidate.section}:${candidate.index}:${i}`}>
      <div>
        <b>{candidate.sheet}</b>
        <div className="ledger-transfer-detail">{candidate.sectionTitle}{candidate.title !== candidate.sheet ? ` · ${candidate.title}` : ""}</div>
        {candidate.reason && <div className="ledger-transfer-detail">{candidate.reason}</div>}
      </div>
      <Button size="small" disabled={blocked || Boolean(candidate.reason) || moving}
        aria-label={`迁入台账：${candidate.sheet}`} onClick={() => void move(candidate)}>迁入台账</Button>
    </div>)}
  </section>;
}
