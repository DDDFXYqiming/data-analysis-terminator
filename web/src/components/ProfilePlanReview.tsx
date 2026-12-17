import { useEffect, useMemo, useRef, useState } from "react";
import { Alert, Button, Input, Modal, Select } from "antd";
import { DeleteOutlined, PlusOutlined } from "@ant-design/icons";
import { rebindField, type InvalidEdits } from "../planDraft";
import { checkProfilePlan, humanError, createProfileFromPlan, type ProfilePlan, type PlanField } from "../api";
import { ProfileIdentityFields, useProfileIdentity } from "./ProfileIdentity";
import { fieldTypes } from "../fieldTypes";
import { aliasOf } from "../catalogInfo";
import type { ModuleSchema, ProfileMeta } from "../types";

type Metric = Record<string, unknown>;
type Row = PlanField & { key: string; alias: string };

type JsonDraft = { raw: string; value?: unknown; error?: string };

function isRecord(value: unknown): value is Record<string, unknown> {
  return !!value && typeof value === "object" && !Array.isArray(value);
}

let seq = 0;
const nextKey = () => `pf${++seq}`;
const ROLES = ["display", "calculate"] as const;
function text(value: unknown): string {
  return typeof value === "string" ? value : value == null ? "" : String(value);
}

function metricLabel(metric: Metric, index: number) {
  const id = text(metric.id).trim();
  const module = text(metric.module).trim();
  return id || module || `指标 ${index + 1}`;
}

function rowsOf(fields: PlanField[] | undefined): Row[] {
  return (fields ?? []).map((f) => ({
    key: nextKey(),
    name: text(f.name),
    type: f.type === "empty" ? "string" : text(f.type),
    role: f.role === "calculate" ? "calculate" : "display",
    alias: text(f.alias),
  }));
}

/** 字段行 → 白名单字段（不把 key 发出去）。 */
function fieldsOf(rows: Row[]): PlanField[] {
  return rows.map(({ name, type, role, alias }) => ({
    name: name.trim(),
    type,
    role,
    ...(alias.trim() ? { alias: alias.trim() } : {}),
  }));
}

function outline(chapters: unknown[] | undefined, sections: Record<string, unknown> | undefined) {
  const list = (Array.isArray(chapters) ? chapters : []) as Record<string, unknown>[];
  return list.map((chapter, index) => {
    const secs = (Array.isArray(chapter.sections) ? chapter.sections : []) as Record<string, unknown>[];
    return {
      title: text(chapter.title) || `第 ${index + 1} 章`,
      sections: secs.map((section) => ({
        id: text(section.id),
        title: text(section.title) || text(section.id),
        renderer: text(section.renderer) || "（缺 renderer）",
        metrics: (Array.isArray(section.metrics) ? section.metrics : []).map(text),
        hasBlocks: Boolean(sections && Object.prototype.hasOwnProperty.call(sections, text(section.id))),
      })),
    };
  });
}

/** #61：章节/小节结构化编辑的纯函数 —— 改标题、改小节、改小节 renderer/metrics。
 *  都以「重新生成完整的 chapters 数组」返回，交给 onChange 写回 plan。 */
function chapterListOf(chapters: unknown): Record<string, unknown>[] {
  return (Array.isArray(chapters) ? chapters : []) as Record<string, unknown>[];
}

function renameChapter(chapters: unknown, chapterIndex: number, title: string): Record<string, unknown>[] {
  return chapterListOf(chapters).map((chapter, i) => (i === chapterIndex ? { ...chapter, title } : chapter));
}

function updateSection(
  chapters: unknown, chapterIndex: number, sectionIndex: number, patch: Record<string, unknown>,
): Record<string, unknown>[] {
  return chapterListOf(chapters).map((chapter, i) => {
    if (i !== chapterIndex) return chapter;
    const secs = (Array.isArray(chapter.sections) ? chapter.sections : []) as Record<string, unknown>[];
    return { ...chapter, sections: secs.map((s, j) => (j === sectionIndex ? { ...s, ...patch } : s)) };
  });
}

/** 小节引用不了没定义的指标 —— 下拉里只给已定义的 id。 */
function metricIdsOf(metrics: Metric[]): string[] {
  return metrics.map((m) => text(m.id).trim()).filter(Boolean);
}

export function ProfilePlanReview({
  plan, summary, open, created, profiles, modules, initialErrors, onChange, onClose, onCreated, onOpenProfile, onContinue, waiting,
}: {
  plan: ProfilePlan;
  summary: string;
  open: boolean;
  created: string | null;
  profiles: ProfileMeta[];
  /* #61：模块下拉的候选项 —— 不让用户手打英文模块名 */
  modules: ModuleSchema[];
  initialErrors?: InvalidEdits;
  onChange: (plan: ProfilePlan, invalid?: InvalidEdits) => void;
  onContinue: () => void;
  waiting: boolean;
  onClose: () => void;
  onCreated: (name: string) => void;
  onOpenProfile: (name: string) => void;
}) {
  const [rows, setRows] = useState<Row[]>(() => rowsOf(plan.fields));
  const [jsonDrafts, setJsonDrafts] = useState<Record<string, JsonDraft>>(initialErrors ?? {});
  const edits = (drafts: Record<string, JsonDraft>) => {
    const errors: InvalidEdits = {};
    for (const [key, item] of Object.entries(drafts)) {
      if (item.error) errors[key] = { raw: item.raw, error: item.error };
    }
    return Object.keys(errors).length ? errors : undefined;
  };
  const jsonError = Object.values(jsonDrafts).some((d) => d.error);
  const [busy, setBusy] = useState(false);

  /*
   * 外部换方案时才重置本地编辑。`plan` 是父级持有的唯一真相；用户自己的
   * 修改会立刻通过 `onChange` 写回去，所以这里的重置只会发生在「新方案到了」。
   */
  useEffect(() => { setRows(prev => rowsOf(plan.fields).map((r,i) => ({ ...r, key: prev[i]?.key ?? r.key }))); }, [plan.fields]);

  const metrics = useMemo(
    () => (Array.isArray(plan.metrics) ? (plan.metrics as Metric[]) : []),
    [plan.metrics],
  );
  const chapters = useMemo(
    () => (Array.isArray(plan.chapters) ? (plan.chapters as Record<string, unknown>[]) : []),
    [plan.chapters],
  );
  const tree = useMemo(() => outline(chapters, plan.sections as Record<string, unknown>), [chapters, plan.sections]);

  /* #61：模块 select 的候选。中文别名摆在前面（和指标库同一套 aliasOf），英文名跟在括号里。
   * 当前值万一不在 /api/modules 列表里（自定义/旧数据），也补进选项，不改动原值。 */
  const moduleOptions = useMemo(() => {
    const seen = new Set<string>();
    const opts = modules.map((m) => {
      seen.add(m.name);
      const alias = aliasOf(m.name);
      return { value: m.name, label: alias ? `${alias}（${m.name}）` : m.name };
    });
    for (const m of Array.isArray(plan.metrics) ? (plan.metrics as Metric[]) : []) {
      const name = text(m.module).trim();
      if (!name || seen.has(name)) continue;
      seen.add(name);
      const alias = aliasOf(name);
      opts.push({ value: name, label: alias ? `${alias}（${name}）` : name });
    }
    return opts;
  }, [modules, plan.metrics]);

  const identity = useProfileIdentity({ name: text(plan.name), title: text(plan.title) }, profiles, created);
  const fieldNames = rows.map((r) => r.name.trim());
  const aliasIssue = (() => {
    if (fieldNames.some((n) => !n)) return "字段名不能为空";
    const invalid = rows.find((row) => !fieldTypes.some(({ value }) => value === row.type));
    if (invalid) return `请为字段 ${invalid.name} 选择有效类型`;
    const seen = new Set<string>();
    for (const n of fieldNames) {
      if (seen.has(n)) return `字段名重复：${n}`;
      seen.add(n);
    }
    const aliases = new Set<string>();
    for (const [i, r] of rows.entries()) {
      const alias = r.alias.trim();
      if (!alias) continue;
      if (alias === r.name.trim()) continue;
      if (seen.has(alias) && alias !== r.name.trim()) return `第 ${i + 1} 行的来源表头「${alias}」与字段名冲突`;
      if (aliases.has(alias)) return `来源表头「${alias}」重复`;
      aliases.add(alias);
    }
    return "";
  })();
  const structureIssue = !metrics.length && (chapters.length || Object.keys(plan.sections ?? {}).length)
    ? "有章节或小节时必须给出指标定义"
    : "";
  const eligible = identity.ready && !aliasIssue && !structureIssue && !jsonError && !created;
  const [retry, setRetry] = useState(0);
  const [check, setCheck] = useState<{
    plan: ProfilePlan; result?: Awaited<ReturnType<typeof checkProfilePlan>>; error?: string;
  } | null>(null);
  useEffect(() => {
    setCheck(null);
    if (!open || !eligible || !metrics.length) return;
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      checkProfilePlan(plan, controller.signal).then(result => {
        if (!controller.signal.aborted) setCheck({ plan, result });
      }).catch(e => {
        if (!controller.signal.aborted) setCheck({ plan, error: humanError(e) });
      });
    }, 350);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [open, eligible, plan, metrics.length, retry]);
  const current = check?.plan === plan ? check : null;
  const [local, setLocal] = useState(false);
  const unsupported = metrics.find(m => {
    const kind = modules.find(item => item.name === m.module)?.execution;
    return m.module !== "aggregate" && kind !== "portable" && !(kind === "derived" && m.inputs);
  });
  const localIssue = local && (!rows.length || !!unsupported);
  const ready = !localIssue && eligible && !busy && !waiting && (!metrics.length || current?.result?.ok === true);
  const changeIdFrom = useRef(new WeakMap<Metric, string>());

  const change = (patch: Partial<ProfilePlan>) => {
    identity.clearError();
    onChange({ ...plan, ...patch }, edits(jsonDrafts));
  };

  /* #61：结构化编辑章节/小节 —— 直接改 plan.chapters，不再让人去编辑 JSON。
   * 如果 JSON 时代留下的 chapters/sections 草稿错误还在，改结构就等于改好了，清掉它。 */
  const changeChapters = (nextChapters: Record<string, unknown>[]) => {
    identity.clearError();
    const next = { ...jsonDrafts };
    delete next.chapters;
    delete next.sections;
    if (Object.keys(next).length !== Object.keys(jsonDrafts).length) setJsonDrafts(next);
    onChange({ ...plan, chapters: nextChapters }, edits(next));
  };
  const sectionMetricOptions = metricIdsOf(metrics);

  const changeRows = (next: Row[]) => {
    setRows(next);
    change({ fields: fieldsOf(next) });
  };
  const renamedFrom = useRef(new Map<string, string>());
  const updateRow = (key: string, patch: Partial<Row>) => {
    const next = rows.map(r => r.key === key ? { ...r, ...patch } : r);
    const old = renamedFrom.current.get(key) ?? rows.find(r => r.key === key)?.name.trim();
    const name = patch.name?.trim();
    if (!old || name === undefined) {
      changeRows(next);
      return;
    }
    if (!name || next.some(r => r.key !== key && r.name.trim() === name)) {
      renamedFrom.current.set(key, old);
      changeRows(next);
      return;
    }
    renamedFrom.current.delete(key);
    setRows(next);
    change({ fields: fieldsOf(next), metrics: rebindField(metrics, old, name) });
  };

  /** 改指标 id 时把章节里的引用一起改掉 —— 否则绑定当场断，用户还得逐节找。 */
  const renameMetric = (index: number, id: string) => {
    const old = changeIdFrom.current.get(metrics[index]) ?? text(metrics[index]?.id);
    const next = metrics.map((m, i) => (i === index ? { ...m, id } : m));
    changeIdFrom.current.delete(metrics[index]);
    if (!old || !id.trim() || next.some((m, i) => i !== index && m.id === id)) {
      if (old) changeIdFrom.current.set(next[index], old);
      change({ metrics: next });
      return;
    }
    const moved = chapters.map((chapter) => ({
      ...chapter,
      sections: (Array.isArray(chapter.sections) ? chapter.sections : []).map((section) => {
        const row = section as Record<string, unknown>;
        return {
          ...row,
          metrics: (Array.isArray(row.metrics) ? row.metrics : []).map((m) => (text(m) === old ? id : m)),
        };
      }),
    }));
    const linked = next.map(m => isRecord(m.inputs) ? {
      ...m, inputs: Object.fromEntries(Object.entries(m.inputs).map(([key, value]) => [key, value === old ? id : value])),
    } : m);
    const relink = (item: unknown) => isRecord(item) && item.metric === old ? { ...item, metric: id } : item;
    const sections = Object.fromEntries(Object.entries(plan.sections ?? {}).map(([key, body]) => {
      if (!isRecord(body) || !Array.isArray(body.blocks)) return [key, body];
      const blocks = body.blocks.map((block) => {
        const moved = relink(block);
        if (!isRecord(moved) || !["findings", "catalog"].includes(text(moved.type)) || !Array.isArray(moved.items)) return moved;
        return { ...moved, items: moved.items.map(relink) };
      });
      return [key, { ...body, blocks }];
    }));
    change({ metrics: linked, chapters: moved, sections });
  };

  const jsonEditor = <T,>(
    key: string, label: string, value: unknown, valid: (v: unknown) => v is T,
    expected: string, update: (v: T) => Partial<ProfilePlan>,
  ) => {
    const draft = jsonDrafts[key];
    const edit = (raw: string) => {
      let parsed: unknown;
      const fail = (error: string) => {
        setJsonDrafts((cur) => ({ ...cur, [key]: { raw, error } }));
        onChange(plan, edits({ ...jsonDrafts, [key]: { raw, error } }));
      };
      try {
        parsed = JSON.parse(raw);
      } catch {
        return fail(label + " 不是有效的 JSON");
      }
      if (!valid(parsed)) return fail(label + " 必须是" + expected);
      setJsonDrafts((cur) => ({ ...cur, [key]: { raw, value: parsed } }));
      identity.clearError();
      onChange({ ...plan, ...update(parsed) }, edits({ ...jsonDrafts, [key]: { raw, value: parsed } }));
    };
    return <>
      <textarea className="plan-json" spellCheck={false} disabled={busy || !!created}
        aria-label={label} aria-invalid={!!draft?.error}
        value={draft && (draft.error || draft.value === value) ? draft.raw : JSON.stringify(value, null, 2)}
        onChange={(e) => edit(e.target.value)} />
      {draft?.error && <p className="plan-error" role="alert">{draft.error}</p>}
    </>;
  };

  const submit = async () => {
    if (!ready) return;
    setBusy(true);
    identity.clearError();
    try {
      await createProfileFromPlan({
        ...plan,
        name: identity.name,
        title: identity.title,
        fields: fieldsOf(rows),
        metrics,
      }, local ? "duckdb" : undefined);
      onCreated(identity.name);
    } catch (e) {
      // 不关窗、不重置：失败方案要能就地改完再试。
      identity.fail(e);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal open={open} centered width={880} title="待审的新方案草稿"
      onCancel={() => { if (!busy) onClose(); }}
      footer={created ? [
        <Button key="open" type="primary" onClick={() => onOpenProfile(created)}>打开方案</Button>,
        <Button key="close" onClick={onClose}>关闭</Button>,
      ] : [
        <Button key="cancel" onClick={onClose} disabled={busy}>稍后再看</Button>,
        <Button key="continue" onClick={onContinue} disabled={!ready}>
          {waiting ? "等待 AI 回复" : "让 AI 继续补充"}
        </Button>,
        <Button key="create" type="primary" onClick={submit} disabled={!ready} loading={busy}>
          确认创建
        </Button>,
      ]}
    >
      <div className="plan-review">
        {summary && <p className="plan-summary">{summary}</p>}
        {created ? (
          <Alert type="success" showIcon title={`已创建 ${created}`}
            description="当前方案的未保存草稿和待审提案都还在原处。要看新方案请点「打开方案」。" />
        ) : (
          <details className="inline-explanation">
            <summary>确认创建后才会写入新方案</summary>
            AI 只提供建议。手动修改后仍可让 AI 补充，新增项需你审阅，原有内容会保留。
          </details>
        )}
        {eligible && metrics.length > 0 && (
          <div role="status" className="plan-validation">
            {current?.error ? <Alert type="error" title="未能校验当前方案" description={current.error}
              action={<Button size="small" onClick={() => setRetry(n => n + 1)}>重新检查</Button>} />
              : !current?.result ? "正在检查当前字段、上游依赖与小节绑定…"
              : current.result.ok ? `检查通过 · ${current.result.metric_count} 个指标 · ${current.result.section_count} 个小节 · 尚未创建`
              : <Alert type="warning" showIcon title={`有 ${current.result.findings.length} 处需要修正`}
                  description={<ul>{current.result.findings.map((item, i) =>
                    <li key={i}><code>{item.where}</code> {item.hint}</li>)}</ul>} />}
          </div>
        )}
        <div className="file-source" role="group" aria-label="创建时的数据来源">
          <label><input type="radio" checked={!local} onChange={() => setLocal(false)} disabled={busy || !!created} />Elasticsearch</label>
          <label><input type="radio" checked={local} onChange={() => setLocal(true)} disabled={busy || !!created} />本地文件分析</label>
        </div>
        {localIssue && <p className="plan-error" role="alert">{unsupported
          ? `「${text(unsupported.module)}」无法在当前本地方案执行，请改用通用聚合或补全上游结果。`
          : "本地文件分析需要先定义字段。"}</p>}
        <ProfileIdentityFields prefix="plan" identity={identity} disabled={busy || !!created} onChange={change} />

        <section className="plan-section">
          <div className="plan-section-head">
            <b>字段与别名</b>
            <span>{rows.length} 个</span>
            <Button size="small" icon={<PlusOutlined />} disabled={busy || !!created}
              onClick={() => changeRows([...rows, { key: nextKey(), name: "", type: "string", role: "display", alias: "" }])}>
              添加字段
            </Button>
          </div>
          {rows.length === 0 ? (
            <p className="plan-empty">没有字段。可以不建字段池，先只建章节。</p>
          ) : (
            <div className="plan-fields">
              <div className="plan-field-head"><span>字段名</span><span>类型</span><span>用途</span><span>来源表头（别名）</span><span /></div>
              {rows.map((row) => (
                <div className="plan-field-row" key={row.key}>
                  <Input value={row.name} disabled={busy || !!created || jsonError} aria-label="字段名"
                    onChange={(e) => updateRow(row.key, { name: e.target.value })} />
                  <Select value={row.type} disabled={busy || !!created} aria-label="字段类型"
                    options={fieldTypes}
                    onChange={(type) => updateRow(row.key, { type })} />
                  <Select value={row.role} disabled={busy || !!created} aria-label="字段用途"
                    options={ROLES.map((v) => ({ value: v, label: v === "display" ? "展示" : "计算" }))}
                    onChange={(role) => updateRow(row.key, { role })} />
                  <Input value={row.alias} disabled={busy || !!created} aria-label="来源表头"
                    placeholder="留空用字段名"
                    onChange={(e) => updateRow(row.key, { alias: e.target.value })} />
                  <Button type="text" size="small" danger icon={<DeleteOutlined />} disabled={busy || !!created}
                    aria-label={`删除字段 ${row.name || ""}`}
                    onClick={() => changeRows(rows.filter((r) => r.key !== row.key))} />
                </div>
              ))}
            </div>
          )}
          {aliasIssue && <p className="plan-error" role="alert">{aliasIssue}</p>}
        </section>

        <section className="plan-section">
          <div className="plan-section-head">
            <b>指标</b>
            <span>{metrics.length} 个</span>
            <Button size="small" icon={<PlusOutlined />} disabled={busy || !!created}
              onClick={() => change({ metrics: [...metrics, { id: "", module: "" }] })}>
              添加指标
            </Button>
          </div>
          {metrics.length === 0 ? (
            <p className="plan-empty">没有指标。字段可以单独建；要有章节就得先有指标。</p>
          ) : metrics.map((metric, index) => (
            <details className="plan-metric" key={index}>
              <summary>
                <Input value={text(metric.id)} disabled={busy || !!created || jsonError} aria-label="指标 id" style={{ width: 190 }}
                  onClick={(e) => e.stopPropagation()}
                  onChange={(e) => renameMetric(index, e.target.value)} />
                {/* #61：模块从下拉里选 —— 不再让用户手打英文模块名；中文别名在前，英文名在括号里 */}
                <Select
                  value={text(metric.module) || undefined}
                  disabled={busy || !!created || !!jsonDrafts[index]?.error}
                  aria-label="指标模块"
                  style={{ width: 260 }}
                  showSearch
                  optionFilterProp="label"
                  placeholder="选择模块"
                  options={moduleOptions}
                  onClick={(e) => e.stopPropagation()}
                  onChange={(value) => change({ metrics: metrics.map((m, i) => (i === index ? { ...m, module: value } : m)) })} />
                <span className="plan-metric-label">{metricLabel(metric, index)}</span>
                <Button type="text" size="small" danger icon={<DeleteOutlined />} disabled={busy || !!created}
                  aria-label={`删除指标 ${metricLabel(metric, index)}`}
                  onClick={(e) => {
                    e.preventDefault();
                    const remove = () => {
                      const next = { ...jsonDrafts };
                      for (let i = index; i < metrics.length; i++) {
                        if (jsonDrafts[i + 1]) next[i] = jsonDrafts[i + 1];
                        else delete next[i];
                      }
                      setJsonDrafts(next);
                      identity.clearError();
                      onChange({ ...plan, metrics: metrics.filter((_, i) => i !== index) }, edits(next));
                    };
                    const affected = metrics.filter((m,i)=>i!==index && isRecord(m.inputs) && Object.values(m.inputs).includes(metric.id));
                    if(affected.length) {
                      Modal.confirm({title:"删除会使下游失去来源",content:"受影响指标："+affected.map(metricLabel).join("、")+"。保留下游定义，但须重新绑定才能运行。",
                        okText:"删除此指标",cancelText:"取消",onOk:remove});
                    } else remove();
                  }} />
              </summary>
              {isRecord(metric.inputs) && Object.entries(metric.inputs).map(([slot, upstream]) => (
                <label key={slot} className="plan-input-binding">
                  上游 · {slot}
                  <Select aria-label={`${metricLabel(metric, index)} 的上游 ${slot}`} value={text(upstream)}
                    disabled={busy || !!created || !!jsonDrafts[index]?.error}
                    options={metrics.filter(m => m !== metric && text(m.id).trim()).map(m => ({
                      value: text(m.id), label: `${text(m.id)} · ${text(m.module)}`,
                    }))}
                    onChange={value => change({ metrics: metrics.map(m => m !== metric ? m : {
                      ...m, inputs: { ...m.inputs as Metric, [slot]: value },
                    }) })} />
                </label>
              ))}
              {jsonEditor(String(index), "指标 " + metricLabel(metric, index) + " 的 JSON", metric, isRecord,
                "对象", (value) => ({ metrics: metrics.map((m, i) => i === index ? value : m) }))}
            </details>
          ))}
          {structureIssue && <p className="plan-error" role="alert">{structureIssue}</p>}
        </section>

        <section className="plan-section">
          <div className="plan-section-head"><b>报告结构</b><span>{tree.length} 章</span></div>
          {tree.length === 0 ? (
            <p className="plan-empty">没有章节。创建后可以在编辑器里加。</p>
          ) : (
            <div className="plan-structure">
              {tree.map((chapter, ci) => (
                <div className="plan-chapter" key={ci}>
                  <div className="plan-chapter-row">
                    <span className="plan-chapter-no">第 {ci + 1} 章</span>
                    <Input size="small" aria-label={`第 ${ci + 1} 章标题`} value={text(chapters[ci]?.title)}
                      disabled={busy || !!created}
                      onChange={(e) => changeChapters(renameChapter(chapters, ci, e.target.value))} />
                  </div>
                  <div className="plan-sections">
                    {chapter.sections.map((section, si) => (
                      <div className="plan-section-row" key={section.id || si}>
                        <div className="plan-section-main">
                          <code title="小节 id">{section.id || "（缺 id）"}</code>
                          <Input size="small" aria-label={`小节 ${section.id} 标题`} value={text(((chapters[ci]?.sections as Record<string, unknown>[]) ?? [])[si]?.title)}
                            disabled={busy || !!created}
                            onChange={(e) => changeChapters(updateSection(chapters, ci, si, { title: e.target.value }))} />
                          <Select size="small" aria-label={`小节 ${section.id} 渲染器`} value={section.renderer === "（缺 renderer）" ? undefined : section.renderer}
                            disabled={busy || !!created} placeholder="（缺 renderer）" style={{ width: 160 }}
                            /* #61：渲染器候选来自后端 known_renderers（plan-check 的 renderers 字段），
                             * 不和渲染侧的白名单各抄一份；当前值万一不在表里也留着，不改原值。 */
                            options={[...new Set([section.renderer === "（缺 renderer）" ? "" : section.renderer, ...(current?.result?.renderers ?? [])].filter(Boolean))].map((r) => ({ value: r, label: r }))}
                            onChange={(value) => changeChapters(updateSection(chapters, ci, si, { renderer: value }))} />
                        </div>
                        <div className="plan-section-metrics">
                          <span className="plan-section-metrics-label">用到的指标</span>
                          <Select size="small" mode="multiple" aria-label={`小节 ${section.id} 用到的指标`}
                            value={section.metrics} disabled={busy || !!created} style={{ minWidth: 200 }}
                            placeholder={sectionMetricOptions.length ? "选择指标" : "先定义指标"}
                            options={[...new Set([...section.metrics, ...sectionMetricOptions])].map((m) => ({ value: m, label: m }))}
                            onChange={(value) => changeChapters(updateSection(chapters, ci, si, { metrics: value }))} />
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              ))}
            </div>
          )}
          <details className="plan-advanced">
            <summary>查看 JSON（只读）</summary>
            <label>章节 chapters</label>
            <pre className="plan-json-view" aria-label="章节 JSON（只读）">{JSON.stringify(plan.chapters ?? [], null, 2)}</pre>
            <label>小节内容 sections</label>
            <pre className="plan-json-view" aria-label="小节 JSON（只读）">{JSON.stringify(plan.sections ?? {}, null, 2)}</pre>
          </details>
          {jsonError && <p className="plan-error" role="alert">请先修正方案中的 JSON 错误，再确认创建。</p>}
        </section>
      </div>
    </Modal>
  );
}
