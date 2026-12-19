import { useEffect, useState } from "react";
import { Alert, Button, Modal, Spin } from "antd";
import { createProfile, fetchProfile, humanError, type ProfileDetail } from "../api";
import { parkRecoveredCopy, type RecoveryDraft } from "../editorRecovery";
import { savedBlockShape } from "../blockPersistence";

type Named = { id: string; title?: string };
type Formal = {
  data?: { field_types?: unknown; required_fields?: unknown; field_aliases?: unknown };
  report?: { title?: string; chapters?: (Named & { sections?: Named[] })[] };
  render?: { ledgers?: unknown; content_templates?: {
    sections?: Record<string, { blocks?: unknown[] }>;
    chapter_overviews?: Record<string, string>;
  } };
};
type Difference = { label: string; formal: unknown; draft: unknown };

function differences(full: ProfileDetail, local: RecoveryDraft): Difference[] {
  const parts = full.parts as unknown as Formal;
  const chapters = parts.report?.chapters ?? [];
  const templates = parts.render?.content_templates;
  const { body, ledgers, fields } = local.changes;
  const rows: Difference[] = [];
  const add = (label: string, formal: unknown, draft: unknown) => {
    if (JSON.stringify(formal) !== JSON.stringify(draft)) rows.push({ label, formal, draft });
  };
  const byKey = new Map<string, Named>();
  const section = new Map<string, Named>();
  for (const chapter of chapters) {
    byKey.set(`ch:${chapter.id}`, chapter);
    for (const item of chapter.sections ?? []) {
      section.set(item.id, item);
      byKey.set(`sec:${chapter.id}:${item.id}`, item);
    }
  }
  if (body) {
    const s = body.structure;
    for (const [key, title] of Object.entries(s.titles ?? {}))
      add(`标题 · ${byKey.get(key)?.title || key}`, byKey.get(key)?.title, title);
    for (const [id, overview] of Object.entries(s.overviews ?? {}))
      add(`章节概要 · ${byKey.get(`ch:${id}`)?.title || id}`, templates?.chapter_overviews?.[id], overview);
    const names = (ids: readonly string[], lookup: Map<string, Named>) => ids.map(id => lookup.get(id)?.title ?? id);
    const chapterNames = new Map(chapters.map(c => [c.id, c]));
    if (s.chapters) add("章节顺序", names(chapters.map(c => c.id), chapterNames), names(s.chapters, chapterNames));
    for (const [id, order] of Object.entries(s.sections ?? {}))
      add(`小节顺序 · ${chapterNames.get(id)?.title || id}`,
        names((chapterNames.get(id)?.sections ?? []).map(item => item.id), section), names(order, section));
    if (s.added) {
      if (s.added.chapters.length) add("新增章节", undefined, s.added.chapters.map(c => c.title));
      for (const [id, items] of Object.entries(s.added.sections))
        if (items.length) add(`新增小节 · ${chapterNames.get(id)?.title || id}`, undefined, items.map(item => item.title));
    }
    if (s.removed) {
      if (s.removed.chapters.length) add("删除章节", names(s.removed.chapters, chapterNames), undefined);
      for (const [id, ids] of Object.entries(s.removed.sections))
        if (ids.length) add(`删除小节 · ${chapterNames.get(id)?.title || id}`, names(ids, section), undefined);
    }
    for (const [id, blocks] of Object.entries(body.blocks)) {
      add(`展示块 · ${section.get(id)?.title || id}`, templates?.sections?.[id]?.blocks, blocks.map(savedBlockShape));
    }
  }
  if (ledgers) add("Excel 台账", parts.render?.ledgers, ledgers);
  if (fields) {
    const { field_types, required_fields, field_aliases } = parts.data ?? {};
    add("数据字段", { field_types, required_fields, field_aliases }, fields);
  }
  return rows;
}

function detailText(value: unknown) {
  return value === undefined ? "没有此项" : (typeof value === "string" ? value : JSON.stringify(value, null, 2));
}

export default function RecoveryConflictModal({ profile, draft, onClose }: {
  profile: string;
  draft: RecoveryDraft;
  onClose: () => void;
}) {
  // Work with the snapshot explicitly selected for review, never replace it with another window's draft.
  const [snapshot] = useState(draft);
  const [formal, setFormal] = useState<ProfileDetail>();
  const [attempt, retry] = useState(0);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [created, setCreated] = useState("");
  const [copy, setCopy] = useState("");
  useEffect(() => {
    let live = true;
    setFormal(undefined);
    setError("");
    void fetchProfile(profile).then(value => { if (live) setFormal(value); })
      .catch(err => { if (live) setError(humanError(err)); });
    return () => { live = false; };
  }, [profile, attempt]);

  const makeCopy = async () => {
    if (!formal || busy || created) return;
    const id = profile.slice(0, 29) + "_recovered_" + crypto.randomUUID().slice(0, 8);
    setBusy(true);
    setError("");
    try {
      if ((await fetchProfile(profile)).revision !== formal.revision)
        throw new Error("正式版本又有变化，请重新读取差异后重试");
      await createProfile(id, profile, `${String((formal.parts as unknown as Formal).report?.title || profile)}（恢复副本）`);
      setCreated(id);
      const [current, target] = await Promise.all([fetchProfile(profile), fetchProfile(id)]);
      if (current.revision !== formal.revision)
        throw new Error("复制期间正式版本发生变化。原方案未改写，新副本未写入草稿。");
      await parkRecoveredCopy(id, snapshot, target.revision);
      setCopy(id);
    } catch (err) {
      setError(humanError(err));
    } finally {
      setBusy(false);
    }
  };

  const url = new URL(window.location.href);
  url.searchParams.set("profile", copy || created);
  const rows = formal ? differences(formal, snapshot) : [];
  return <Modal open title="只读核对草稿差异" width={900} onCancel={() => { if (!busy) onClose(); }}
    closable={!busy} mask={{ closable: !busy }} footer={[
      <Button key="close" disabled={busy} onClick={onClose}>关闭</Button>,
      created ? <Button key="open" href={url.toString()} target="_blank" rel="noopener" disabled={busy} type="primary">
        {copy ? "打开恢复副本" : "打开未恢复的副本"}
      </Button> : <Button key="copy" loading={busy} disabled={!formal} type="primary" onClick={() => void makeCopy()}>
        恢复到新副本
      </Button>,
    ]}>
    <p>只比较当前正式配置与本页保留的草稿，不写入原方案。恢复会把草稿放进一个独立副本，打开后需预览并确认保存。副本不复制数据或成品。原方案连接 Elasticsearch 时，副本沿用同一数据源。</p>
    {error && <Alert type="warning" title={error} action={!created && <Button size="small"
      onClick={() => retry(n => n + 1)}>重新读取差异</Button>} />}
    {copy && <Alert type="success" title="恢复副本已创建，原方案未改写。草稿尚未正式保存。" />}
    {!formal && !error && <Spin />}
    {formal && !rows.length && <p>草稿中没有与当前正式配置不同的可显示项。</p>}
    {rows.map(({ label, formal: original, draft: change }) => <details key={label} className="recovery-difference">
      <summary>{label}</summary>
      <div><section><strong>当前正式版本</strong><pre>{detailText(original)}</pre></section>
        <section><strong>保留的草稿</strong><pre>{detailText(change)}</pre></section></div>
    </details>)}
  </Modal>;
}
